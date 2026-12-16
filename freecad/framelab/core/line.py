"""A parametric Line between two linked vertices or datum points, outside Bodies."""

import FreeCAD as App
import Part

from .feature import placement_key
from .geometry import TOLERANCE
from .context import is_part
from .transaction import transaction
from .subelements import capture_link_property, subelement_shape, tracked_link


def point_world(link):
    obj, names = link
    if obj is None or len(names) > 1:
        raise ValueError("Select one point at each end")
    name = names[0] if names else ""
    if name:
        point = subelement_shape(obj, name)
        if point is None or point.ShapeType != "Vertex":
            raise ValueError("Select vertices, not edges or faces")
        # getSubObject applies the object's placement and nested subpaths,
        # but not placements of containers above that object.
        return obj.getGlobalPlacement().multiply(obj.Placement.inverse()).multVec(point.Point)
    shape = getattr(obj, "Shape", None)
    if shape is not None and len(shape.Vertexes) == 1 and not shape.Edges:
        return obj.getGlobalPlacement().multiply(obj.Placement.inverse()).multVec(shape.Vertexes[0].Point)
    if obj.isDerivedFrom("PartDesign::Point"):
        return obj.getGlobalPlacement().Base
    raise ValueError("Select a point object or a Vertex subelement")


class PointLine:
    def __init__(self, obj):
        obj.addProperty("App::PropertyLinkSubGlobal", "StartPoint", "Line")
        obj.addProperty("App::PropertyLinkSubGlobal", "EndPoint", "Line")
        obj.addProperty("App::PropertyString", "ErrorMsg", "Line")
        obj.setEditorMode("ErrorMsg", 1)
        obj.Proxy = self
        self._snapshot = None

    def snapshot(self, obj):
        return (tuple(point_world(obj.StartPoint)), tuple(point_world(obj.EndPoint)),
                placement_key(obj.getGlobalPlacement()))

    def mustExecute(self, obj):
        try:
            return self._snapshot != self.snapshot(obj)
        except Exception:
            return True

    def execute(self, obj):
        try:
            if (self._snapshot == self.snapshot(obj) and not obj.ErrorMsg
                    and getattr(self, "_shape_key", None) == obj.Shape.hashCode()):
                return
            start, end = point_world(obj.StartPoint), point_world(obj.EndPoint)
            if (end - start).Length <= TOLERANCE:
                raise ValueError("Line endpoints must be distinct")
            inverse = obj.getGlobalPlacement().inverse()
            shape = Part.makeLine(inverse.multVec(start), inverse.multVec(end))
            shape.Placement = obj.Placement
            obj.Shape = shape
            obj.ErrorMsg = ""
            self._snapshot = self.snapshot(obj)
            self._shape_key = obj.Shape.hashCode()
        except Exception as error:
            obj.Shape = Part.Shape()
            obj.ErrorMsg = str(error)
            self._snapshot = None

    def onDocumentRestored(self, obj):
        self._snapshot = None

    def onChanged(self, obj, prop):
        if prop in ('StartPoint', 'EndPoint'):
            capture_link_property(obj, prop, single=True)

    def dumps(self):
        return None

    def loads(self, state):
        self._snapshot = None


def revert_edge(line):
    """Swap a PointLine's linked endpoints in one undoable operation."""
    if not isinstance(getattr(line, "Proxy", None), PointLine):
        raise ValueError("Select a Line created by LineFromPoint")
    with transaction(line.Document, "RevertEdge"):
        start, end = line.StartPoint, line.EndPoint
        line.StartPoint = end
        line.EndPoint = start
        line.Document.recompute()
    return line


def create_line(start, end, *, parent=None):
    """Links are (object, ['VertexN']) or points; parent is a Part or Assembly."""
    start = start if isinstance(start, tuple) else (start, [""])
    end = end if isinstance(end, tuple) else (end, [""])
    doc = start[0].Document
    if end[0].Document != doc or (parent and parent.Document != doc):
        raise ValueError("Points and active container must belong to the same document")
    if parent and not is_part(parent):
        raise ValueError("A Line must be placed in a Part or Assembly, never a Body")
    a, b = point_world(start), point_world(end)
    if (b - a).Length <= TOLERANCE:
        raise ValueError("Line endpoints must be distinct")
    if parent and any(parent == link[0] or parent in link[0].OutListRecursive for link in (start, end)):
        raise ValueError("A selected point depends on the active Part; placing Line there would create a cycle")
    with transaction(doc, "Create Line from two points"):
        line = doc.addObject("Part::FeaturePython", "Line")
        PointLine(line)
        line.StartPoint = tracked_link(*start, single=True)
        line.EndPoint = tracked_link(*end, single=True)
        if parent:
            parent.addObject(line)
        if App.GuiUp:
            line.ViewObject.Proxy = 0
        line.OutListRecursive
        doc.recompute()
        if line.ErrorMsg:
            raise ValueError(line.ErrorMsg)
    return line
