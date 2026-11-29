"""Exact convex envelopes for polygonal stock and line/circular-arc sections."""

import math

import FreeCAD as App
import Part

from .geometry import TOLERANCE, placed, solid


def _polygon(points):
    points = sorted(set(points))
    def cross(a, b, c):
        return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])
    def half(items):
        result = []
        for p in items:
            while len(result) > 1 and cross(result[-2], result[-1], p) <= TOLERANCE:
                result.pop()
            result.append(p)
        return result
    return half(points)[:-1] + half(reversed(points))[:-1]


def section_hull(cap):
    """Close slots/bores without faceting circular boundaries or rounding corners.

    The hull consists of source arcs and their common supporting tangents.
    Vertex-hull pruning makes the tangent search depend on the outer perimeter,
    rather than the number of slots and bores inside a vendor section.
    """
    if len(cap.Faces) != 1:
        raise ValueError('Convex section hull requires one planar face')
    cap = cap.Faces[0]
    if not isinstance(cap.Surface, Part.Plane):
        raise ValueError('Convex section hull requires a planar face')
    frame = App.Placement(cap.CenterOfMass,
                          App.Rotation(App.Vector(0, 0, 1), cap.normalAt(0, 0)))
    local = placed(cap, frame.inverse())
    points = _polygon([(v.Point.x, v.Point.y) for v in local.Vertexes])
    arcs = []
    for e in local.Edges:
        if isinstance(e.Curve, Part.Circle):
            arcs.append(e)
        elif not isinstance(e.Curve, Part.Line):
            raise ValueError('Convex section hull requires lines or circular arcs')

    def parameter(edge, p):
        u = edge.Curve.parameter(p)
        u += math.ceil((edge.FirstParameter-u-TOLERANCE)/(2*math.pi))*2*math.pi
        return u if u <= edge.LastParameter + TOLERANCE else None

    def support(edge, n):
        c = edge.Curve
        p = c.Center + n*c.Radius
        return p.dot(n) if parameter(edge, p) is not None else max(
            edge.valueAt(u).dot(n) for u in (edge.FirstParameter, edge.LastParameter))

    normals = []
    for a, b in zip(points, points[1:]+points[:1]):
        n = App.Vector(b[1]-a[1], a[0]-b[0], 0)
        if n.Length > TOLERANCE:
            n.normalize()
            normals.append((n, App.Vector(*a, 0).dot(n)))
    arcs = [e for e in arcs if not normals or any(
        support(e, n) > c + TOLERANCE for n, c in normals)]
    sites = [(App.Vector(*p, 0), 0, None) for p in points]
    sites += [(e.Curve.Center, e.Curve.Radius, e) for e in arcs]
    boundaries, segments = [], {}
    cuts = {i: [e.FirstParameter, e.LastParameter] for i, (_, _, e) in enumerate(sites) if e}

    def height(n):
        return max(support(e, n) if e else c.dot(n) for c, _, e in sites)

    for i, (a, ra, ea) in enumerate(sites):
        for j in range(i):
            b, rb, eb = sites[j]
            d = b-a
            length = d.Length
            if length <= abs(ra-rb)+TOLERANCE:
                continue
            d /= length
            k = (ra-rb)/length
            h = math.sqrt(max(0, 1-k*k))
            for sign in (-1, 1):
                n = d*k + App.Vector(-d.y, d.x, 0)*(sign*h)
                pa, pb = a+n*ra, b+n*rb
                ua = parameter(ea, pa) if ea else 0
                ub = parameter(eb, pb) if eb else 0
                if ua is None or ub is None or height(n) > pa.dot(n)+TOLERANCE:
                    continue
                key = tuple(round(v, 7) for v in (n.x, n.y, pa.dot(n)))
                if (pa-pb).Length > TOLERANCE:
                    segments.setdefault(key, []).extend((pa, pb))
                if ea:
                    cuts[i].append(ua)
                if eb:
                    cuts[j].append(ub)
    for key, points_on_line in segments.items():
        tangent = App.Vector(-key[1], key[0], 0)
        ordered = sorted(points_on_line, key=lambda p: p.dot(tangent))
        boundaries.append(Part.makeLine(ordered[0], ordered[-1]))
    for i, values in cuts.items():
        e = sites[i][2]
        values = sorted(set(values))
        for u, v in zip(values, values[1:]):
            if v-u <= TOLERANCE:
                continue
            p = e.valueAt((u+v)/2)
            n = (p-e.Curve.Center).normalize()
            if height(n) <= p.dot(n)+TOLERANCE:
                boundaries.append(e.Curve.toShape(u, v))
    wires = Part.sortEdges(boundaries)
    if len(wires) != 1:
        raise ValueError('Cannot construct an unambiguous convex section hull')
    face = Part.Face(Part.Wire(wires[0]))
    if not face.isValid() or not face.OuterWire.isClosed():
        raise ValueError('Invalid convex section hull')
    return placed(face, frame)


def convex_hull(shape, prism=None):
    """Return (exact hull, optional prismatic representation for fast offsets)."""
    if prism is not None:
        cap, axis, length = prism
        cap = section_hull(cap)
        return solid(cap.extrude(axis*length)), (cap, axis, length)
    if (any(not isinstance(e.Curve, Part.Line) for e in shape.Edges)
            or any(not isinstance(f.Surface, Part.Plane) for f in shape.Faces)):
        raise ValueError('Nonprismatic convex hull requires planar polygonal geometry')
    # SciPy is bundled with FreeCAD 1.1.4; Qhull determines topology only.
    # All face coordinates come from the original exact BRep vertices.
    from scipy.spatial import ConvexHull
    points = [v.Point for v in shape.Vertexes]
    hull = ConvexHull([tuple(p) for p in points])
    faces = []
    for ids, equation in zip(hull.simplices, hull.equations):
        a, b, c = (points[i] for i in ids)
        if (b-a).cross(c-a).dot(App.Vector(*equation[:3])) < 0:
            b, c = c, b
        faces.append(Part.Face(Part.makePolygon([a, b, c, a])))
    return solid(Part.makeSolid(Part.makeShell(faces)).removeSplitter()), None
