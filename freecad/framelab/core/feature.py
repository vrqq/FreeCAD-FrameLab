"""PostFeature contract, snapshots, and explicit downstream error propagation."""

import json

import FreeCAD as App
import Part

from .geometry import solid, solids, vector
from .context import parent_of, scope_of
from .subelements import subelement_shape


def placement_key(placement):
    return tuple(round(value, 10) for value in placement.toMatrix().A)


def body_of(obj):
    body = obj.getParentGeoFeatureGroup()
    if body is None or not getattr(body, "FrameLabBody", False):
        raise ValueError("Feature must belong to a FrameLab Body")
    return body


def body_snapshot(obj):
    """Internal Init dependency key; external consumers use feature_key."""
    body = body_of(obj)
    from .attachment import support_path
    link = support_path(body)
    source = link[0] if link else None
    parent = body.getParentGeoFeatureGroup()
    return (placement_key(body.getGlobalPlacement()),
            getattr(parent_of(body), 'Name', None),
            placement_key(parent.getGlobalPlacement()) if parent else (),
            (source.Name, tuple(link[1]), path_geometry_key(source, link[1]),
             placement_key(source.getGlobalPlacement())) if source else None)


def path_geometry_key(source, names):
    """Track the selected edge, not every other edge of its Sketch.

    Sketch recomputes rebuild OCC topology even when this edge is unchanged;
    hashCode alone is therefore not a geometric change detector for a Line.
    """
    shape = source.Shape
    if len(names) <= 1:
        edge = subelement_shape(source, names[0]) if names and names[0] else shape
        if edge.ShapeType != "Edge" and len(edge.Edges) == 1:
            edge = edge.Edges[0]
        if edge.ShapeType == "Edge" and isinstance(edge.Curve, Part.Line):
            return tuple(tuple(round(v, 10) for v in vertex.Point)
                         for vertex in (edge.Vertexes[0], edge.Vertexes[-1]))
        if edge.ShapeType == 'Edge':
            curve = edge.Curve
            point_key = lambda p: tuple(round(v, 10) for v in p)
            interval = (round(edge.FirstParameter, 10), round(edge.LastParameter, 10))
            if isinstance(curve, Part.BSplineCurve):
                return ('BSpline', interval, curve.Degree, curve.isPeriodic(),
                        tuple(point_key(p) for p in curve.getPoles()),
                        tuple(round(v, 10) for v in curve.getKnots()),
                        tuple(curve.getMultiplicities()),
                        tuple(round(v, 10) for v in curve.getWeights()))
            if isinstance(curve, Part.Circle):
                return ('Circle', interval, point_key(curve.Center), point_key(curve.Axis),
                        round(curve.Radius, 10), point_key(curve.value(0)),
                        point_key(curve.value(1)))
    return shape.hashCode()


def feature_key(obj):
    if obj is None:
        return None
    return (obj.Name, getattr(obj.getParentGeoFeatureGroup(), "Name", None),
            placement_key(scope_of(obj)),
            obj.Shape.hashCode(), getattr(obj, "ProcessData", ""), getattr(obj, "ErrorMsg", ""))


class UpstreamError(ValueError):
    pass


