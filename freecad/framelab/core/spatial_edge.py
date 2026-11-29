"""Parametric spatial edges derived from sketch projections or existing edges."""

import FreeCAD as App
import Part

from .context import is_part
from .feature import placement_key
from .transaction import transaction

MODES = ('OffsetEdge', 'NewProjectedLine', 'TrimEdgeB', 'EdgeTranslateB', 'EdgeTranslateE', 'NewLine')
COPY_MODES = ('OffsetEdge', 'EdgeTranslateB', 'EdgeTranslateE')
TOLERANCE = 1e-6


def is_container(obj):
    return obj is not None and (is_part(obj) or obj.isDerivedFrom('PartDesign::Body'))


def normalize_inputs(inputs):
    """Return ordered (object, subelement) pairs, retaining repeated objects."""
    result = []
    for obj, name in inputs:
        if obj is None:
            raise ValueError('An input object is missing')
        if isinstance(name, (list, tuple)):
            if len(name) > 1:
                raise ValueError('Choose one Edge or Vertex for each input')
            name = name[0] if name else ''
        if not isinstance(name, str):
            raise ValueError('Input subelement names must be strings')
        if name:
            # Resolve selection paths such as Body.Sketch.Vertex1 to the
            # actual owner, whose global placement includes its containers.
            path = obj.getSubObjectList(name)
            if any(item.isDerivedFrom('App::Link') for item in path):
                raise ValueError('Select geometry directly, not through an App::Link')
            owner = obj.getSubObject(name, 1)
            if owner is not None and owner != obj:
                obj, name = owner, name.rsplit('.', 1)[-1]
        else:
            shape = getattr(obj, 'Shape', None)
            if shape is None or shape.isNull():
                raise ValueError('Select an Edge or Vertex')
            if shape.ShapeType not in ('Edge', 'Vertex'):
                if not shape.Faces and len(shape.Edges) == 1:
                    name = 'Edge1'
                elif not shape.Edges and len(shape.Vertexes) == 1:
                    name = 'Vertex1'
                else:
                    raise ValueError('Select individual Edge or Vertex subelements')
        shape = obj.getSubObject(name) if name else obj.Shape
        if shape is None or shape.isNull() or shape.ShapeType not in ('Edge', 'Vertex'):
            raise ValueError('Select Edge or Vertex subelements, not faces')
        result.append((obj, name))
    return result


def input_links(obj):
    if len(obj.Input) != len(obj.InputElements):
        raise ValueError('An input was deleted; select the Edge and Vertex inputs again')
    # LinkSubList groups entries by object. Input preserves the original
    # interleaving, while each object's subnames retain their relative order.
    grouped = {}
    for source, elements in obj.References:
        grouped.setdefault(source, []).extend(elements)
    names = {source: iter(elements) for source, elements in grouped.items()}
    try:
        return [(source, next(names[source])) for source in obj.Input]
    except (KeyError, StopIteration):
        raise ValueError('Input references are inconsistent; edit them with SpatialEdgeMaker') from None


def _member(obj, parent):
    pending, seen = [obj], set()
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        if current == parent and current != obj:
            return True
        seen.add(current)
        for owner in (current.getParentGroup(), current.getParentGeoFeatureGroup()):
            if owner is not None:
                pending.append(owner)
    return False


def _check_context(links, parent, target=None):
    if not is_container(parent):
        raise ValueError('Activate a Body or Part before creating a spatial edge')
    for obj, _ in links:
        if obj.Document != parent.Document:
            raise ValueError('Inputs and active container must belong to the same document')
        if obj == parent or parent in obj.OutListRecursive:
            raise ValueError('An input depends on the output container and would create a cycle')
        if target is not None and (obj == target or target in obj.OutListRecursive):
            raise ValueError('A spatial edge cannot depend on itself or its dependants')
        if getattr(obj, 'ErrorMsg', ''):
            raise ValueError(obj.Label+': '+obj.ErrorMsg)


def _world(link):
    obj, name = link
    shape = obj.getSubObject(name) if name else obj.Shape
    ancestor = obj.getGlobalPlacement().multiply(obj.Placement.inverse())
    shape = shape.transformed(ancestor.toMatrix(), True)
    return shape.Edges[0] if shape.ShapeType == 'Edge' else shape.Vertexes[0]


def _plane(link):
    obj, _ = link
    if not obj.isDerivedFrom('Sketcher::SketchObject'):
        raise ValueError('OffsetEdge and NewProjectedLine require inputs belonging to sketches')
    pose = obj.getGlobalPlacement()
    return obj, pose.Base, pose.Rotation.multVec(App.Vector(0, 0, 1)).normalize()


