"""Selection-based dimensions using only native libslvs constraints.

Candidates are read-only previews. Commit materializes any additional direction
entities inside the same transaction as the constraints that reference them.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from itertools import pairwise
import math

from . import constraints, records, shape, slvs as s
from .i18n import tr


LABELS = {
    "distance": "Distance", "x": "Horizontal distance", "y": "Vertical distance",
    "angle": "Angle", "radius": "Radius", "diameter": "Diameter", "lock": "Lock position",
    "horizontal": "Horizontal", "vertical": "Vertical", "block": "Block",
    "equal": "Equal lengths", "symmetric": "Symmetry", "center_distance": "Center distance",
    "arc_angle": "Arc angle", "arc_length": "Arc length", "radiam": "Radius or diameter",
}
_POINT = (s.SLVS_E_POINT_IN_2D, s.SLVS_E_POINT_IN_3D)
_ROUND = (s.SLVS_E_ARC_OF_CIRCLE, s.SLVS_E_CIRCLE)
_EPS = 1e-7


@dataclass(frozen=True)
class Candidate:
    mode: str
    parts: tuple
    # Handle placeholders are internal to this preview. They are resolved to
    # actual entities before a native record is added to the document.
    helpers: tuple = ()

    @property
    def kind(self):
        return self.parts[0][0]

    @property
    def fields(self):
        return self.parts[0][1]

    @property
    def label(self):
        if self.kind == s.SLVS_C_EQUAL_RADIUS:
            return tr("Equal radii")
        return tr(LABELS[self.mode])

    @property
    def values(self):
        return tuple(display_value(self.mode, fields.get("valA")) for _, fields in self.parts)

    @property
    def value(self):
        return self.values[0]


def display_value(mode, native):
    return native / 2 if mode == "radius" and native is not None else native


def native_value(mode, value):
    return value * 2 if mode == "radius" else value


def arc_sweep(geo, fields):
    """Recover the oriented sweep from the arc defining both auxiliary radii."""
    start, center = geo.entities[fields["entityA"]]["point"]
    end, _ = geo.entities[fields["entityB"]]["point"]
    arc = next((e for e in geo.entities.values() if e["type"] == s.SLVS_E_ARC_OF_CIRCLE
                and e["point"] == [center, start, end]), None)
    if arc is None:
        raise ValueError(tr("Select geometry from the current sketch"))
    edge = geo.edge(arc["h"])
    return math.degrees(edge.Length / edge.Curve.Radius)


def check_sweeps(data):
    """A native cosine angle alone cannot distinguish a major from a minor arc."""
    modes = data.get("dimension_modes", {})
    if "arc_angle" not in modes.values():
        return
    geo = shape.index(data)
    for c in data["constraints"]:
        if modes.get(str(c["h"])) == "arc_angle":
            measured = arc_sweep(geo, c)
            if not math.isclose(measured, c["valA"], abs_tol=1e-5):
                raise ValueError(tr("The solved arc has a different sweep. Select the matching major or minor arc."))


def axis_vector(data, h):
    """SolveSpace line vectors point from point[1] towards point[0]."""
    geo = shape.index(data)
    e = geo.entities[h]
    if e["type"] == s.SLVS_E_LINE_SEGMENT:
        a, b = [geo.point(p) for p in e["point"][:2]]
        return tuple(i - j for i, j in zip(a, b))
    u, v = geo.axes(h)
    return (u[1]*v[2] - u[2]*v[1], u[2]*v[0] - u[0]*v[2], u[0]*v[1] - u[1]*v[0])


def _existing_axis(data, plane, mode):
    for name, h in data["planes"].items():
        if h == plane:
            return data["axes"][name["xy".index(mode)]]
    for key, info in data.get("dimension_axes", {}).items():
        if info.get("plane") == plane and info["mode"] == mode:
            return int(key)
    return None


def _helper(data, mode, *refs):
    """Create an invisible native line. No extra editable parameters."""
    first = len(data["entities"])
    if mode in ("x", "y"):
        plane, = refs
        axis = _existing_axis(data, plane, mode)
        if axis:
            return axis
        origin = records._find(data["entities"], plane)["point"][0]
        uv = (1., 0.) if mode == "x" else (0., 1.)
        tip = records._entity(data, s.SLVS_E_POINT_IN_2D, 1, plane, uv)
        line = records._entity(data, s.SLVS_E_LINE_SEGMENT, 1, point=[tip, origin])
    else:
        plane = 0
        line = records._entity(data, s.SLVS_E_LINE_SEGMENT, 2, point=list(refs))
    owned = [e["h"] for e in data["entities"][first:]]
    data.setdefault("dimension_axes", {})[str(line)] = dict(
        mode=mode, plane=plane, owned=owned, refs=list(refs))
    return line


def axis_handle(proxy, wrkpl, mode):
    """Return an associative +U/+V direction for a native projected dimension."""
    if mode not in ("x", "y"):
        raise ValueError(tr("Unknown principal direction {0}", mode))
    data = proxy.data()
    plane = wrkpl or data["planes"]["XY"]
    h = _existing_axis(data, plane, mode)
    return h or proxy._add(_helper, mode, plane)


def prune(data, targets, omitted):
    """Collect invisible entities on deletion, retaining shared axis users."""
    helpers = data.get("dimension_axes", {})
    if not helpers:
        return omitted, set()
    removed = {h for item in data["items"] if set(targets).intersection(item["owned"])
               for h in item["owned"]}
    remove_helpers = {int(key) for key, info in helpers.items() if removed.intersection(info["refs"])}
    omitted = set(omitted)
    keep = set()
    for c in data["constraints"]:
        refs = {c.get(field) for field in records._OPERANDS}
        if not remove_helpers.isdisjoint(refs):
            omitted.add(c["h"])
        if c["h"] not in omitted and removed.isdisjoint(refs):
            keep.update(refs)
    for spec in data.get("measurements", {}).values():
        if spec["kind"] == "dimension":
            refs = {spec["fields"].get(field) for field in records._OPERANDS}
            if removed.isdisjoint(refs) and remove_helpers.isdisjoint(refs):
                keep.update(refs)
    gone = set()
    for key in list(helpers):
        if int(key) not in keep:
            gone.update(helpers.pop(key)["owned"])
    if gone:
        params = {h for e in data["entities"] if e["h"] in gone for h in e.get("param", ())}
        data["entities"] = [e for e in data["entities"] if e["h"] not in gone]
        data["params"] = [p for p in data["params"] if p["h"] not in params]
    return omitted, gone


def _zone(a, b, cursor):
    """Sketcher's two side strips select Y and its top/bottom strips select X."""
    if cursor is None:
        return "distance"
    dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
    if max(dx, dy) < _EPS:
        return "distance"
    if dy < _EPS:
        return "x"
    if dx < _EPS:
        return "y"
    xmin, xmax = sorted((a[0], b[0]))
    ymin, ymax = sorted((a[1], b[1]))
    x, y = cursor
    if xmin < x < xmax and not ymin <= y <= ymax:
        return "x"
    if ymin < y < ymax and not xmin <= x <= xmax:
        return "y"
    return "distance"


