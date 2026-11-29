"""A face linked to a closed boundary selected across source objects."""

import FreeCAD as App
import Part

from .context import is_part
from .feature import placement_key
from .geometry import TOLERANCE
from .transaction import transaction
from .subelements import capture_link_property, subelement_key, subelement_shape, tracked_link


def _source_edges(links):
    if not links:
        raise ValueError("Select edges or Line/Wire objects forming one closed boundary")
    edges, keys = [], []
    for obj, names in links:
        if obj is None:
            raise ValueError("A source edge is missing")
        ancestor = obj.getGlobalPlacement().multiply(obj.Placement.inverse())
        for name in names or [""]:
            shape = subelement_shape(obj, name)
            if shape is None or shape.isNull():
                raise ValueError("A source edge is missing")
            if name and shape.ShapeType != "Edge":
                raise ValueError("Select edges, not vertices or faces")
            if not name and (not shape.Edges or shape.Faces):
                raise ValueError("Select Edge subelements or Line/Wire objects")
            keys.append((subelement_key(obj, name, shape), placement_key(ancestor)))
            for edge in shape.Edges:
                edge = edge.copy()
                edge.Placement = ancestor.multiply(edge.Placement)
                edges.append(edge)
    return edges, tuple(keys)


def _same_boundary(face, edges):
    # Check both directions: a valid filling can still omit or replace edges.
    boundary = Part.makeCompound(face.Edges)
    source = Part.makeCompound(edges)
    return all(target.distToShape(Part.Vertex(point))[0] <= 1e-6
               for curves, target in ((edges, boundary), (face.Edges, source))
               for edge in curves for point in edge.discretize(17))


def face_from_edges(edges):
    """Build one planar, ruled or filled face without adding closing segments."""
    groups = Part.sortEdges(edges)
    if len(groups) != 1:
        raise ValueError("Selected edges must form one connected closed boundary")
    ordered = groups[0]
    wire = Part.Wire(ordered)
    if not wire.isClosed() or not wire.isValid():
        raise ValueError("Selected edges must form a valid closed boundary without branches")
    try:
        face = Part.Face(wire)
        if face.isValid() and face.Area > TOLERANCE:
            return face
        raise ValueError("Selected edges form a crossing or degenerate planar boundary")
    except Part.OCCError:
        pass
    # Preserve exact curves for four-sided boundaries such as two matching
    # Sketch B-splines joined by Lines. Try both pairs of opposite sides.
    if len(ordered) == 4:
        for index in (0, 1):
            try:
                face = Part.makeRuledSurface(ordered[index], ordered[index + 2])
                if face.isValid() and face.Area > TOLERANCE and _same_boundary(face, ordered):
                    return face
            except Part.OCCError:
                pass
    filling = Part.BRepOffsetAPI.MakeFilling()
    filling.setConstrParam(Tol3d=TOLERANCE)
    for edge in ordered:
        filling.add(edge, 0)
    filling.build()
    if filling.isDone() and filling.G0Error() <= 1e-6:
        face = filling.shape()
        if face.isValid() and face.Area > TOLERANCE and _same_boundary(face, ordered):
            return face
    raise ValueError("Cannot create a valid face matching the selected closed boundary")


class ClosedEdgeFace:
    def __init__(self, obj):
        obj.addProperty("App::PropertyLinkSubListGlobal", "Edges", "Face",
                        "Source edges forming one closed boundary")
        obj.addProperty("App::PropertyString", "ErrorMsg", "Face")
        obj.setEditorMode("ErrorMsg", 1)
        obj.Proxy = self
        self._snapshot = None

    def snapshot(self, obj):
        return (_source_edges(obj.Edges)[1], placement_key(obj.getGlobalPlacement()))

    def mustExecute(self, obj):
        try:
            return self._snapshot != self.snapshot(obj)
        except Exception:
            return True

    def execute(self, obj):
        try:
            snapshot = self.snapshot(obj)
            if (self._snapshot == snapshot and not obj.ErrorMsg
                    and getattr(self, "_shape_key", None) == obj.Shape.hashCode()):
                return
            face = face_from_edges(_source_edges(obj.Edges)[0])
            # Bake the world-to-local transform into the geometry. Shape
            # assignment keeps the feature's Placement, replacing locations.
            face.transformShape(obj.getGlobalPlacement().inverse().toMatrix(), True)
            face.Placement = obj.Placement
            obj.Shape = face
            obj.ErrorMsg = ""
            self._snapshot = snapshot
            self._shape_key = obj.Shape.hashCode()
        except Exception as error:
            obj.Shape = Part.Shape()
            message = str(error)
            if obj.ErrorMsg != message:
                App.Console.PrintWarning("FrameLab: " + obj.Label + ": " + message + "\n")
            obj.ErrorMsg = message
            self._snapshot = None

    def onDocumentRestored(self, obj):
        self._snapshot = None

    def onChanged(self, obj, prop):
        if prop == 'Edges':
            capture_link_property(obj, prop)

    def dumps(self):
        return None

    def loads(self, state):
        self._snapshot = None


def create_face(links, *, parent=None):
    """Links are (object, ['EdgeN', ...]); whole Line/Wire objects are accepted."""
    # LinkSubList drops entries with an empty subelement list.
    links = [(obj, list(names) or [""]) for obj, names in links]
    if not links or any(obj is None for obj, _ in links):
        raise ValueError("Select edges forming one closed boundary")
    doc = links[0][0].Document
    if any(obj.Document != doc for obj, _ in links) or (parent and parent.Document != doc):
        raise ValueError("Edges and active container must belong to the same document")
    if parent and not is_part(parent):
        raise ValueError("A Face must be placed in a Part or Assembly, never a Body")
    if parent and any(parent == obj or parent in obj.OutListRecursive for obj, _ in links):
        raise ValueError("A source depends on the active Part; placing Face there would create a cycle")
    face_from_edges(_source_edges(links)[0])
    with transaction(doc, "Create Face from selected closed edges"):
        face = doc.addObject("Part::FeaturePython", "Face")
        ClosedEdgeFace(face)
        face.Edges = [tracked_link(*link) for link in links]
        if parent:
            parent.addObject(face)
        if App.GuiUp:
            face.ViewObject.Proxy = 0
        face.OutListRecursive
        doc.recompute()
        if face.ErrorMsg:
            raise ValueError(face.ErrorMsg)
    return face