def _perpendicular(first, second):
    a, _, n = _plane(first)
    b, _, m = _plane(second)
    if a == b or abs(n.dot(m)) > 1e-7:
        raise ValueError('Choose two distinct sketches on perpendicular planes')
    return n, m


def _projected_point(first, second):
    n, m = _perpendicular(first, second)
    a, b = _world(first).Point, _world(second).Point
    _, origin, _ = _plane(second)
    point = a+n*n.dot(b-a)
    if (point-m*m.dot(point-origin)-b).Length > TOLERANCE:
        raise ValueError('The vertex projections disagree along the planes\' common axis')
    return point


def endpoints(edge):
    points = [edge.valueAt(edge.FirstParameter), edge.valueAt(edge.LastParameter)]
    return points[::-1] if edge.Orientation == 'Reversed' else points


def spatial_edge_shape(inputs, mode, *, parent, target=None):
    """Compute all result edges as one world-space shape, without document edits."""
    shapes = [_single_edge_shape(links, mode, parent=parent, target=target)
              for links in operation_inputs(inputs, mode)]
    return shapes[0] if len(shapes) == 1 else Part.makeCompound(shapes)


def _single_edge_shape(inputs, mode, *, parent, target=None):
    if mode not in MODES:
        raise ValueError('Unknown spatial-edge mode: '+str(mode))
    links = normalize_inputs(inputs)
    _check_context(links, parent, target)
    shapes = [_world(link) for link in links]
    edges = [(link, shape) for link, shape in zip(links, shapes) if shape.ShapeType == 'Edge']
    vertices = [(link, shape) for link, shape in zip(links, shapes) if shape.ShapeType == 'Vertex']
    if mode == 'NewProjectedLine':
        if len(vertices) != 4 or edges:
            raise ValueError('Select four sketch vertices: projection pair 1, then projection pair 2')
        if {obj for obj, _ in links[:2]} != {obj for obj, _ in links[2:]}:
            raise ValueError('Both projection pairs must use the same two sketches')
        start, end = _projected_point(*links[:2]), _projected_point(*links[2:])
        if (end-start).Length <= TOLERANCE:
            raise ValueError('The reconstructed line endpoints must be distinct')
        result = Part.makeLine(start, end)
    elif mode == 'NewLine':
        if len(vertices) != 2 or edges:
            raise ValueError('Select two vertices to connect directly')
        if any(not _member(obj, parent) for obj, _ in links):
            raise ValueError('Line inputs must be inside the active container\'s Group')
        start, end = (shape.Point for _, shape in vertices)
        if (end-start).Length <= TOLERANCE:
            raise ValueError('Line endpoints must be distinct')
        result = Part.makeLine(start, end)
    else:
        count = 2 if mode == 'TrimEdgeB' else 1
        if len(edges) != 1 or len(vertices) != count:
            raise ValueError('Select one edge and '+str(count)+' vertex input'+('s' if count > 1 else ''))
        link, result = edges[0]
        if mode == 'OffsetEdge':
            normal, _ = _perpendicular(link, vertices[0][0])
            _, origin, _ = _plane(link)
            result.translate(normal*normal.dot(vertices[0][1].Point-origin))
        elif mode == 'TrimEdgeB':
            if result.isClosed():
                raise ValueError('Select an open edge for unambiguous trimming')
            parameters = []
            for _, vertex in vertices:
                if result.distToShape(vertex)[0] > TOLERANCE:
                    raise ValueError('Both trim vertices must lie on the selected edge')
                parameter = result.Curve.parameter(vertex.Point)
                if result.Curve.isPeriodic():
                    period = result.Curve.LastParameter-result.Curve.FirstParameter
                    middle = (result.FirstParameter+result.LastParameter)/2
                    parameter += round((middle-parameter)/period)*period
                if (result.Curve.value(parameter)-vertex.Point).Length > TOLERANCE:
                    raise ValueError('Cannot resolve a trim vertex on the selected curve')
                parameters.append(parameter)
            first, last = sorted(parameters)
            if (vertices[0][1].Point-vertices[1][1].Point).Length <= TOLERANCE:
                raise ValueError('Choose two distinct trim vertices')
            trimmed = result.Curve.toShape(first, last)
            if result.Orientation == 'Reversed':
                trimmed.reverse()
            result = trimmed
        else:
            if any(not _member(obj, parent) for obj, _ in links):
                raise ValueError('Translation inputs must be inside the active container\'s Group')
            point = endpoints(result)[int(mode == 'EdgeTranslateE')]
            result.translate(vertices[0][1].Point-point)
    if result.isNull() or not result.isValid() or result.Length <= TOLERANCE:
        raise ValueError('The operation must produce one valid nonzero Edge')
    return result


