"""Transactions and ordered native PartDesign histories shared by GUI/scripts."""

import FreeCAD as App

from .feature import PostFeature, body_of
from .context import is_part, parent_of
from .transaction import transaction


def steps(body):
    history = [obj for obj in body.Group
               if isinstance(getattr(obj, "Proxy", None), PostFeature)]
    initial = [obj for obj in history if getattr(obj, "FeatureType", "") == "Init"]
    return initial + [obj for obj in history if obj not in initial]


def _normalize_body_group(body, order=None):
    """Keep the attachment reference first and Init first in the history."""
    history = steps(body) if order is None else list(order)
    initial = [obj for obj in history if getattr(obj, "FeatureType", "") == "Init"]
    history = initial + [obj for obj in history if obj not in initial]
    feature_set = {obj for obj in body.Group
                   if isinstance(getattr(obj, "Proxy", None), PostFeature)}
    history += [obj for obj in body.Group if obj in feature_set and obj not in history]
    reference = getattr(body, "BasePathReference", None)
    other = [obj for obj in body.Group if obj not in feature_set and obj != reference]
    members = ([reference] if reference in body.Group else []) + history + other
    if list(body.Group) != members:
        body.Group = members
    return history


def _view(obj):
    if App.GuiUp:
        from ..gui.view_provider import FeatureViewProvider
        FeatureViewProvider(obj.ViewObject)


def _check_cycles(body):
    # Native traversal raises IndexError on a cycle, including expressions and
    # controller links. Do not rely on recompute(), which logs and continues.
    # Check from every feature: a Body's traversal can hide a cycle among its
    # already visited Group members (notably expression references).
    for obj in [body] + steps(body):
        obj.OutListRecursive


def _show_tip(body):
    if App.GuiUp:
        if body.ViewObject.DisplayModeBody != "Through":
            body.ViewObject.DisplayModeBody = "Through"
        for step in steps(body):
            visible = step == body.Tip
            if step.Visibility != visible:
                step.Visibility = visible


def _creation_parent(parent, *inputs):
    """Avoid containing a Body in a Part that one of its inputs depends on.

    An external Sketch attached to the active Part is a common example:
    Part -> new Body -> Sketch -> Part would otherwise form a cycle.
    Unsupported or unsafe containers fall back directly to the document root.
    """
    if not (is_part(parent) or (parent is not None and parent.isDerivedFrom('App::DocumentObjectGroup'))):
        return None
    dependencies = set(inputs)
    for obj in inputs:
        dependencies.update(obj.OutListRecursive)
    return None if parent in dependencies else parent


def _initial_body_label(profil):
    material = str(getattr(profil, "MaterialCategory", "")).strip()
    if material.casefold() in ("aluminum", "aluminium", "alu"):
        return "ALU"
    return material or "ProfileBody"


def _rewire(body, order):
    order = _normalize_body_group(body, order)
    body.Tip = None
    for obj in steps(body):
        obj.BaseFeature = None
    for index, obj in enumerate(order):
        obj.BaseFeature = order[index - 1] if index else None
        obj.touch()
    body.Tip = order[-1]
    _check_cycles(body)
    _show_tip(body)


