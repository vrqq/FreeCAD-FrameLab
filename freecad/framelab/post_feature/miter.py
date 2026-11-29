"""Locate an endpoint-local cutting plane and extend stock to the whole plane."""

import json
import math

import FreeCAD as App

from ..core.feature import PostFeature
from ..core.geometry import TOLERANCE, clip_plane, end_caps, extend_to_plane, vector, xyz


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
        normal = App.Vector(obj.PlaneNormal)
        if normal.Length <= TOLERANCE:
            raise ValueError("PlaneNormal must be nonzero")
        normal.normalize()
        if abs(normal.z) < math.cos(math.radians(80)):
            raise ValueError("PlaneNormal must be within 80 degrees of the endpoint tangent")
        end = int(obj.Side == 'End')
        rotation = App.Rotation(*data['path_rotations'][end])
        tangent = rotation.multVec(App.Vector(0, 0, 1))
        sign = -1 if obj.Side == "Start" else 1
        key = obj.Side.lower()
        extension = obj.Extension.Value
        data[key] += sign * extension
        if data["end"] - data["start"] <= TOLERANCE:
            raise ValueError("Extension removes the entire path interval")
        origin = vector(data['path_endpoints'][end]) + tangent * (
            data[key] - (data['path_length'] if end else 0))
        # Both endpoint frames use +Z along Start -> End; normal sign is immaterial.
        inward = rotation.multVec(normal) * (-sign if normal.z > 0 else sign)
        # Extension locates the plane, not the maximum available stock length.
        # Even zero/negative Extension can need material on the far side of an
        # oblique plane. Extend along the tangent until the entire cap reaches it.
        caps = end_caps(previous.Shape, tangent * sign,
                        vector(data['path_endpoints'][end]), vector(data['path_endpoints'][1 - end]))
        extended = extend_to_plane(previous.Shape, tangent * sign, origin, inward, caps)
        shape = clip_plane(extended, origin, inward)
        data["operations"].append({"type": "Miter", "side": str(obj.Side),
                                   "extension": extension, "plane_normal": xyz(normal),
                                   "plane_origin": xyz(origin)})
        return shape, data

    def parameters(self, obj):
        return (str(obj.Side), obj.Extension.Value, tuple(obj.PlaneNormal))
