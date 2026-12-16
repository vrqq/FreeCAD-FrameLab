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
        for typ, name in (("LinkGlobal", "Profil"), ("Enumeration", "AlignID"),
                          ("VectorDistance", "XYOffset"), ("Angle", "Angle"),
                          ("Vector", "ReferenceDirection")):
            obj.addProperty("App::Property" + typ, name, "Init")
        obj.AlignID = ["center"]
        obj.ReferenceDirection = App.Vector(1, 0, 0)

    def compute(self, obj, previous):
        body = body_of(obj)
        from ..core.attachment import support_path
        body.BasePath = support_path(body)[0]
        edge = path_edge(body)
        container = getattr(parent_of(body), 'Name', None)
        before = json.loads(obj.ProcessData)
        if 'reference_container' in before and before['reference_container'] != container:
            # Preserve the world reference direction when the Body changes
            # containers, including native reparenting to the document root.
            obj.ReferenceDirection = scope_of(body).Rotation.inverted().multVec(
                vector(before['reference_direction_world']))
        from ..core.attachment import attachment_frame
        inverse = attachment_frame(body).inverse()
        frame, length = edge_frame(edge, obj.ReferenceDirection)
        frame = inverse.multiply(frame)
        edge.Placement = inverse.multiply(edge.Placement)
        face = section_face(obj.Profil.Shape)
        points = json.loads(obj.Profil.AlignmentPoints)
        self.sync_alignment_ids(obj, points)
        if obj.AlignID not in points:
            raise ValueError("Unknown AlignID: " + obj.AlignID)
        offset = App.Vector(obj.XYOffset.x, obj.XYOffset.y, 0)
        face.translate(offset - vector(points[obj.AlignID]))
        face.rotate(App.Vector(), App.Vector(0, 0, 1), obj.Angle.Value)
        face.Placement = frame.multiply(face.Placement)
        tangent = frame.Rotation.multVec(App.Vector(0, 0, 1))
        straight = isinstance(edge.Curve, Part.Line)
        if straight:
            shape, end_rotation = face.extrude(tangent * length), frame.Rotation
        else:
            shape, end_rotation = sweep_section(face, edge, frame.Rotation)
        obj.Path = edge
        data = {"material_category": obj.Profil.MaterialCategory,
                "profil": obj.Profil.AssetId, "profil_version": obj.Profil.AssetVersion,
                "slots": json.loads(obj.Profil.Slots), "alignment_id": obj.AlignID,
                "offset": xyz(offset), "angle": obj.Angle.Value,
                "frame_origin": xyz(frame.Base), "frame_rotation": list(frame.Rotation.Q),
                "start": 0.0, "end": length, "operations": [],
                "path_type": "Line" if straight else "Curve",
                "path_length": length,
                "path_rotations": [list(frame.Rotation.Q), list(end_rotation.Q)],
                "reference_container": container,
                "reference_direction_world": xyz(scope_of(body).Rotation.multVec(obj.ReferenceDirection)),
                "path_endpoints": [xyz(edge.valueAt(p)) for p in
                                   (edge.FirstParameter, edge.LastParameter)]}
        return shape, data

    def onChanged(self, obj, prop):
        if prop == 'Profil':
            self.sync_alignment_ids(obj, json.loads(obj.Profil.AlignmentPoints) if obj.Profil else {'center': [0, 0, 0]})

    def onDocumentRestored(self, obj):
        """Restore the selected semantic ID after FreeCAD rebuilds the enum."""
        saved = json.loads(obj.ProcessData or "{}").get("alignment_id")
        points = json.loads(obj.Profil.AlignmentPoints) if obj.Profil else {"center": [0, 0, 0]}
        self.sync_alignment_ids(obj, points)
        if saved in points:
            obj.AlignID = saved
        super().onDocumentRestored(obj)
        from ..core.api import _normalize_body_group
        _normalize_body_group(body_of(obj))

    @staticmethod
    def sync_alignment_ids(obj, points):
        names = list(points)
        if obj.getEnumerationsOfProperty("AlignID") != names:
            current = str(obj.AlignID)
            obj.AlignID = names
            obj.AlignID = current if current in points else names[0]

    def parameters(self, obj):
        profil = obj.Profil
        section = None if profil is None else (
            profil.Name, profil.Shape.hashCode(), profil.ErrorMsg, profil.MaterialCategory,
            profil.AssetId, profil.AssetVersion, profil.AlignmentPoints, profil.Slots)
        body = body_of(obj)
        from ..core.feature import placement_key
        attachment = (str(body.MapMode), body.MapReversed, body.MapPathParameter,
                      placement_key(body.AttachmentOffset),
                      tuple((o.Name, tuple(names)) for o, names in body.AttachmentSupport),
                      getattr(body.BasePath, 'Name', None))
        return (body_snapshot(obj), section, obj.AlignID, tuple(obj.XYOffset), obj.Angle.Value,
                tuple(obj.ReferenceDirection), attachment)