def create_body(base_path, profil, *, parent=None, name="ProfileBody",
                alignment_id=None, offset=None, angle=0, reference_direction=None,
                recompute=True):
    """Create Body + Init from an object or (object, ['EdgeN']) LinkSub.

    The Body is natively attached to BasePath; Placement shows the path pose
    and AttachmentOffset provides manual adjustments.
    By default, place the Body beside the source in its actual tree container.
    An explicit parent overrides that choice. Unsupported/unsafe containers or
    failed insertion fall back directly to the document root. The initial Label
    comes from the material; subsequent material changes leave it untouched.
    Batch callers can defer recompute; create_bodies handles this automatically.
    """
    from ..post_feature.init import Init
    link = base_path if isinstance(base_path, tuple) else (base_path, [""])
    source = link[0]
    doc = source.Document
    if parent is None:
        parent = parent_of(source)
    if profil.Document != doc or (parent and parent.Document != doc):
        raise ValueError("Path, Profil and parent must belong to the same document")
    parent = _creation_parent(parent, source, profil)
    with transaction(doc, "Create profile Body"):
        body = doc.addObject("PartDesign::Body", name)
        body.Label = _initial_body_label(profil)
        if App.GuiUp:
            from ..gui.rendering import configure
            configure(body.ViewObject)
            body.ViewObject.SelectionStyle = "BoundBox"
        body.addProperty("App::PropertyBool", "FrameLabBody", "FrameLab")
        body.FrameLabBody = True
        body.setEditorMode("FrameLabBody", 2)
        body.addProperty("App::PropertyLinkGlobal", "BasePath", "FrameLab",
                         "Source object derived from AttachmentSupport", 11)
        if parent:
            try:
                parent.addObject(body)
            except (RuntimeError, ValueError, TypeError):
                # Some container extensions can reject insertion even after
                # the dependency check. Remove any partial membership first.
                if body in parent.Group:
                    parent.removeObject(body)
        init = body.newObject("PartDesign::FeaturePython", "Init")
        Init(init)
        init.Profil = profil
        if alignment_id is not None:
            init.AlignID = alignment_id
        init.XYOffset = offset or App.Vector()
        init.Angle = angle
        from .attachment import attach_body
        attach_body(body, link)
        _normalize_body_group(body, [init])
        init.ReferenceDirection = default_reference_direction(body) if reference_direction is None else reference_direction
        _view(init)
        body.Tip = init
        _check_cycles(body)
        if recompute:
            doc.recompute()
        _show_tip(body)
    return body


def validate_base_paths(base_paths):
    """Normalize and deduplicate explicit open edges in one document."""
    from .geometry import base_path_edge
    paths, seen = [], set()
    for path in base_paths:
        source, names = path if isinstance(path, tuple) else (path, [""])
        names = list(names) or [""]
        if paths and source.Document != paths[0][0].Document:
            raise ValueError("BasePaths must belong to the same document")
        if len(names) != 1:
            raise ValueError("Select individual Line, Arc or BSpline edges")
        try:
            base_path_edge(source, names)
        except ValueError as error:
            raise ValueError(source.Label + ": " + str(error)) from error
        key = (source.Name, names[0] or "Edge1")
        if key not in seen:
            paths.append((source, names))
            seen.add(key)
    if not paths:
        raise ValueError("Select one or more open BasePath edges")
    return paths


def default_reference_direction(body):
    """Use the same initial reference for individual and batch creation."""
    from .geometry import path_frame
    reference = App.Vector(1, 0, 0)
    try:
        path_frame(body, reference)
    except ValueError:
        reference = App.Vector(0, 1, 0)
    return reference


def path_reference(path, *, parent=None):
    """Initial task-panel display for one path; creation resolves each Body."""
    from .geometry import TOLERANCE, base_path_edge
    source, names = path
    edge = base_path_edge(source, names)
    scope = _creation_parent(parent or parent_of(source), source)
    if scope is not None and not is_part(scope):
        scope = scope.getParentGeoFeatureGroup()
    transform = (scope.getGlobalPlacement().inverse() if scope else App.Placement()).multiply(
        source.getGlobalPlacement()).multiply(source.Placement.inverse())
    tangent = transform.Rotation.multVec(edge.tangentAt(edge.FirstParameter)).normalize()
    return App.Vector(0, 1, 0) if tangent.cross(App.Vector(1, 0, 0)).Length <= TOLERANCE else App.Vector(1, 0, 0)


def create_bodies(base_paths, profil, **parameters):
    """Atomic batch, individual default references and one recompute."""
    paths = validate_base_paths(base_paths)
    doc = paths[0][0].Document
    with transaction(doc, "Create profile Bodies"):
        bodies = [create_body(path, profil, recompute=False, **parameters) for path in paths]
        doc.recompute()
        for body in bodies:
            if body.Tip.ErrorMsg:
                raise ValueError(body.Label + ": " + body.Tip.ErrorMsg)
    return bodies


