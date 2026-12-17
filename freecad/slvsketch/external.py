"""Exact fixed references to FreeCAD subelements, with native link tracking."""
from __future__ import annotations

import FreeCAD as App
import Part

from . import records, shape
from .i18n import tr


class Unsupported(ValueError):
    """A selection that cannot be represented exactly."""


class MissingReference(ValueError):
    """A missing source can retain its last successfully solved fixed records."""


def _parent_pose(obj):
    """Parent transforms only. getSubObject already applies the root and instance path."""
    transform = App.Placement()
    parent = obj.getParentGeoFeatureGroup()
    while parent is not None:
        transform = parent.Placement.multiply(transform)
        parent = parent.getParentGeoFeatureGroup()
    return transform


def _relative(obj, source):
    return _parent_pose(obj).multiply(obj.Placement).inverse().multiply(_parent_pose(source))


def _reference(obj, source, name):
    if obj.Document != source.Document:
        raise ValueError("Choose geometry in the same FreeCAD document")
    # A GUI selection can start at a container that owns both the sketch and
    # the selected sibling. Remove just the common root to avoid a link cycle.
    parent = obj.getParentGeoFeatureGroup()
    ancestors = []
    while parent is not None:
        ancestors.append(parent)
        parent = parent.getParentGeoFeatureGroup()
    while source in ancestors and "." in name:
        segment, _, tail = name.partition(".")
        if segment.startswith(";"):
            break
        child = source.getSubObject(segment + ".", retType=1)
        if child is None or child == source:
            break
        source, name = child, tail
    if obj == source or source in obj.InListRecursive:
        raise ValueError("Circular SlvSketch reference")
    return source, name


def before_change(proxy, obj, prop):
    """Keep a transient rollback value for native LinkSub property edits."""
    if (not getattr(proxy, "_retargeting", False) and not obj.Document.Restoring
            and prop in obj.PropertiesList
            and obj.getTypeIdOfProperty(prop) == "App::PropertyLinkSubGlobal"):
        proxy._previous_reference = (prop, getattr(obj, prop))


def on_change(proxy, obj, prop):
    if getattr(proxy, "_retargeting", False) or obj.Document.Restoring:
        return
    previous = getattr(proxy, "_previous_reference", None)
    if not previous or previous[0] != prop:
        return
    proxy._previous_reference = None
    current = getattr(obj, prop, None)
    if not current or current[0] is None:
        return  # The next recompute freezes the last fixed coordinates.
    source, names = current
    try:
        if len(names) != 1:
            raise ValueError("Choose exactly one subelement per external reference")
        root, name = _reference(obj, source, names[0])
        if root == source and name == names[0]:
            return
        replacement = (root, [name])
    except ValueError as exc:
        replacement = previous[1]
        App.Console.PrintWarning(tr("SlvSketch rejected {0}: {1}", prop, tr(str(exc))) + "\n")
    proxy._retargeting = True
    try:
        setattr(obj, prop, replacement)
    finally:
        proxy._retargeting = False


def _selected(source, name, transform):
    if not name or "?" in name:
        raise MissingReference(tr('Missing external subelement {0}.{1}', source.Name, name))
    resolved = source.getSubObject(name, retType=2, matrix=transform.toMatrix())
    if not resolved:
        raise MissingReference(tr('Missing external subelement {0}.{1}', source.Name, name))
    owner, _, selected = resolved
    # An invalid feature can retain its previous Part shape. Do not read that
    # cached result into an apparently valid dependent sketch.
    for dependency in (source, owner, owner.getLinkedObject(True) if owner else None):
        if dependency is not None and ("Invalid" in dependency.State
                                       or getattr(dependency, "ErrorMsg", "")):
            raise ValueError(tr('Invalid external geometry in {0}', dependency.Name))
    if selected is None or (isinstance(selected, Part.Shape) and selected.isNull()):
        raise MissingReference(tr('Missing external subelement {0}.{1}', source.Name, name))
    return selected


def _projection(data, project):
    if not project:
        return None
    geo = shape.index(data)
    if geo.entities[project]["group"] != 1:
        raise ValueError("Project external geometry onto a fixed workplane")
    origin, u, v = geo.frame(project)
    return App.Vector(*origin), App.Vector(*u).cross(App.Vector(*v))


def preview(obj, data, source, name):
    """Append one transient Dimension pick with no property or document edit."""
    root, sub = _reference(obj, source, name)
    selected = _selected(root, sub, _relative(obj, root))
    return _import(data, selected, None)