class _Selection:
    def __init__(self, data, selection, wrkpl, plane, cursor):
        from FreeCAD import Vector
        self.data = data
        self.geo = shape.index(data)
        self.entities = self.geo.entities
        self.wrkpl = wrkpl
        self.plane = wrkpl or plane or data["planes"]["XY"]
        self.origin = self.entities[self.plane]["point"][0]
        self.o, self.u, self.v = map(Vector, self.geo.frame(self.plane))
        self.cursor = self.uv(cursor) if cursor is not None else None
        self.points, self.lines, self.rounds = [], [], []
        for h in selection:
            e = self.entities.get(h)
            if not e:
                raise ValueError(tr("Select geometry from the current sketch"))
            if e["type"] in _POINT:
                self.points.append(h)
            elif e["type"] == s.SLVS_E_LINE_SEGMENT:
                self.lines.append(h)
            elif e["type"] in _ROUND:
                self.rounds.append(h)
            else:
                self.points, self.lines, self.rounds = [], [], []
                break

    def uv(self, point):
        from FreeCAD import Vector
        v = Vector(self.geo.point(point) if isinstance(point, int) else point) - self.o
        return self.u.dot(v), self.v.dot(v)

    def make(self, mode, kind, *selections, plane=None, **kwargs):
        w = self.wrkpl if plane is None else plane
        parts = tuple((kind, constraints.prepare(self.data, kind, handles, w, **kwargs))
                      for handles in selections)
        return Candidate(mode, parts)

    def linear(self, a, b, mode=None):
        ua, ub = self.uv(a), self.uv(b)
        mode = mode or _zone(ua, ub, self.cursor)
        if mode == "distance":
            return self.make(mode, s.SLVS_C_PT_PT_DISTANCE, [a, b])
        if mode not in ("x", "y"):
            raise ValueError(tr("Choose geometry for {0}", tr(LABELS.get(mode, mode))))
        i = "xy".index(mode)
        axis = _existing_axis(self.data, self.plane, mode)
        value = ub[i] - ua[i]
        if value < -_EPS:
            a, b, value = b, a, -value
        fields = dict(ptA=a, ptB=b, entityA=axis or -1, wrkpl=0, valA=value)
        return Candidate(mode, ((s.SLVS_C_PROJ_PT_DISTANCE, fields),),
                         () if axis else ((mode, self.plane),))

    def lock(self, points, relative_to):
        parts, helpers = [], []
        for point in points:
            for mode in ("x", "y"):
                item = self.linear(relative_to, point, mode)
                fields = item.fields.copy()
                if item.helpers:
                    helpers.extend(item.helpers)
                    fields["entityA"] = -len(helpers)
                parts.append((item.kind, fields))
        return Candidate("lock", tuple(parts), tuple(helpers))

    def angle(self, first, second=None):
        from FreeCAD import Vector
        a, b = (Vector(self.geo.point(p)) for p in self.entities[first]["point"])
        if second is None:
            axis = _existing_axis(self.data, self.plane, "x")
            v = b - a
            if self.wrkpl:
                v = Vector(v.dot(self.u), v.dot(self.v), 0)
            if v.Length < _EPS:
                raise ValueError(tr("The selected direction has zero length in this projection"))
            angle = v.getAngle(Vector(1, 0, 0) if self.wrkpl else self.u)
            fields = dict(entityA=first, entityB=axis or -1, wrkpl=self.wrkpl,
                          other=1, valA=math.degrees(angle))
            return Candidate("angle", ((s.SLVS_C_ANGLE, fields),),
                             () if axis else (("x", self.plane),))

        c, d = (Vector(self.geo.point(p)) for p in self.entities[second]["point"])
        if self.wrkpl:
            a, b, c, d = (Vector(*self.uv(p), 0) for p in (a, b, c, d))
        ab, cd = b-a, d-c
        normal = ab.cross(cd)
        if min(ab.Length, cd.Length) < _EPS:
            raise ValueError(tr("The selected direction has zero length in this projection"))
        if normal.Length <= _EPS * ab.Length * cd.Length:
            h = self.entities[second]["point"][0]
            return self.make("distance", s.SLVS_C_PT_LINE_DISTANCE, [h, first])
        # Select the ends nearest the intersection, as Sketcher does. For skew
        # lines use their respective closest feet on the two supporting lines.
        t = (c-a).cross(cd).dot(normal) / normal.dot(normal)
        u = (c-a).cross(ab).dot(normal) / normal.dot(normal)
        return self.make("angle", s.SLVS_C_ANGLE, [first, second], other=(t > .5) != (u > .5))

    def center_angle(self, a, center, b, arc=None):
        from FreeCAD import Vector
        if arc is not None:
            edge = self.geo.edge(arc)
            value = math.degrees(edge.Length / edge.Curve.Radius)
        else:
            p, q, r = (Vector(self.geo.point(h)) for h in (a, center, b))
            if self.wrkpl:
                p, q, r = (Vector(*self.uv(v), 0) for v in (p, q, r))
            value = math.degrees((p-q).getAngle(r-q))
        fields = dict(entityA=-1, entityB=-2, valA=value, wrkpl=0 if arc else self.wrkpl)
        return Candidate("arc_angle" if arc else "angle", ((s.SLVS_C_ANGLE, fields),),
                         (("segment", a, center), ("segment", b, center)))

    def radial(self, mode):
        h = self.rounds[0]
        arc = self.entities[h]["type"] == s.SLVS_E_ARC_OF_CIRCLE
        if mode == "radiam":
            mode = "radius" if arc else "diameter"
        if mode in ("radius", "diameter"):
            return self.make(mode, s.SLVS_C_DIAMETER, [h])
        if arc and mode in ("angle", "arc_angle"):
            center, a, b = self.entities[h]["point"]
            return self.center_angle(a, center, b, h)
        if arc and mode == "arc_length":
            # libslvs measures arc length / line length. The fixed principal
            # axis spans exactly one millimetre, so valA equals length in mm.
            return self.make(mode, s.SLVS_C_ARC_LINE_LEN_RATIO, [self.data["axes"]["X"], h], plane=0)
        raise ValueError(tr("Choose geometry for {0}", tr(LABELS[mode])))

    def options(self, direct=None):
        ps, ls, rs = self.points, self.lines, self.rounds
        if not (ps or ls or rs):
            return
        if direct == "lock" and ps and not ls and not rs:
            if len(ps) > 1:
                yield self.lock(ps[:-1], ps[-1])
            elif ps[0] != self.origin:
                yield self.lock(ps, self.origin)
            return
        if not ls and not rs and len(ps) == 1:
            if ps[0] != self.origin:
                yield self.linear(self.origin, ps[0], direct)
                yield self.lock(ps, self.origin)
            return
        if not rs and ((len(ls) == 1 and not ps) or (len(ps) == 2 and not ls)):
            if ls and ls[0] in self.data["axes"].values():
                return
            a, b = ps or self.entities[ls[0]]["point"]
            if direct == "angle" and ls:
                yield self.angle(ls[0])
                return
            yield self.linear(a, b, direct)
            if ls:
                locks = {c["ptA"] for c in self.data["constraints"]
                         if c["type"] == s.SLVS_C_WHERE_DRAGGED}
                if {a, b} <= locks or any(
                    c["type"] in (s.SLVS_C_HORIZONTAL, s.SLVS_C_VERTICAL)
                    and c.get("entityA") == ls[0] for c in self.data["constraints"]
                ):
                    return
            for mode, kind in (("horizontal", s.SLVS_C_HORIZONTAL), ("vertical", s.SLVS_C_VERTICAL)):
                yield self.make(mode, kind, ls or ps, plane=self.plane)
            if ls:
                yield self.make("block", s.SLVS_C_WHERE_DRAGGED, [a], [b],
                                plane=self.entities[ls[0]].get("wrkpl", 0))
            return
        if len(ps) >= 3 and not ls and not rs:
            if direct == "angle" and len(ps) == 3:
                yield self.center_angle(*ps)
                return
            for mode, kind in (("horizontal", s.SLVS_C_HORIZONTAL), ("vertical", s.SLVS_C_VERTICAL)):
                yield self.make(mode, kind, *pairwise(ps), plane=self.plane)
            if len(ps) == 3:
                yield Candidate("symmetric", ((s.SLVS_C_AT_MIDPOINT,
                    dict(entityA=-1, ptA=ps[2], wrkpl=self.wrkpl)),), (("segment", ps[0], ps[1]),))
            return
        if len(ls) == 1 and ps and not rs:
            if len(ps) == 2:
                yield self.make("symmetric", s.SLVS_C_SYMMETRIC_LINE, [*ps, ls[0]], plane=self.plane)
            yield self.make("distance", s.SLVS_C_PT_LINE_DISTANCE, *([p, ls[0]] for p in ps))
            if len(ps) == 1:
                yield self.make("symmetric", s.SLVS_C_AT_MIDPOINT, [ps[0], ls[0]])
            return
        if len(ls) >= 2 and not ps and not rs:
            if len(ls) == 2:
                yield self.angle(*ls)
            if set(ls).isdisjoint(self.data["axes"].values()):
                yield self.make("equal", s.SLVS_C_EQUAL_LENGTH_LINES, *pairwise(ls))
            return
        if len(rs) == 1 and not ps and not ls:
            if direct:
                yield self.radial("arc_length" if direct == "distance" else direct)
                return
            import FreeCAD as App
            prefs = App.ParamGet("User parameter:BaseApp/Preferences/Mod/Sketcher/dimensioning")
            radius = prefs.GetBool("DimensioningRadius", True)
            diameter = prefs.GetBool("DimensioningDiameter", True)
            arc = self.entities[rs[0]]["type"] == s.SLVS_E_ARC_OF_CIRCLE
            modes = ["radius", "diameter"] if radius and (arc or not diameter) else ["diameter", "radius"]
            if arc:
                modes.extend(("arc_angle", "arc_length"))
                if any(c["type"] == s.SLVS_C_DIAMETER and c.get("entityA") == rs[0]
                       for c in self.data["constraints"]):
                    modes = modes[2:] + modes[:2]
            for mode in modes:
                yield self.radial(mode)
            return
        centers = [self.entities[r]["point"][0] for r in rs]
        if len(rs) == 1 and len(ps)+len(ls) == 1:
            if ls:
                yield self.make("center_distance", s.SLVS_C_PT_LINE_DISTANCE, centers + ls)
            else:
                yield self.make("center_distance", s.SLVS_C_PT_PT_DISTANCE, ps + centers)
        elif len(rs) == 2 and len(ls) == 1 and not ps:
            yield self.make("symmetric", s.SLVS_C_SYMMETRIC_LINE, centers + ls, plane=self.plane)
        elif len(rs) >= 2 and not ps and not ls:
            if len(rs) == 2 and math.dist(*(self.geo.point(h) for h in centers)) > _EPS:
                yield self.make("center_distance", s.SLVS_C_PT_PT_DISTANCE, centers)
            yield self.make("equal", s.SLVS_C_EQUAL_RADIUS, *pairwise(rs))