def add_post_feature(body, proxy_class, *, name=None, **properties):
    if not getattr(body, "FrameLabBody", False) or not steps(body):
        raise ValueError("Select a FrameLab Body")
    if not issubclass(proxy_class, PostFeature) or proxy_class.kind == "Init":
        raise ValueError("Expected a PostFeature subclass other than Init")
    with transaction(body.Document, "Add " + proxy_class.kind):
        previous = steps(body)[-1]
        obj = body.newObject("PartDesign::FeaturePython", name or proxy_class.kind)
        if App.GuiUp:
            obj.ViewObject.SelectionStyle = "Shape"
        proxy_class(obj)
        obj.BaseFeature = previous
        for prop, value in properties.items():
            setattr(obj, prop, value)
        _view(obj)
        body.Tip = obj
        _check_cycles(body)
        body.Document.recompute()
        _show_tip(body)
    return obj


def add_miter(body, *, side="End", extension=0, plane_normal=None):
    from ..post_feature.miter import Miter
    if side not in ("Start", "End"):
        raise ValueError("Side must be Start or End")
    return add_post_feature(body, Miter, Side=side, Extension=extension,
                            PlaneNormal=App.Vector(0, 0, 1) if plane_normal is None else plane_normal)


def add_auto_miter_joint(inputs, **parameters):
    from ..post_feature.auto_miter_joint import add_auto_miter_joint as create_joint
    return create_joint(inputs, **parameters)


def add_auto_trim(body, target, *, clearance=0, planar_cut=True, keep_end="None"):
    from ..post_feature.auto_trim import AutoTrim
    if getattr(target, "FrameLabBody", False):
        target = target.Tip
    if not isinstance(getattr(target, "Proxy", None), PostFeature):
        raise ValueError("Target must be a PostFeature or FrameLab Body")
    if target.Document != body.Document or body_of(target) == body:
        raise ValueError("Target must belong to another Body in the same document")
    if keep_end not in ("None", "Start", "End"):
        raise ValueError("KeepEnd must be None, Start or End")
    return add_post_feature(body, AutoTrim, Target=target, Clearance=clearance,
                            PlanarCut=planar_cut, KeepEnd=keep_end)


def update_feature(obj, *, recompute=True, **properties):
    if getattr(obj, 'FeatureType', '') == 'ALUAutoMount':
        raise ValueError('Use update_alu_auto_mount to edit mounting parameters')
    with transaction(obj.Document, "Edit " + obj.Label):
        for prop, value in properties.items():
            setattr(obj, prop, value)
        _check_cycles(body_of(obj))
        if recompute:
            obj.Document.recompute()
    return obj


def add_alu_auto_mount(inputs, connector=None, **parameters):
    from ..post_feature.alu_auto_mount import add_alu_auto_mount as create_mount
    return create_mount(inputs, connector, **parameters)


def update_alu_auto_mount(ctrl, **parameters):
    from ..post_feature.alu_auto_mount import update_alu_auto_mount as edit_mount
    return edit_mount(ctrl, **parameters)


def move_feature(obj, index):
    """Move to a zero-based processing index; Init is pinned at index zero."""
    body = body_of(obj)
    order = steps(body)
    if obj.FeatureType == "Init" or not 1 <= index < len(order):
        raise ValueError("Init is fixed; destination must be after Init in the same Body")
    if order.index(obj) == index:
        return False
    order.remove(obj)
    order.insert(index, obj)
    with transaction(obj.Document, "Move PostFeature"):
        _rewire(body, order)
        obj.Document.recompute()
    return True


def remove_feature(obj):
    """Delete a step; native Link clearing intentionally leaves dependants in error."""
    body = body_of(obj)
    if obj.FeatureType == "Init":
        raise ValueError("Init cannot be deleted independently of its Body")
    with transaction(obj.Document, "Delete PostFeature"):
        remaining = [step for step in steps(body) if step != obj]
        obj.Document.removeObject(obj.Name)
        body.Tip = remaining[-1]
        obj_doc = body.Document
        obj_doc.recompute()
        _show_tip(body)
