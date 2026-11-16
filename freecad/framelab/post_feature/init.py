"""Sweep a Profil along a straight BasePath."""

import json

import FreeCAD as App

from ..core.feature import PostFeature, body_of
from ..core.geometry import line_frame, section_face, vector, xyz


class Init(PostFeature):
    kind = "Init"
    material_categories = ("*",)  # Extrusion has no material-specific machining rule.

    def __init__(self, obj):
        super().__init__(obj)
        for typ, name in (("LinkGlobal", "Profil"), ("String", "AlignmentId"),
                          ("Vector", "Offset"), ("Angle", "Angle"),
                          ("Vector", "ReferenceDirection")):
            obj.addProperty("App::Property" + typ, name, "Init")
        obj.AlignmentId = "center"
        obj.ReferenceDirection = App.Vector(1, 0, 0)

    def compute(self, obj, previous):
        frame, length = line_frame(body_of(obj), obj.ReferenceDirection)
        face = section_face(obj.Profil.Shape)
        points = json.loads(obj.Profil.AlignmentPoints)
        if obj.AlignmentId not in points:
            raise ValueError("Unknown AlignmentId: " + obj.AlignmentId)
        offset = App.Vector(obj.Offset.x, obj.Offset.y, 0)
        face.translate(offset - vector(points[obj.AlignmentId]))
        face.rotate(App.Vector(), App.Vector(0, 0, 1), obj.Angle.Value)
        face.Placement = frame.multiply(face.Placement)
        tangent = frame.Rotation.multVec(App.Vector(0, 0, 1))
        shape = face.extrude(tangent * length)
        data = {"material_category": obj.Profil.MaterialCategory,
                "profil": obj.Profil.AssetId, "profil_version": obj.Profil.AssetVersion,
                "slots": json.loads(obj.Profil.Slots), "alignment_id": obj.AlignmentId,
                "offset": xyz(offset), "angle": obj.Angle.Value,
                "frame_origin": xyz(frame.Base), "frame_rotation": list(frame.Rotation.Q),
                "start": 0.0, "end": length, "operations": []}
        return shape, data

    def parameters(self, obj):
        profil = obj.Profil
        section = None if profil is None else (
            profil.Name, profil.Shape.hashCode(), profil.ErrorMsg, profil.MaterialCategory,
            profil.AssetId, profil.AssetVersion, profil.AlignmentPoints, profil.Slots)
        return (section, obj.AlignmentId, tuple(obj.Offset), obj.Angle.Value,
                tuple(obj.ReferenceDirection))