def candidates(data, selection, wrkpl=0, *, plane=0, cursor=None):
    """Ordered M-cycle. The cursor selects length, U or V within the first slot."""
    return list(_Selection(data, selection, wrkpl, plane, cursor).options())


def choose(data, selection, mode, wrkpl=0, *, plane=0, cursor=None):
    """Choose a specific toolbar action independently of cursor position."""
    selection = _Selection(data, selection, wrkpl, plane, cursor)
    direct = mode if mode in ("x", "y", "distance", "radiam", "radius",
                              "diameter", "angle", "lock", "arc_length", "arc_angle") else None
    if direct and mode not in ("x", "y", "distance", "lock", "angle") and not selection.rounds:
        direct = None
    if mode == "angle" and not (selection.lines or selection.rounds or len(selection.points) == 3):
        direct = None
    for choice in selection.options(direct):
        if (mode == choice.mode or mode == "radiam" and choice.mode in ("diameter", "radius")
                or mode == "angle" and choice.mode == "arc_angle"
                or mode == "distance" and choice.mode in ("center_distance", "arc_length")):
            return choice
    raise ValueError(tr("Choose geometry for {0}", tr(LABELS.get(mode, mode))))


def _expand(value, count):
    if value is None:
        return [None] * count
    if count == 1 and not isinstance(value, (list, tuple)):
        return [value]
    if not isinstance(value, (list, tuple)) or len(value) != count:
        raise ValueError(tr("Enter one value for each dimension"))
    return value


