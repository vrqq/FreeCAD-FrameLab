"""FreeCAD document adapter for the explicit libslvs system.

A batch edits a private set of native records. The final solve is staged until
FreeCAD evaluates the object's expressions and dependencies in document order.
"""
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import json
import math
import re

import FreeCAD as App

from . import attachment, external, records, shape, slvs, topology
from .i18n import tr
from . import dimensions

_VERSION = 1
_STATUS = {
    slvs.SLVS_RESULT_OKAY: "Solved",
    slvs.SLVS_RESULT_REDUNDANT_OKAY: "Redundant",
    slvs.SLVS_RESULT_INCONSISTENT: "Inconsistent",
    slvs.SLVS_RESULT_DIDNT_CONVERGE: "Did not converge",
    slvs.SLVS_RESULT_TOO_MANY_UNKNOWNS: "Too many unknowns",
}


class SolveError(ValueError):
    """An unsuccessful trial. The document still has its previous solution."""

    def __init__(self, result):
        self.result = result
        self.failed = list(result.failed)
        detail = tr(" (constraints {0})", ", ".join(map(str, self.failed))) if self.failed else ""
        super().__init__(tr(_STATUS[result.result]) + detail)


def _encode(data):
    return json.dumps(data, allow_nan=False, separators=(",", ":"), sort_keys=True)


def _lookup(data, key, handle):
    for record in data[key]:
        if record["h"] == handle:
            return record
    raise ValueError(tr('Unknown handle {0} in {1}', handle, key))


def _handles(handles):
    return [handles] if isinstance(handles, int) else list(handles)


@contextmanager
def _transaction(doc, label):
    # An empty caller-owned transaction has no pending document edits yet.
    owner = App.getActiveTransaction() is None
    if owner:
        doc.openTransaction(tr(label))
        active = App.getActiveTransaction()
    try:
        yield
    except BaseException:
        if owner:
            doc.abortTransaction()
            if App.getActiveTransaction() == active:
                App.closeActiveTransaction(True)
            doc.recompute()
        raise
    else:
        if owner:
            doc.commitTransaction()
            if App.getActiveTransaction() == active:
                App.closeActiveTransaction(False)


def _seed_keys(data, relevant):
    """Hash only groups that have a stored input delta or a drag preference."""
    params = {p["h"]: p for p in data["params"]}
    for entities, constraints in records.seed_groups(data):
        handles = [h for e in entities for h in e.get("param", ())]
        if not relevant.isdisjoint(handles):
            inputs = ([params[h] for h in handles], entities, constraints)
            yield sha256(_encode(inputs).encode()).hexdigest(), handles


def _solve(data, dragged=(), diagnose=True):
    linked = any(item.get("plane_inputs", {}).get("points") for item in data["items"])
    if linked:
        # A drag changes its source points before the solver is called. A
        # constraint can also move a source while solving. Re-evaluate once
        # in that case and reject feedback through the supported geometry.
        records.refresh_workplanes(data)
    result = _solve_once(data, dragged, diagnose)
    if linked and records.refresh_workplanes(data):
        result = _solve_once(data, dragged, diagnose)
        if records.refresh_workplanes(data):
            raise ValueError(tr("Workplane supports did not stabilize. Check dependent constraints."))
    return result


def _solve_once(data, dragged, diagnose):
    # libslvs generates auxiliary parameters (notably PT_ON_LINE's valP)
    # afresh on each call. Starting from the last *output* can therefore move
    # underconstrained geometry on each recompute. Replay the last input for
    # unchanged groups, even when an unrelated item has moved or been added.
    params = data["params"]
    seed = data.get("seed", {})
    dragged = set(dragged)
    if seed:
        saved = {int(h): val for h, val in seed["initial"].items()}
        preferred = set(seed["dragged"])
        groups = set(seed.get("groups", ()))
        replay = set()
        for key, handles in _seed_keys(data, saved.keys() | preferred):
            if key in groups and dragged.isdisjoint(handles):
                replay.update(handles)
        # Documents written by the first MVP stored one system fingerprint.
        if "output" in seed and not dragged:
            inputs = (params, data["entities"], data["constraints"])
            if seed["output"] == sha256(_encode(inputs).encode()).hexdigest():
                replay = saved.keys() | preferred
        dragged.update(preferred & replay)
        params = [dict(p, val=saved[p["h"]]) if p["h"] in replay and p["h"] in saved else p
                  for p in params]
    result = slvs.solve(params, data["entities"], data["constraints"],
                        group=2, dragged=sorted(dragged), diagnose=diagnose)
    if result.result not in (slvs.SLVS_RESULT_OKAY, slvs.SLVS_RESULT_REDUNDANT_OKAY):
        raise SolveError(result)
    initial = {str(p["h"]): p["val"] for p in params if p["val"] != result.values[p["h"]]}
    for p in data["params"]:
        p["val"] = result.values[p["h"]]
    dimensions.check_sweeps(data)
    if diagnose and (initial or dragged):
        relevant = set(map(int, initial)) | dragged
        keys = [key for key, _ in _seed_keys(data, relevant)]
        data["seed"] = dict(initial=initial, dragged=sorted(dragged), groups=sorted(keys))
    else:
        data.pop("seed", None)
    return result


