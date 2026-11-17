"""Sweep a Profil along an open BasePath, preserving its holes."""

import json

import FreeCAD as App
import Part

from ..core.feature import PostFeature, body_of, body_snapshot
from ..core.context import parent_of, scope_of
from ..core.geometry import path_edge, edge_frame, section_face, sweep_section, vector, xyz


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
        container = getattr(parent_of(body), 'Name', None)
        before = json.loads(obj.ProcessData)
        if 'reference_container' in before and before['reference_container'] != container:
            # Native reparenting may eject both Body and support to root.
            # Persist the old reference direction, independent of either parent.
            obj.ReferenceDirection = scope_of(body).Rotation.inverted().multVec(
                vector(before['reference_direction_world']))
        inverse = None
        if 'BasePathReference' in body.PropertiesList:
            from ..core.attachment import attachment_frame
            inverse = attachment_frame(body).inverse()
        frame, length = edge_frame(edge, obj.ReferenceDirection)
        if inverse is not None:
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
                "path_type": "Line" if straight else "Curve",
                "reference_container": container,
                "reference_direction_world": xyz(scope_of(body).Rotation.multVec(obj.ReferenceDirection)),
                "path_endpoints": [xyz(edge.valueAt(p)) for p in
                                   (edge.FirstParameter, edge.LastParameter)]}
        return shape, data

    def onDocumentRestored(self, obj):
        body_of(obj).setEditorMode('BasePath', 2)
        super().onDocumentRestored(obj)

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
        return (body_snapshot(obj), section, obj.AlignmentId, tuple(obj.Offset), obj.Angle.Value,
                tuple(obj.ReferenceDirection), attachment)