def _materialize(data, candidate):
    helpers = {-i: _helper(data, *args) for i, args in enumerate(candidate.helpers, 1)}
    parts = []
    for kind, original in candidate.parts:
        fields = dict(original)
        for key in ("entityA", "entityB"):
            if fields.get(key) in helpers:
                fields[key] = helpers[fields[key]]
        parts.append((kind, fields))
    return tuple(parts)


def materialize(proxy, candidate):
    """Resolve local preview tokens inside the caller's open batch."""
    return proxy._add(_materialize, candidate)


def _seed_alignment(data, candidate):
    """Avoid a zero-length line when switching from exactly vertical to horizontal.

    Sketcher's DrawSketchHandlerDimension seeds the free endpoint this way.
    Preserve the out-of-plane component for spatial line segments.
    """
    if candidate.mode not in ("horizontal", "vertical") or not candidate.fields.get("entityA"):
        return
    from FreeCAD import Vector
    geo = shape.index(data)
    e = geo.entities[candidate.fields["entityA"]]
    if e["group"] != 2:
        return
    a, b = e["point"]
    start, end = Vector(geo.point(a)), Vector(geo.point(b))
    _, u, v = map(Vector, geo.frame(candidate.fields["wrkpl"]))
    along, across = (u, v) if candidate.mode == "horizontal" else (v, u)
    delta = end - start
    if abs(delta.dot(along)) < _EPS and abs(delta.dot(across)) >= _EPS:
        adjusted = end - across * delta.dot(across) + along * abs(delta.dot(across))
        return b, tuple(adjusted)