def operation_inputs(inputs, mode):
    """Split copy inputs into edge/vertex pairs in their selected order."""
    links = normalize_inputs(inputs)
    if mode not in COPY_MODES:
        return [links]
    edges, vertices = [], []
    for link in links:
        (edges if _world(link).ShapeType == 'Edge' else vertices).append(link)
    if len(edges) == 1 and vertices:
        return [[edges[0], vertex] for vertex in vertices]
    if mode == 'OffsetEdge' and len(vertices) == 1 and edges:
        return [[edge, vertices[0]] for edge in edges]
    raise ValueError('Select one edge and target vertices'+
                     (', or one target vertex and sketch edges' if mode == 'OffsetEdge' else ''))


def mode_errors(inputs, *, parent, target=None):
    """Return per-button validation messages; empty strings denote valid modes."""
    result = {}
    for mode in MODES:
        try:
            spatial_edge_shape(inputs, mode, parent=parent, target=target)
            result[mode] = ''
        except Exception as error:
            result[mode] = str(error) or type(error).__name__
    return result


def sync_modes(obj):
    """Keep existing four-projection NewLine objects under their renamed mode."""
    previous = obj.getEnumerationsOfProperty('Mode')
    if previous == list(MODES):
        return
    current = str(obj.Mode)
    if current == 'NewLine' and 'NewProjectedLine' not in previous:
        current = 'NewProjectedLine'
    obj.Mode = list(MODES)
    obj.Mode = current


class SpatialEdge:
    def __init__(self, obj):
        self.Object = obj
        obj.addProperty('App::PropertyLinkList', 'Input', 'SpatialEdgeMaker',
                        'Source objects in selection order; InputElements identifies their subelements')
        obj.addProperty('App::PropertyStringList', 'InputElements', 'SpatialEdgeMaker')
        obj.setEditorMode('InputElements', 1)
        obj.addProperty('App::PropertyLinkSubList', 'References', 'SpatialEdgeMaker',
                        'Native subelement references for topological-name tracking')
        obj.setEditorMode('References', 2)
        obj.setEditorMode('Input', 1)
        obj.addProperty('App::PropertyEnumeration', 'Mode', 'SpatialEdgeMaker')
        obj.Mode = list(MODES)
        obj.addProperty('App::PropertyString', 'ErrorMsg', 'SpatialEdgeMaker')
        obj.setEditorMode('ErrorMsg', 1)
        if 'BaseFeature' in obj.PropertiesList:
            obj.BaseFeature = None
            obj.setEditorMode('BaseFeature', 1)
        obj.Proxy = self
        self.loads(None)

    def snapshot(self, obj):
        links = normalize_inputs(input_links(obj))
        sources = []
        for source, name in links:
            shape = source.getSubObject(name) if name else source.Shape
            sources.append((source.Name, name, shape.hashCode(),
                            placement_key(source.getGlobalPlacement()), getattr(source, 'ErrorMsg', '')))
        return str(obj.Mode), tuple(sources), placement_key(obj.getGlobalPlacement())

    def mustExecute(self, obj):
        try:
            return self._snapshot != self.snapshot(obj) or self._shape_key != obj.Shape.hashCode()
        except Exception:
            return True

    def execute(self, obj):
        if not self.mustExecute(obj):
            return
        try:
            sync_modes(obj)
            shape = spatial_edge_shape(input_links(obj), str(obj.Mode),
                                       parent=obj.getParentGeoFeatureGroup(), target=obj)
            names = [name for _, name in input_links(obj)]
            if obj.InputElements != names:
                obj.InputElements = names
            obj.Shape = _local_shape(obj, shape)
            obj.ErrorMsg = ''
        except Exception as error:
            message = str(error) or type(error).__name__
            if obj.ErrorMsg != message:
                App.Console.PrintWarning('FrameLab '+obj.Label+': '+message+'\n')
            obj.Shape = Part.Shape()
            obj.ErrorMsg = message
        try:
            self._snapshot = self.snapshot(obj)
        except Exception:
            self._snapshot = None
        self._shape_key = obj.Shape.hashCode()

    def onChanged(self, obj, prop):
        if prop == 'BaseFeature' and obj.BaseFeature is not None:
            obj.BaseFeature = None

    def onDocumentRestored(self, obj):
        self.Object = obj
        self._snapshot = self._shape_key = None
        sync_modes(obj)
        if 'BaseFeature' in obj.PropertiesList:
            obj.BaseFeature = None
        if App.GuiUp:
            from ..gui.spatial_edge_panel import install, restore_visibility
            install()
            if obj.isDerivedFrom('PartDesign::FeaturePython'):
                restore_visibility(obj, self._saved_visibility)

    def getViewProviderName(self, obj):
        # PartDesign's native provider hides every other feature when shown.
        # Independent reference edges use the normal BRep provider instead.
        return ('PartGui::ViewProviderPartExt' if obj.isDerivedFrom('PartDesign::FeaturePython')
                else 'PartGui::ViewProviderPython')

    def dumps(self):
        # Native Body restoration may hide references before onDocumentRestored.
        # Persist their actual saved visibility separately from that transient state.
        return {'visible': self.Object.Visibility}

    def loads(self, state):
        self._snapshot = self._shape_key = None
        self._saved_visibility = state.get('visible') if isinstance(state, dict) else None