class PostFeature:
    """Subclass compute(obj, previous) -> (complete Shape, complete process dict).

    A custom subclass must declare material_categories and have an importable
    module for FCStd restoration. None is not an implicit wildcard.
    """

    kind = "PostFeature"
    material_categories = ()
    allow_multiple_solids = False
    reference_geometry = False

    def __init__(self, obj):
        self._snapshot = None
        self._input_key = self._output_key = None
        for prop in ("FeatureType", "ErrorMsg", "ProcessData"):
            obj.addProperty("App::PropertyString", prop, "FrameLab")
            obj.setEditorMode(prop, 1)
        obj.FeatureType = self.kind
        obj.ProcessData = "{}"
        obj.addProperty('Part::PropertyPartShape', 'Path', 'FrameLab',
                        'Original path in Body coordinates', 9)
        obj.setEditorMode('Path', 2)
        obj.setEditorMode("Placement", 1)
        obj.Proxy = self

    def mustExecute(self, obj):
        try:
            key = self.input_key(obj)
            if key is not None:
                return (key != getattr(self, "_input_key", None)
                        or self.output_key(obj) != getattr(self, "_output_key", None))
            return self._snapshot != self.dependency_key(obj)
        except Exception:
            # Malformed Body inputs still need execute() to clear stale Shape
            # and publish ErrorMsg; the Body does not touch its member Init.
            return True

    def parameters(self, obj):
        """Opt-in compute inputs. Custom PostFeatures remain uncached by default."""
        return None

    def input_key(self, obj):
        parameters = self.parameters(obj)
        if parameters is None:
            return None
        return self.dependency_key(obj), parameters

    def dependency_key(self, obj):
        return placement_key(scope_of(obj)), feature_key(obj.BaseFeature)

    def path_endpoints(self, obj):
        """Public feature output for joint consumers; never exposes Body.BasePath.

        Init publishes original endpoints in Body coordinates. Every machining
        step carries them forward, independently of its shortened interval.
        """
        if obj.ErrorMsg:
            raise UpstreamError(obj.Label + ': ' + obj.ErrorMsg)
        data = json.loads(obj.ProcessData)
        pose = scope_of(obj)
        return [pose.multVec(vector(p)) for p in data['path_endpoints']]

    def path_frames(self, obj):
        """Original endpoint frames in world coordinates, transported by Init."""
        if obj.ErrorMsg:
            raise UpstreamError(obj.Label + ': ' + obj.ErrorMsg)
        data = json.loads(obj.ProcessData)
        pose = scope_of(obj)
        return [pose.multiply(App.Placement(vector(p), App.Rotation(*q)))
                for p, q in zip(data['path_endpoints'], data['path_rotations'])]

    def output_key(self, obj):
        # Undo/redo or external Shape edits must not reuse an unrelated result.
        return (obj.Shape.hashCode(), obj.ProcessData, obj.ErrorMsg)

    def execute(self, obj):
        key = None
        try:
            key = self.input_key(obj)
            if (key is not None and key == getattr(self, "_input_key", None)
                    and self.output_key(obj) == getattr(self, "_output_key", None)):
                return
            body = body_of(obj)
            if self.kind == "Init":
                previous = None
                profil = obj.Profil
                if profil is None:
                    raise ValueError("Profil is missing")
                if profil.ErrorMsg:
                    raise UpstreamError(profil.ErrorMsg)
                category = profil.MaterialCategory
            else:
                previous = obj.BaseFeature
                if previous is None:
                    raise ValueError("Previous PostFeature is missing")
                if previous.getParentGeoFeatureGroup() != body:
                    raise ValueError("BaseFeature must be in the same Body")
                if getattr(previous, "ErrorMsg", ""):
                    raise UpstreamError(previous.Label + ": " + previous.ErrorMsg)
                if previous.Shape.isNull():
                    raise ValueError("Previous PostFeature has no Shape")
                category = json.loads(previous.ProcessData)["material_category"]
            if "*" not in self.material_categories and category not in self.material_categories:
                raise ValueError(f"{self.kind} does not support material category {category}")
            shape, data = self.compute(obj, previous)
            checked = (solids if self.allow_multiple_solids else solid)(shape)
            obj.Shape = shape if self.reference_geometry else checked
            obj.ProcessData = json.dumps(data, ensure_ascii=False)
            if previous is not None:
                obj.Path = previous.Path
            obj.ErrorMsg = ""
            self._snapshot = self.dependency_key(obj)
        except Exception as error:
            self._snapshot = None
            message = str(error) or type(error).__name__
            changed = obj.ErrorMsg != message
            obj.Shape = Part.Shape()
            obj.ProcessData = "{}"
            obj.Path = Part.Shape()
            obj.ErrorMsg = message
            if changed and not isinstance(error, UpstreamError):
                App.Console.PrintWarning(f"FrameLab {obj.Label}: {message}\n")
        # Init may reposition its attached Body. Store the resulting signature
        # once here, rather than making each subclass repair the cache.
        try:
            self._input_key = self.input_key(obj)
        except Exception:
            self._input_key = key
        self._output_key = self.output_key(obj)

    def onDocumentRestored(self, obj):
        self.loads(None)

    def dumps(self):
        return None

    def loads(self, state):
        self._snapshot = None
        self._input_key = self._output_key = None