def preview(data, candidate):
    """Solve temporary native records, returning only the changed parameters.

    Keep the caller's constraints and handles for selection and label rendering.
    In particular, provisional constraints never become selectable document data.
    """
    from .feature import _solve
    draft = deepcopy(data)
    start = _seed_alignment(draft, candidate)
    dragged = records.move_point(draft, *start) if start else ()
    for kind, fields in _materialize(draft, candidate):
        records.add_constraint(draft, kind, **fields)
    result = _solve(draft, dragged, diagnose=False)
    snapshot = deepcopy(data)
    for p in snapshot["params"]:
        p["val"] = result.values[p["h"]]
    return snapshot


def commit(proxy, candidate, value=None, offset=None, name=None, expression=None):
    """Commit a complete preview in one document transaction, returning handles."""
    count = len(candidate.parts)
    values = _expand(value, count)
    names = _expand(name, count)
    expressions = _expand(expression, count)
    handles = []
    with proxy.batch(candidate.label):
        start = _seed_alignment(proxy.data(), candidate)
        if start:
            proxy.move_point(*start)
        for i, (kind, fields) in enumerate(materialize(proxy, candidate)):
            mode = ("x", "y")[i % 2] if candidate.mode == "lock" else candidate.mode
            if values[i] is not None:
                fields["valA"] = native_value(mode, float(values[i]))
            h = proxy.add_constraint(kind, **fields)
            proxy.set_dimension_mode(h, mode)
            if offset:
                if isinstance(offset[0], (list, tuple)):
                    if i < len(offset):
                        proxy.set_label_offset(h, offset[i])
                else:
                    dx, dy = offset
                    proxy.set_label_offset(h, (dx, dy + i * 24))
            if names[i] or expressions[i]:
                prop = proxy.expose_dimension(h, names[i] or None)
                if expressions[i]:
                    proxy._obj.setExpression(prop, expressions[i])
            handles.append(h)
    return handles
