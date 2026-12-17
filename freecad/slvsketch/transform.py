"""Sketch-local rigid input for a solver trial. All deltas are absolute from pick time."""
from math import cos, radians, sin

from . import shape, slvs as s
from .i18n import tr

POINTS = (s.SLVS_E_POINT_IN_3D, s.SLVS_E_POINT_IN_2D)
CURVES = (s.SLVS_E_LINE_SEGMENT, s.SLVS_E_CIRCLE, s.SLVS_E_ARC_OF_CIRCLE, s.SLVS_E_CUBIC)


def control_points(entity):
    if entity["type"] in POINTS:
        return (entity["h"],)
    if entity["type"] in CURVES:
        return tuple(entity["point"])
    return ()


def _cross(a, b):
    x, y, z = a
    i, j, k = b
    return y*k-z*j, z*i-x*k, x*j-y*i


def _rotate(vector, axis, angle):
    c, t = cos(radians(angle)), sin(radians(angle))
    along = sum(x*y for x, y in zip(axis, vector)) * (1-c)
    return tuple(c*x + t*y + along*z for x, y, z in zip(vector, _cross(axis, vector), axis))


class Selection:
    def __init__(self, data, handles, plane=0):
        geo = shape.index(data)
        self.points, self.normals = {}, {}
        for h in handles:
            entity = geo.entities[h]
            points = control_points(entity)
            if entity["group"] != 2 or not points:
                raise ValueError(tr("Select editable points or curves."))
            for p in points:
                self.points[p] = geo.point(p)
            if entity["type"] == s.SLVS_E_CIRCLE and not entity["wrkpl"]:
                normal = entity["normal"]
                self.normals[normal] = geo.axes(normal)
        if not self.points:
            raise ValueError(tr("Select editable points or curves."))
        self.center = tuple(sum(coords)/len(self.points) for coords in zip(*self.points.values()))
        planes = {geo.entities[p]["wrkpl"] for p in self.points}
        self.bound = len(planes) == 1 and 0 not in planes
        if self.bound:
            plane = next(iter(planes))
        _, u, v = geo.frame(plane or data["planes"]["XY"])
        self.axes = u, v, _cross(u, v)

    def pivot(self, translation):
        return tuple(x + sum(d*t for d, t in zip(direction, translation))
                     for x, direction in zip(self.center, zip(*self.axes)))

    def targets(self, translation, rotation):
        def rotate(vector):
            for axis, angle in zip(self.axes, rotation):
                if angle:
                    vector = _rotate(vector, axis, angle)
            return vector

        pivot = self.pivot(translation)
        points = {}
        for h, point in self.points.items():
            offset = rotate(tuple(x-y for x, y in zip(point, self.center)))
            points[h] = tuple(x+y for x, y in zip(pivot, offset))
        normals = {h: (rotate(u), rotate(v)) for h, (u, v) in self.normals.items()} if any(rotation) else {}
        return points, normals
