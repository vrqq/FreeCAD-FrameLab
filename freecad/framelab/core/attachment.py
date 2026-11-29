"""Native Body attachment with a cycle-free, container-local path reference.

The support is a hidden sibling of the Body, never a child. It links only the
source BasePath. Native attachment otherwise reads a referenced edge in its
source container's coordinates, which is wrong for cross-container paths.
"""
import FreeCAD as App
import Part

from .feature import path_geometry_key, placement_key
from .geometry import base_path_edge
from .context import parent_of, scope_of, shape_to_scope
from .subelements import capture_link_property, tracked_link


class PathReference:
    def __init__(self, obj):
        obj.addProperty('App::PropertyLinkSubGlobal', 'BasePath', 'FrameLab', '', 4)
        obj.addProperty('App::PropertyString', 'ErrorMsg', 'FrameLab')
        obj.setEditorMode('ErrorMsg', 1)
        obj.Proxy = self
        self._key = None

    def key(self, obj):
        source, names = obj.BasePath
        return (source.Name, tuple(names), path_geometry_key(source, names),
                placement_key(source.getGlobalPlacement()), placement_key(scope_of(obj)),
                obj.Shape.hashCode())

    def mustExecute(self, obj):
        try:
            return self._key != self.key(obj)
        except Exception:
            return True

    def execute(self, obj):
        if not self.mustExecute(obj):
            return
        try:
            source, names = obj.BasePath
            edge = base_path_edge(source, names)
            local = edge.transformed(shape_to_scope(source, obj).toMatrix(), True)
            # This helper has one stable Edge1 of its own. Carrying the source
            # element map makes attachment lose Edge1 when BasePath is retargeted.
            obj.Shape = local.Curve.toShape(local.FirstParameter, local.LastParameter)
            obj.ErrorMsg = ''
        except Exception as error:
            obj.Shape = Part.Shape()
            obj.ErrorMsg = str(error)
        try:
            self._key = self.key(obj)
        except Exception:
            self._key = None

    def dumps(self):
        return None

    def loads(self, state):
        self._key = None

    def onDocumentRestored(self, obj):
        obj.setEditorMode('BasePath', 2)
        self.loads(None)

    def onChanged(self, obj, prop):
        if prop == 'BasePath':
            capture_link_property(obj, prop, single=True)


def support_path(body):
    """Resolve the native attachment, unwrapping our coordinate adapter."""
    support = body.AttachmentSupport
    if len(support) != 1 or support[0][0] is None:
        raise ValueError('Attach the Body to exactly one open BasePath edge')
    source, names = support[0]
    if isinstance(getattr(source, 'Proxy', None), PathReference):
        source, names = source.BasePath
    return source, list(names)


def attach_body(body, link):
    """Enable native attachment. Caller owns the transaction/recompute."""
    reference = body.Document.addObject('Part::FeaturePython', 'BasePathReference')
    PathReference(reference)
    reference.Label = body.Label + ' BasePath'
    reference.BasePath = tracked_link(*link, single=True)
    parent = parent_of(body)
    if parent:
        parent.addObject(reference)
    reference.Proxy.execute(reference)
    if reference.ErrorMsg:
        raise ValueError(reference.ErrorMsg)
    if App.GuiUp:
        reference.Visibility = False
        reference.ViewObject.ShowInTree = False
    body.addExtension('Part::AttachExtensionPython')
    body.addProperty('App::PropertyLink', 'BasePathReference', 'FrameLab')
    body.BasePathReference = reference
    body.setEditorMode('BasePathReference', 2)
    body.AttachmentSupport = [(reference, ['Edge1'])]
    body.MapMode = 'NormalToEdge'
    body.MapReversed = True  # NormalToEdge's default Z points against the edge.
    body.positionBySupport()


def attachment_frame(body):
    """Refresh support and return its canonical frame, without the user offset."""
    reference = body.BasePathReference
    if reference is None:
        raise ValueError('BasePath attachment reference is missing')
    # Reparenting an existing Body (e.g. Part -> Assembly) must also move its
    # coordinate adapter. It remains a sibling, so no Body dependency is added.
    parent, old_parent = parent_of(body), parent_of(reference)
    if old_parent != parent:
        if old_parent:
            old_parent.removeObject(reference)
        if parent:
            parent.addObject(reference)
    if body.AttachmentSupport[0][0] != reference:
        reference.BasePath = tracked_link(*support_path(body), single=True)
        body.AttachmentSupport = [(reference, ['Edge1'])]
    reference.Proxy.execute(reference)
    if reference.ErrorMsg:
        raise ValueError(reference.ErrorMsg)
    engine = body.Attacher.copy()
    engine.References = [(source, name) for source, names in body.AttachmentSupport
                         for name in (names or [''])]
    engine.Mode = 'NormalToEdge'
    engine.Parameter = 0
    engine.Reverse = True
    engine.AttachmentOffset = App.Placement()
    frame = engine.calculateAttachedPlacement(App.Placement())
    # The native Body executes after its members. Position before generating
    # Init so controllers and cross-Body cuts see the final pose in this pass.
    if body.MapMode != 'Deactivated':
        desired = body.Attacher.calculateAttachedPlacement(body.Placement)
        if placement_key(body.Placement) != placement_key(desired):
            body.Placement = desired
    return frame