def _assign(obj, links, mode):
    sync_modes(obj)
    obj.Input = [source for source, _ in links]
    obj.InputElements = [name for _, name in links]
    obj.References = [(source, [name]) for source, name in links]
    obj.Mode = mode


def _local_shape(obj, shape):
    # Bake both the operation's location (e.g. translate) and world-to-local
    # pose. Shape assignment replaces the top-level location with Placement.
    pose = obj.getGlobalPlacement().inverse().multiply(shape.Placement)
    shape.Placement = App.Placement()
    shape.transformShape(pose.toMatrix(), True)
    shape.Placement = obj.Placement
    return shape


def _set_world_shape(obj, shape):
    obj.Shape = _local_shape(obj, shape)
    obj.ErrorMsg = ''
    obj.Proxy._snapshot = obj.Proxy.snapshot(obj)
    obj.Proxy._shape_key = obj.Shape.hashCode()


def create_spatial_edge(inputs, mode, *, parent):
    """Create one linked feature containing all result edges."""
    links = normalize_inputs(inputs)
    shape = spatial_edge_shape(links, mode, parent=parent)
    return _create_spatial_edge(links, mode, parent, shape)


def _create_spatial_edge(links, mode, parent, shape):
    doc = parent.Document
    with transaction(doc, 'SpatialEdgeMaker: '+mode):
        body = parent.isDerivedFrom('PartDesign::Body')
        obj = (doc.addObject('PartDesign::FeaturePython', 'Edge', viewType='PartGui::ViewProviderPartExt')
               if body else doc.addObject('Part::FeaturePython', 'Edge'))
        SpatialEdge(obj)
        _assign(obj, links, mode)
        if body:
            # Body.addObject normally rewires the solid history, changes Tip,
            # and hides other features. Restore those states for reference edges.
            members, tip = list(parent.Group), parent.Tip
            bases = [(item, item.BaseFeature) for item in members if 'BaseFeature' in item.PropertiesList]
            visible = [(item, item.Visibility) for item in members] if App.GuiUp else []
            parent.addObject(obj)
            parent.Group = members+[obj]
            for item, base in bases:
                if item.BaseFeature != base:
                    item.BaseFeature = base
            parent.Tip = tip
            for item, visibility in visible:
                item.Visibility = visibility
            obj.BaseFeature = None
        else:
            parent.addObject(obj)
        if App.GuiUp:
            from ..gui.spatial_edge_panel import SpatialEdgeViewProvider, install
            install()
            if body:
                obj.ViewObject.LineColor = (0.2, 0.6, 0.85)
                obj.ViewObject.LineWidth = 2.0
            else:
                SpatialEdgeViewProvider(obj.ViewObject)
        obj.OutListRecursive
        _set_world_shape(obj, shape)
        doc.recompute()
        if obj.ErrorMsg:
            raise ValueError(obj.ErrorMsg)
        if App.GuiUp:
            if body:
                parent.ViewObject.DisplayModeBody = 'Through'
            obj.Visibility = True
    return obj


def update_spatial_edge(obj, *, inputs=None, mode=None):
    if not isinstance(getattr(obj, 'Proxy', None), SpatialEdge):
        raise ValueError('Select a SpatialEdgeMaker edge')
    links = normalize_inputs(input_links(obj) if inputs is None else inputs)
    mode = str(obj.Mode) if mode is None else mode
    shape = spatial_edge_shape(links, mode, parent=obj.getParentGeoFeatureGroup(), target=obj)
    with transaction(obj.Document, 'Edit SpatialEdgeMaker: '+mode):
        _assign(obj, links, mode)
        _set_world_shape(obj, shape)
        obj.Document.recompute()
        if obj.ErrorMsg:
            raise ValueError(obj.ErrorMsg)
    return obj


def apply_spatial_edges(inputs, mode, *, parent, edge=None):
    """Commit one feature for the complete operation, returning its result list."""
    if edge is not None:
        if not isinstance(getattr(edge, 'Proxy', None), SpatialEdge):
            raise ValueError('Select a SpatialEdgeMaker edge')
        if edge.getParentGeoFeatureGroup() != parent:
            raise ValueError('The edited edge must belong to the output container')
        return [update_spatial_edge(edge, inputs=inputs, mode=mode)]
    return [create_spatial_edge(inputs, mode, parent=parent)]
