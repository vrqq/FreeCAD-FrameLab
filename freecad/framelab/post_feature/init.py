"""Sweep a Profil along an open BasePath, preserving its holes."""

import json

import FreeCAD as App
import Part

from ..core.feature import PostFeature, body_of
from ..core.geometry import path_edge, path_frame, section_face, sweep_section, vector, xyz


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
        body = body_of(obj)
        edge = path_edge(body)
        frame, length = path_frame(body, obj.ReferenceDirection)
        if 'BasePathReference' in body.PropertiesList:
            from ..core.attachment import attachment_frame
            inverse = attachment_frame(body).inverse()
            frame = inverse.multiply(frame)
            edge.Placement = inverse.multiply(edge.Placement)
        face = section_face(obj.Profil.Shape)
        points = json.loads(obj.Profil.AlignmentPoints)
        if obj.AlignmentId not in points:
            raise ValueError("Unknown AlignmentId: " + obj.AlignmentId)
        offset = App.Vector(obj.Offset.x, obj.Offset.y, 0)
        face.translate(offset - vector(points[obj.AlignmentId]))
        face.rotate(App.Vector(), App.Vector(0, 0, 1), obj.Angle.Value)
        face.Placement = frame.multiply(face.Placement)
        tangent = frame.Rotation.multVec(App.Vector(0, 0, 1))
        straight = isinstance(edge.Curve, Part.Line)
        shape = face.extrude(tangent * length) if straight else sweep_section(face, edge)
        data = {"material_category": obj.Profil.MaterialCategory,
                "profil": obj.Profil.AssetId, "profil_version": obj.Profil.AssetVersion,
                "slots": json.loads(obj.Profil.Slots), "alignment_id": obj.AlignmentId,
                "offset": xyz(offset), "angle": obj.Angle.Value,
                "frame_origin": xyz(frame.Base), "frame_rotation": list(frame.Rotation.Q),
                "start": 0.0, "end": length, "operations": [],
                "path_type": "Line" if straight else "Curve"}
        return shape, data

    def execute(self, obj):
        super().execute(obj)
        # Attachment can update Body.Placement during compute. Cache the final
        # input signature so the next idle recompute does not rebuild Init.
        try:
            self._input_key = self.input_key(obj)
        except Exception:
            pass

    def parameters(self, obj):
        profil = obj.Profil
        section = None if profil is None else (
            profil.Name, profil.Shape.hashCode(), profil.ErrorMsg, profil.MaterialCategory,
            profil.AssetId, profil.AssetVersion, profil.AlignmentPoints, profil.Slots)
        body = body_of(obj)
        attachment = None
        if 'BasePathReference' in body.PropertiesList:
            from ..core.feature import placement_key
            attachment = (str(body.MapMode), body.MapReversed, body.MapPathParameter,
                          placement_key(body.AttachmentOffset),
                          tuple((o.Name, tuple(names)) for o, names in body.AttachmentSupport),
                          getattr(body.BasePathReference, 'Name', None))
        return (section, obj.AlignmentId, tuple(obj.Offset), obj.Angle.Value,
                tuple(obj.ReferenceDirection), attachment)
