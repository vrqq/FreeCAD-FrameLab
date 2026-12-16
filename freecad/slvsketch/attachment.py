"""Native FreeCAD attachment for a sketch with local solver coordinates."""
import FreeCAD as App

from .i18n import tr


def ensure(obj):
    """Older files have an ordinary Placement. Keep that free pose on restore."""
    if not obj.hasExtension("Part::AttachExtension"):
        obj.addExtension("Part::AttachExtensionPython")


def initialize(obj, container):
    """Insert in the requested frame before linking its local coordinate system."""
    ensure(obj)
    # FreeCAD 26.3 Body::isAllowed excludes Part::FeaturePython. Keep the
    # sketch alongside the Body, whose whole-object frame is its LCS in the
    # parent's coordinates. A direct reference to body.Origin would lose that
    # transform, and inserting a PartDesign feature could change the Body tip.
    body = container is not None and container.isDerivedFrom("PartDesign::Body")
    owner = container.getParentGeoFeatureGroup() if body else container
    if owner is not None:
        owner.addObject(obj)
    # Origin is itself an App::LocalCoordinateSystem. Linking the parent
    # directly would make a cycle and would apply the container pose twice.
    support = container if body else getattr(obj.getParentGeoFeatureGroup(), "Origin", None)
    if support is not None:
        obj.AttachmentSupport = [(support, [""])]
        obj.MapMode = "ObjectXY"


def position(obj):
    """Update before reading external geometry, even when only the support moved."""
    # FeaturePython handles execute() itself, bypassing extensionExecute().
    # The native engine also handles MapReversed, BaseAttachment and offsets.
    if obj.MapMode != "Deactivated" and not obj.positionBySupport():
        raise ValueError(tr("Missing or invalid SlvSketch attachment support"))


def before_change(proxy, obj):
    if not obj.Document.Restoring and not getattr(proxy, "_restoring_support", False):
        proxy._previous_support = obj.AttachmentSupport


def on_change(proxy, obj):
    """Roll back a cyclic native property edit before the document recomputes."""
    if obj.Document.Restoring or getattr(proxy, "_restoring_support", False):
        return
    previous = getattr(proxy, "_previous_support", None)
    proxy._previous_support = None
    if previous is None or obj not in obj.InListRecursive:
        return
    proxy._restoring_support = True
    try:
        obj.AttachmentSupport = previous
        App.Console.PrintWarning(tr("Circular SlvSketch attachment") + "\n")
    finally:
        proxy._restoring_support = False
