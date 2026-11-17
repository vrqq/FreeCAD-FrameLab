"""Locate an endpoint-local cutting plane and extend stock to the whole plane."""

import json

import FreeCAD as App

from ..core.feature import PostFeature
from ..core.geometry import TOLERANCE, clip_plane, extend_to_plane, vector, xyz


class Miter(PostFeature):
    kind = "Miter"
    material_categories = ("*",)  # Pure geometric cut, no tool/material assumptions.

    def __init__(self, obj):
        super().__init__(obj)
        obj.addProperty("App::PropertyEnumeration", "Side", "Miter")
        obj.Side = ["Start", "End"]
        obj.Side = "End"
        # Distance is signed, unlike PropertyLength, and accepts expressions.
        obj.addProperty("App::PropertyDistance", "Extension", "Miter")
        obj.addProperty("App::PropertyVector", "PlaneNormal", "Miter")
        obj.PlaneNormal = App.Vector(0, 0, 1)

    def compute(self, obj, previous):
        data = json.loads(previous.ProcessData)
        if data.get('path_type', 'Line') != 'Line':
            raise ValueError('Miter currently requires a straight BasePath')
        normal = App.Vector(obj.PlaneNormal)
        if normal.Length <= TOLERANCE:
            raise ValueError("PlaneNormal must be nonzero")
        normal.normalize()
        if abs(normal.z) <= TOLERANCE:
            raise ValueError("Cutting plane must intersect the path tangent")
        rotation = App.Rotation(*data["frame_rotation"])
        tangent = rotation.multVec(App.Vector(0, 0, 1))
        sign = -1 if obj.Side == "Start" else 1
        key = obj.Side.lower()
        extension = obj.Extension.Value
        data[key] += sign * extension
        if data["end"] - data["start"] <= TOLERANCE:
            raise ValueError("Extension removes the entire path interval")
        origin = vector(data["frame_origin"]) + tangent * data[key]
        # Both endpoint frames use +Z along Start -> End; normal sign is immaterial.
        inward = rotation.multVec(normal) * (-sign if normal.z > 0 else sign)
        # Extension locates the plane, not the maximum available stock length.
        # Even zero/negative Extension can need material on the far side of an
        # oblique plane. Extend along the tangent until the entire cap reaches it.
        extended = extend_to_plane(previous.Shape, tangent * sign, origin, inward)
        shape = clip_plane(extended, origin, inward)
        data["operations"].append({"type": "Miter", "side": str(obj.Side),
                                   "extension": extension, "plane_normal": xyz(normal),
                                   "plane_origin": xyz(origin)})
        return shape, data

    def parameters(self, obj):
        return (str(obj.Side), obj.Extension.Value, tuple(obj.PlaneNormal))