def _add_quantity(obj, name, kind, label, output=False):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name) or hasattr(obj, name):
        raise ValueError(tr("Invalid or occupied property name {0!r}", name))
    obj.addProperty(kind, name, "Measurements" if output else "Dimensions", label,
                    8 if output else 0)
    if output:
        obj.setEditorMode(name, 1)


def _measure(index, spec, data=None):
    if spec["kind"] == "dimension":
        from .constraints import initial_value
        spec["value"] = (dimensions.arc_sweep(index, spec["fields"])
                         if spec["mode"] == "arc_angle"
                         else initial_value(data, spec["type"], spec["fields"]))
        return dimensions.display_value(spec["mode"], spec["value"])
    points = [App.Vector(*index.point(h)) for h in spec["points"]]
    if spec["kind"] == "angle":
        a, b, c = points
        return math.degrees((a - b).getAngle(c - b))
    a, b = points
    return a.distanceToPoint(b)


class Sketch:
    """Proxy for a single Part::FeaturePython, including its headless API."""

    def __init__(self, obj):
        self._reset(obj)
        for kind, name, doc in (
            ("String", "Records", "Versioned libslvs records and editing metadata"),
            ("String", "SolverStatus", "Result of the last committed solve"),
            ("Integer", "DOF", "Remaining degrees of freedom, -1 if unavailable"),
            ("IntegerList", "FailedConstraints", "Constraint handles reported by libslvs"),
            ("String", "ErrorMsg", "Recompute failure"),
        ):
            # Derived fields and explicit edits to the snapshot do not trigger
            # a second recompute during execute. The batch touches the object.
            obj.addProperty("App::Property" + kind, name, "SlvSketch", doc, 8)
            obj.setEditorMode(name, 2 if name == "Records" else 1)
        initial = records.empty()
        initial.update(version=_VERSION, dimensions={}, measurements={}, offsets={})
        obj.Records = _encode(initial)
        obj.Proxy = self
        obj.touch()

    def _reset(self, obj):
        self._obj = obj
        self._draft = None
        self._trial = None
        self._dragged = ()
        self._high_water = {}
        self._solve_failure = None

    def dumps(self):
        # Everything persistent is on native document properties.
        return None

    def loads(self, state):
        self._reset(None)

    def onDocumentRestored(self, obj):
        self._reset(obj)
        attachment.ensure(obj)
        if App.GuiUp and obj.ViewObject is not None and obj.ViewObject.Proxy is None:
            from .gui.view_provider import attach
            attach(obj)
        obj.touch()

    def mustExecute(self, obj):
        # Container movement can leave both the source and this object untouched.
        try:
            return '"link":' in obj.Records and external.changed(obj, json.loads(obj.Records))
        except (AttributeError, ValueError, RuntimeError):
            return not bool(obj.ErrorMsg)

    def onBeforeChange(self, obj, prop):
        if prop == "AttachmentSupport":
            attachment.before_change(self, obj)
        elif prop.startswith("External"):
            external.before_change(self, obj, prop)

    def onChanged(self, obj, prop):
        if prop == "AttachmentSupport":
            attachment.on_change(self, obj)
        elif prop.startswith("External"):
            external.on_change(self, obj, prop)

    def data(self):
        """A detached snapshot, safe to use for previews and scripts."""
        if self._draft is not None:
            return deepcopy(self._draft)
        data = json.loads(self._obj.Records)
        if data.get("version") != _VERSION:
            raise ValueError("Unsupported SlvSketch document version")
        return data

    def entity(self, handle):
        return _lookup(self.data(), "entities", handle)

    def constraint(self, handle):
        return _lookup(self.data(), "constraints", handle)

    def endpoints(self, h):
        return records.endpoints(self.data(), h)

    def _inputs(self, data):
        attachment.position(self._obj)
        for item in data["items"]:
            spec = item.get("plane_inputs")
            if spec:
                spec["position"] = [getattr(self._obj, name).Value for name in spec["properties"]]
        external.refresh(self._obj, data)
        for c in data["constraints"]:
            name = data["dimensions"].get(str(c["h"]))
            if name:
                v = getattr(self._obj, name)
                mode = data.get("dimension_modes", {}).get(str(c["h"]))
                c["valA"] = dimensions.native_value(mode, float(getattr(v, "Value", v)))

    @contextmanager
    def batch(self, label="Edit SlvSketch"):
        """Apply an edit or a sequence of edits as one solve and undo step."""
        if self._draft is not None:
            yield self
            return
        obj = self._obj
        with _transaction(obj.Document, label):
            self._draft = self.data()
            expressions = dict(obj.ExpressionEngine)
            try:
                yield self
                data = self._draft
                self._draft = None
                if expressions == dict(obj.ExpressionEngine):
                    if _encode(data) == obj.Records and not self._dragged:
                        return
                    self._inputs(data)
                    result = _solve(data, self._dragged)
                    # Preflight Part construction before replacing the saved records.
                    self._trial = _encode(data), result, shape.build(data)
                # When a formula changes, only FreeCAD knows the correct input
                # value. Let execute solve after the expression engine has run.
                obj.Records = _encode(data)
                obj.touch()
                self._solve_failure = None
                obj.Document.recompute()
                self._check_status()
            finally:
                self._draft = self._trial = None
                self._dragged = ()

    def execute(self, obj):
        self._obj = obj
        self._solve_failure = None
        try:
            data = self.data()
            self._inputs(data)
            if self._trial and _encode(data) == self._trial[0]:
                _, result, built = self._trial
            else:
                result = _solve(data, self._dragged)
                built = shape.build(data)
            part, mapping = built
            index = shape.index(data)
            outputs = {name: _measure(index, spec, data)
                       for name, spec in data["measurements"].items()}
            topology.publish(obj, part, mapping, data["aliases"])
            encoded = _encode(data)
            if encoded != obj.Records:
                obj.Records = encoded
            for name, value in outputs.items():
                setattr(obj, name, value)
            obj.SolverStatus = _STATUS[result.result]
            obj.DOF = result.dof
            obj.FailedConstraints = list(result.failed)
            obj.ErrorMsg = ""
            for kind, n in data["next"].items():
                self._high_water[kind] = max(n, self._high_water.get(kind, 0))
        except Exception as exc:
            obj.DOF = -1
            if isinstance(exc, SolveError):
                # FreeCAD catches exceptions raised by execute(). Retain the
                # result until the Python caller can recover its native IDs.
                self._solve_failure = exc.result
            obj.SolverStatus = _STATUS[exc.result.result] if isinstance(exc, SolveError) else "Error"
            obj.FailedConstraints = getattr(exc, "failed", [])
            obj.ErrorMsg = str(exc) or type(exc).__name__
            # Native error state prevents consuming a stale shape as a new solve.
            raise RuntimeError(obj.ErrorMsg) from exc

    def _check_status(self):
        obj = self._obj
        if obj.ErrorMsg or "Invalid" in obj.State:
            if self._solve_failure is not None:
                raise SolveError(self._solve_failure)
            raise ValueError(obj.ErrorMsg or "SlvSketch recompute failed")

    def solve(self):
        """Force document-ordered evaluation and return the native status and DOF."""
        obj = self._obj
        obj.touch()
        self._solve_failure = None
        obj.Document.recompute()
        self._check_status()
        return obj.SolverStatus, obj.DOF

    def _add(self, operation, *args, **kwargs):
        with self.batch(operation.__name__.replace("_", " ").capitalize()):
            self._reserve_handles()
            return operation(self._draft, *args, **kwargs)

    def _reserve_handles(self):
        # A new branch after Undo must not reuse the discarded branch's IDs.
        self._reserve(self._draft)

    def _reserve(self, data):
        for kind, n in self._high_water.items():
            data["next"][kind] = max(n, data["next"][kind])

    def add_point(self, xyz, **options):
        return self._add(records.add_point, xyz, **options)

    def add_line(self, start, end, **options):
        return self._add(records.add_line, start, end, **options)

    def snap_to_line(self, point, line, *, wrkpl=0):
        with self.batch("Snap point to line"):
            h, preferred = self._add(records.snap_to_line, point, line, wrkpl=wrkpl)
            self._dragged = (*self._dragged, *preferred)
            return h

    def add_polyline(self, points, **options):
        return self._add(records.add_polyline, points, **options)

    def add_rectangle(self, start, end, **options):
        return self._add(records.add_rectangle, start, end, **options)

    def add_intersection(self, first, second, *, construction=False):
        return self._add(records.add_intersection, first, second, construction=construction)

    def split_line(self, line, point):
        return self._add(records.split_line, line, point)

    def add_circle(self, center, radius, **options):
        return self._add(records.add_circle, center, radius, **options)

    def add_arc(self, center, start, end, **options):
        return self._add(records.add_arc, center, start, end, **options)

    def add_cubic(self, points, **options):
        return self._add(records.add_cubic, points, **options)

    def add_workplane(self, origin, u, v=None, **options):
        return self._add(records.add_workplane, origin, u, v, **options)

    def rename_principal_plane(self, handle, name):
        """Change only the sketch-local display name, never the solver axes."""
        with self.batch("Rename workplane"):
            key = next((k for k, h in self._draft["planes"].items() if h == handle), None)
            if key is None:
                raise ValueError(tr("Select an editable workplane."))
            aliases = self._draft.setdefault("principal_names", {})
            if name.strip() and name.strip() != key:
                aliases[key] = name.strip()
            else:
                aliases.pop(key, None)
            if not aliases:
                self._draft.pop("principal_names")

    def define_workplane(self, position, orientation="XY", *, points=(), handle=None, name=None):
        """Create or edit a plane. XYZ are mm or '=expression', relative to a linked point."""
        obj = self._obj
        with self.batch("Define workplane"):
            data = self._draft
            if handle is None:
                base, u, v = records.drawing_frame(data, (0, 0, 0), orientation, points)
                handle = self.add_workplane(base, u, v)
            item = _lookup(data, "items", handle)
            entity = _lookup(data, "entities", handle)
            if entity["type"] != slvs.SLVS_E_WORKPLANE or item["external"]:
                raise ValueError(tr("Select an editable workplane."))
            if name is not None:
                if name.strip():
                    item["plane_name"] = name.strip()
                else:
                    item.pop("plane_name", None)
            old = item.get("plane_inputs")
            if old:
                points = old["points"]
            elif any(p >= handle or p in item["owned"] for p in points):
                raise ValueError(tr("Select earlier points for the workplane."))
            names = [f"Plane{handle}{axis}" for axis in "XYZ"]
            expressions = dict(obj.ExpressionEngine)
            for name, value in zip(names, position, strict=True):
                if not old:
                    if hasattr(obj, name):
                        raise ValueError(tr("Invalid or occupied property name {0!r}", name))
                    obj.addProperty("App::PropertyDistance", name, f"Workplane E{handle}")
                if isinstance(value, str) and value.startswith("="):
                    expression = value[1:].strip()
                    if not expression:
                        raise ValueError(tr("Enter a FreeCAD expression after =."))
                    if expressions.get(name) != expression:
                        obj.setExpression(name, expression)
                else:
                    if name in expressions:
                        obj.setExpression(name, None)
                    setattr(obj, name, float(value))
            if orientation != "Existing":
                item.pop("support", None)
            item["plane_inputs"] = dict(properties=names, points=list(points), orientation=orientation,
                                        position=[getattr(obj, name).Value for name in names])
            records.refresh_workplanes(data, item)
            return handle

    def add_constraint(self, kind, **fields):
        return self._add(records.add_constraint, kind, **fields)

    def edit_constraint(self, h, **fields):
        with self.batch("Edit constraint"):
            name = self._draft["dimensions"].get(str(h))
            if name and "valA" in fields:
                if name in dict(self._obj.ExpressionEngine):
                    raise ValueError(tr("Edit the expression on {0} instead", name))
                mode = self._draft.get("dimension_modes", {}).get(str(h))
                setattr(self._obj, name, dimensions.display_value(mode, fields["valA"]))
            return records.edit_constraint(self._draft, h, **fields)

    def set_dimension_mode(self, h, mode):
        """Persist display semantics separately from native constraint fields."""
        with self.batch("Dimension"):
            c = _lookup(self._draft, "constraints", h)
            if mode not in dimensions.LABELS or (mode == "radius" and c["type"] != slvs.SLVS_C_DIAMETER):
                raise ValueError(tr("Choose geometry for {0}", mode))
            self._draft.setdefault("dimension_modes", {})[str(h)] = mode

    def set_label_offset(self, h, offset, *, operand=None):
        if isinstance(h, str):
            return self.set_reference_offset(h, offset)
        dx, dy = offset
        with self.batch("Move constraint label"):
            c = _lookup(self._draft, "constraints", h)
            if operand is None:
                self._draft["offsets"][str(h)] = [float(dx), float(dy)]
            else:
                if not operand or not any(c.get(k) == operand for k in records._OPERANDS if k != "wrkpl"):
                    raise ValueError(operand)
                saved = self._draft.setdefault("operand_offsets", {}).setdefault(str(h), {})
                saved[str(operand)] = [float(dx), float(dy)]

    def set_construction(self, handles, enabled=True):
        with self.batch("Toggle construction"):
            for h in _handles(handles):
                records.set_construction(self._draft, h, enabled)

    def add_external(self, source, names, *, project=0):
        with self.batch("Reference geometry"):
            counters = self._draft["next"].copy()
            self._reserve_handles()
            result = external.add(self._obj, self._draft, source, names, project=project)
            if not result:
                self._draft["next"] = counters
            return result

    def preview_external(self, references):
        """Resolve source/path pairs in an independent draft for interactive picking."""
        draft = self.data()
        self._reserve(draft)
        handles = [external.preview(self._obj, draft, src, sub) for src, sub in references]
        return draft, handles

    def preview_move(self, h, xyz):
        data = self.data()
        dragged = records.move_point(data, h, xyz)
        _solve(data, dragged, diagnose=False)
        return data

    def preview_geometry(self, points, **options):
        data = self.data()
        dragged = records.edit_geometry(data, points, **options)
        _solve(data, dragged, diagnose=False)
        return data

    def edit_geometry(self, points, **options):
        with self.batch("Edit geometry"):
            self._dragged = records.edit_geometry(self._draft, points, **options)

    def move_point(self, h, xyz):
        with self.batch("Move point"):
            self._dragged = records.move_point(self._draft, h, xyz)

    def preview_resize_circle(self, h, radius, point=0):
        data = self.data()
        self._reserve(data)
        dragged = records.resize_circle(data, h, radius, point)
        _solve(data, dragged, diagnose=False)
        return data

    def resize_circle(self, h, radius, point=0):
        with self.batch("Resize circle"):
            self._dragged = self._add(records.resize_circle, h, radius, point)

    def preview_move_line(self, h, delta):
        data = self.data()
        dragged = records.move_line(data, h, delta)
        _solve(data, dragged, diagnose=False)
        return data

    def move_line(self, h, delta):
        with self.batch("Move line"):
            self._dragged = records.move_line(self._draft, h, delta)

    def expose_dimension(self, h, name=None):
        """Bind a driving constraint to a native expression-capable property."""
        from .constraints import dimension_type
        with self.batch("Expose dimension"):
            c = _lookup(self._draft, "constraints", h)
            key = str(h)
            dims = self._draft["dimensions"]
            if key in dims:
                return dims[key]
            mode = self._draft.get("dimension_modes", {}).get(key)
            kind = "App::PropertyLength" if mode == "arc_length" else dimension_type(c["type"])
            if not kind:
                raise ValueError("Constraint has no driving value")
            name = name or f"Dimension{h}"
            _add_quantity(self._obj, name, kind, f"Driving constraint {h}")
            setattr(self._obj, name, dimensions.display_value(mode, c["valA"]))
            dims[key] = name
            return name

    def measure(self, name, *points):
        """Expose a distance between two points, or angle ABC at B in degrees."""
        if len(points) not in (2, 3):
            raise ValueError("Choose two points for distance or three for angle")
        with self.batch("Add measurement"):
            kind = "angle" if len(points) == 3 else "distance"
            spec = dict(kind=kind, points=list(points))
            _measure(shape.index(self._draft), spec)
            prop = "App::PropertyAngle" if kind == "angle" else "App::PropertyLength"
            _add_quantity(self._obj, name, prop, "Measured " + kind, output=True)
            self._draft["measurements"][name] = spec
            return name

    def add_reference_dimension(self, kind, fields, name=None, mode=None, offset=None):
        """Publish a measured dimension without adding a solver equation."""
        from .constraints import dimension_type
        prop = "App::PropertyLength" if mode == "arc_length" else dimension_type(kind)
        if not prop:
            raise ValueError(tr("Constraint has no driving value"))
        with self.batch("Add measurement"):
            data = self._draft
            if not name:
                i = 1
                while hasattr(self._obj, f"Reference{i}"):
                    i += 1
                name = f"Reference{i}"
            spec = dict(kind="dimension", type=kind, mode=mode, offset=offset,
                        fields={k: v for k, v in fields.items() if k != "valA"})
            _measure(shape.index(data), spec, data)
            _add_quantity(self._obj, name, prop, "Reference dimension", output=True)
            data["measurements"][name] = spec
            return name

    def set_reference_offset(self, name, offset):
        dx, dy = offset
        with self.batch("Move constraint label"):
            self._draft["measurements"][name]["offset"] = [float(dx), float(dy)]

    def remove_measurement(self, name):
        with self.batch("Delete sketch elements"):
            del self._draft["measurements"][name]
            self._obj.removeProperty(name)
            dimensions.prune(self._draft, (), ())

    def delete(self, handles=(), constraints=()):
        with self.batch("Delete sketch elements"):
            data = self._draft
            self._reserve_handles()
            targets = _handles(handles)
            plane_props = {item["h"]: item["plane_inputs"]["properties"] for item in data["items"]
                           if "plane_inputs" in item}
            for item in data["items"]:
                if item.get("link") and set(targets).intersection(item["owned"]):
                    external.remove(self._obj, data, item["h"])
            ids = []
            for h in _handles(constraints):
                if isinstance(h, str):
                    self.remove_measurement(h)
                else:
                    ids.append(h)
            removed = records.delete(data, targets, constraints=ids)
            for h in removed:
                for name in plane_props.get(h, ()):
                    self._obj.removeProperty(name)
            live = {str(c["h"]) for c in data["constraints"]}
            for key in set(data.get("dimension_modes", {})) - live:
                del data["dimension_modes"][key]
            for key in set(data["dimensions"]) - live:
                self._obj.removeProperty(data["dimensions"].pop(key))
            for field in ("offsets", "operand_offsets"):
                for key in set(data.get(field, {})) - live:
                    del data[field][key]
            for name, spec in list(data["measurements"].items()):
                if spec["kind"] == "dimension":
                    fields = spec["fields"]
                    for key in ("ptA", "ptB"):
                        if key in fields:
                            fields[key] = data["aliases"].get(str(fields[key]), fields[key])
                    if set(removed).intersection(fields.get(k) for k in records._OPERANDS):
                        del data["measurements"][name]
                        self._obj.removeProperty(name)
                    continue
                pts = [data["aliases"].get(str(p), p) for p in spec["points"]]
                if set(removed).intersection(pts):
                    del data["measurements"][name]
                    self._obj.removeProperty(name)
                else:
                    spec["points"] = pts
            return removed


def create(doc, container=None):
    if container is not None and container.Document != doc:
        raise ValueError("Container belongs to a different document")
    with _transaction(doc, "Create SlvSketch"):
        obj = doc.addObject("Part::FeaturePython", "SlvSketch")
        attachment.initialize(obj, container)
        proxy = Sketch(obj)
        if App.GuiUp:
            from .gui.view_provider import attach
            attach(obj)
        proxy.solve()
        return obj