def _import(data, selected, plane):
    """Append one fixed drawing item, preserving the orientation of its source."""
    if not isinstance(selected, Part.Shape):
        raise Unsupported("only Part geometry can be referenced")

    def position(p):
        if plane:
            origin, normal = plane
            p = p - normal * normal.dot(p - origin)
        return tuple(p)

    fixed = dict(group=1, external=True)
    if selected.ShapeType == "Vertex":
        return records.add_point(data, position(selected.Point), **fixed)
    reverse = selected.Orientation == "Reversed"
    if selected.ShapeType == "Face":
        surface = selected.Surface
        if plane or not isinstance(surface, Part.Plane):
            raise Unsupported("only planar faces can define workplanes")
        u = surface.Rotation.multVec(App.Vector(1, 0, 0))
        v = surface.Rotation.multVec(App.Vector(0, -1 if reverse else 1, 0))
        return records.add_workplane(data, tuple(surface.Position), tuple(u), tuple(v), **fixed)
    if selected.ShapeType != "Edge":
        raise Unsupported(selected.ShapeType)

    curve = selected.Curve
    if isinstance(curve, Part.Line):
        a, b = position(selected.firstVertex(True).Point), position(selected.lastVertex(True).Point)
        if (App.Vector(*a) - App.Vector(*b)).Length <= Part.Precision.confusion():
            raise Unsupported("the projection collapses the line to a point")
        return records.add_line(data, a, b, **fixed)
    if isinstance(curve, Part.BezierCurve) and curve.Degree == 3 and not curve.isRational():
        # Edge trims are part of the reference. Use OCC's exact segment operation.
        curve.segment(*selected.ParameterRange)
        points = [position(p) for p in curve.getPoles()]
        if reverse:
            points.reverse()
        if all((App.Vector(*p) - App.Vector(*points[0])).Length <= Part.Precision.confusion()
               for p in points[1:]):
            raise Unsupported("the projection collapses the cubic to a point")
        return records.add_cubic(data, points, **fixed)
    if isinstance(curve, Part.Circle):
        if plane and plane[1].cross(curve.Axis).Length > Part.Precision.angular():
            raise Unsupported("the projected curve is not circular")
        center = position(curve.Location)
        if selected.Closed:
            # OCC can trim a full circle with a seam away from the X axis.
            u = selected.firstVertex(True).Point - curve.Location
            v = (-curve.Axis if reverse else curve.Axis).cross(u)
            return records.add_circle(data, center, curve.Radius, u=tuple(u), v=tuple(v), **fixed)
        # An arc always requires a workplane, even for an unprojected 3D reference.
        u, v = tuple(curve.XAxis), tuple(-curve.YAxis if reverse else curve.YAxis)
        wp = records.add_workplane(data, center, u, v, **fixed)
        owned = data["items"].pop()["owned"]
        start, end = position(selected.firstVertex(True).Point), position(selected.lastVertex(True).Point)
        h = records.add_arc(data, center, start, end, wrkpl=wp, **fixed)
        data["items"][-1]["owned"][:0] = owned
        return h
    raise Unsupported(curve.TypeId)


def add(obj, data, source, names, *, project=0):
    """Capture exact references. Unsupported selections leave no record or property."""
    handles, skipped = [], []
    plane = _projection(data, project)
    for name in ([names] if isinstance(names, str) else names):
        root, sub = _reference(obj, source, name)
        pose = _relative(obj, root)
        selected = _selected(root, sub, pose)
        try:
            handle = _import(data, selected, plane)
        except Unsupported as exc:
            skipped.append(f"{name} ({tr(str(exc))})")
            continue
        prop = f"External{handle}"
        if prop in obj.PropertiesList:
            raise ValueError(tr('Property {0} is already in use', prop))
        obj.addProperty("App::PropertyLinkSubGlobal", prop, "References", "External geometry")
        setattr(obj, prop, (root, [sub]))
        data["items"][-1].update(link=prop, project=project, pose=list(pose.toMatrix().A),
                                 source=f"{root.Name}.{sub}")
        handles.append(handle)
    if skipped:
        App.Console.PrintWarning(tr("SlvSketch skipped {0}", ", ".join(skipped)) + "\n")
    return handles


def _link(obj, item):
    link = getattr(obj, item["link"], None)
    if not link or link[0] is None or len(link[1]) != 1:
        raise MissingReference(tr('Missing reference {0}', item['link']))
    return link[0], link[1][0]


def changed(obj, data):
    """Moving an App::Part does not touch the referenced child or the sketch."""
    for item in data["items"]:
        if not item.get("link"):
            continue
        try:
            source, _ = _link(obj, item)
        except MissingReference:
            if not item.get("frozen"):
                return True
            continue
        # A source or LinkSub edit touches the sketch even while frozen.
        if not item.get("frozen") and list(_relative(obj, source).toMatrix().A) != item["pose"]:
            return True
    return False


def refresh(obj, data):
    """Re-read links in creation order, preserving every native handle."""
    if not any(item.get("link") or item.get("support") or item.get("plane_inputs") for item in data["items"]):
        return
    # Regenerate only fixed source values. Use the same conversion as add(),
    # never match a moved point against another point by position.
    existing = {e["h"]: e for e in data["entities"]}
    params = {p["h"]: p for p in data["params"]}
    for item in data["items"]:
        if item.get("support") or item.get("plane_inputs"):
            records.refresh_workplanes(data, item)
        if not item.get("link"):
            continue
        try:
            source, name = _link(obj, item)
            pose = _relative(obj, source)
            selected = _selected(source, name, pose)
        except MissingReference:
            # Keep group 1 parameters, handles and all incident constraints.
            # The normal solve below the refresh decides feasibility.
            item["frozen"] = True
            continue
        plane = _projection(data, item["project"])
        trial = dict(items=[], entities=[], params=[], next=dict(entities=1, params=1))
        try:
            _import(trial, selected, plane)
        except Unsupported as exc:
            raise ValueError(tr('{0} is no longer supported ({1})', item['link'], tr(str(exc)))) from exc
        old = [existing[h] for h in item["owned"]]
        if [e["type"] for e in old] != [e["type"] for e in trial["entities"]]:
            raise ValueError(tr('Geometry type changed for {0}', item['link']))
        handles = (h for e in old for h in e.get("param", ()))
        for ph, value in zip(handles, trial["params"], strict=True):
            params[ph]["val"] = value["val"]
        item.pop("frozen", None)
        item["source"] = f"{source.Name}.{name}"
        item["pose"] = list(pose.toMatrix().A)


def remove(obj, data, h):
    for item in data["items"]:
        if h in item["owned"] and item.get("link"):
            if item["link"] in obj.PropertiesList:
                obj.removeProperty(item["link"])
            return
