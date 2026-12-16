"""Read native Slvs_Entity records and publish their sketch-local Part geometry.

Point and frame reads work without FreeCAD. Build a new index after editing records.
"""
from __future__ import annotations

import math

from . import slvs

from .i18n import tr


class Geometry:
    """Snapshot lookup tables for an editor frame or a shape rebuild."""

    def __init__(self, data):
        self.entities = {e["h"]: e for e in data["entities"]}
        self.params = {p["h"]: p["val"] for p in data["params"]}
        self._frames = {}
        self._points = {}

    def point(self, h):
        if h not in self._points:
            e = self.entities[h]
            if e["type"] == slvs.SLVS_E_POINT_IN_3D:
                xyz = tuple(self.params[p] for p in e["param"][:3])
            elif e["type"] == slvs.SLVS_E_POINT_IN_2D:
                a, b = (self.params[p] for p in e["param"][:2])
                origin, u, v = self.frame(e["wrkpl"])
                xyz = tuple(x + a * i + b * j for x, i, j in zip(origin, u, v))
            else:
                raise ValueError(tr('Entity {0} is not a point', h))
            self._points[h] = xyz
        return self._points[h]

    def axes(self, h):
        """Return U and V, the first two columns of the normal's rotation."""
        e = self.entities[h]
        if e["type"] == slvs.SLVS_E_NORMAL_IN_2D:
            return self.frame(e["wrkpl"])[1:]
        if e["type"] != slvs.SLVS_E_NORMAL_IN_3D:
            raise ValueError(tr('Entity {0} is not a normal', h))
        q = tuple(self.params[p] for p in e["param"][:4])
        return slvs.quaternion_u(q), slvs.quaternion_v(q)

    def frame(self, h):
        if h not in self._frames:
            e = self.entities[h]
            if e["type"] != slvs.SLVS_E_WORKPLANE:
                raise ValueError(tr('Entity {0} is not a workplane', h))
            self._frames[h] = (self.point(e["point"][0]), *self.axes(e["normal"]))
        return self._frames[h]

    def edge(self, h):
        """Produce an oriented edge without publishing or touching the document."""
        import Part
        from FreeCAD import Vector

        e = self.entities[h]
        kind = e["type"]
        pts = [Vector(*self.point(p)) for p in e.get("point", ()) if p]
        if kind == slvs.SLVS_E_LINE_SEGMENT:
            return Part.makeLine(*pts)
        if kind == slvs.SLVS_E_CUBIC:
            curve = Part.BezierCurve()
            curve.setPoles(pts)
            return curve.toShape()
        if kind not in (slvs.SLVS_E_CIRCLE, slvs.SLVS_E_ARC_OF_CIRCLE):
            raise ValueError(tr('Entity {0} has no edge', h))
        u, v = (Vector(*axis) for axis in self.axes(e["normal"]))
        n = u.cross(v)
        if kind == slvs.SLVS_E_CIRCLE:
            radius = self.params[self.entities[e["distance"]]["param"][0]]
            if radius <= 0:
                raise ValueError(tr('Circle {0} has a nonpositive radius', h))
            circle = Part.Circle(pts[0], n, radius)
            circle.XAxis = u
            return circle.toShape()

        origin, start, end = pts
        a, b = start - origin, end - origin
        circle = Part.Circle(origin, n, a.Length)
        circle.XAxis = a
        if (end - start).Length <= Part.Precision.confusion():
            return circle.toShape()
        # The arc goes counterclockwise about its own normal, even for sweeps > pi.
        sweep = math.atan2(n.dot(a.cross(b)), a.dot(b)) % math.tau
        return Part.ArcOfCircle(circle, 0.0, sweep).toShape()


def index(data):
    return Geometry(data)


def point(data, h):
    return Geometry(data).point(h)


def axes(data, h):
    return Geometry(data).axes(h)


def frame(data, h):
    return Geometry(data).frame(h)


def edge(data, h):
    return Geometry(data).edge(h)


def build(data):
    """Return (compound, stable key -> actual subshape index) for normal geometry."""
    import Part

    geo = Geometry(data)
    shapes, named = [], {}
    for item in data["items"]:
        if item.get("external") or item.get("construction"):
            continue
        h = item["h"]
        e = geo.entities[h]
        kind = e["type"]
        if kind in (slvs.SLVS_E_POINT_IN_2D, slvs.SLVS_E_POINT_IN_3D):
            vertex = Part.Vertex(*geo.point(h))
            named[f"slvsP{h}"] = vertex
            shapes.append(vertex)
            continue
        if kind == slvs.SLVS_E_WORKPLANE:
            continue
        curve = geo.edge(h)
        shapes.append(curve)
        named[f"slvsL{h}"] = curve
        if kind == slvs.SLVS_E_CIRCLE:
            # A seam belongs to this edge. It is not the circle's center point.
            named[f"slvsS{h}"] = curve.firstVertex()
            continue
        pts = [p for p in e["point"] if p]
        start = pts[1] if kind == slvs.SLVS_E_ARC_OF_CIRCLE else pts[0]
        end = pts[-1]
        first, last = curve.firstVertex(), curve.lastVertex()
        if first.isSame(last) and start != end:
            # A closed OCC edge has only one vertex even if the sketch has two.
            last = Part.Vertex(*geo.point(end))
            shapes.append(last)
        named[f"slvsP{start}"] = first
        named[f"slvsP{end}"] = last
    compound = Part.makeCompound(shapes) if shapes else Part.Compound([])
    mapping = {}
    for key, sub in named.items():
        # OpenCASCADE identity is unambiguous even for overlapping points.
        kind, number = compound.findSubShape(sub)
        if not number:
            raise ValueError(tr('Failed to publish subshape {0}', key))
        mapping[key] = f"{kind}{number}"
    return compound, mapping
