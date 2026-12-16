"""Coherent spatial miters, machined only in shared extended end stock.

Section-wall projections determine pair planes rather than reference paths.
A shared plane arrangement resolves triple conflicts without holes or overlaps.
Lower priority tiers receive the regularized remainder.
Slots/bores stay in the material, but are closed in the machining envelope.
No input placement changes. Cutting is confined to shared stock; disconnected
offcuts are discarded, retaining exactly one remote-connected solid per member.
See core.miter_partition and dev/spike_miter_partition for derivation/limits.
"""

from dataclasses import dataclass
import json
import math

import FreeCAD as App
import Part

from ..core.feature import PostFeature, UpstreamError, body_of, feature_key
from ..core.geometry import TOLERANCE, extend_end, solid, xyz, placed, plane_tool
from ..core.transaction import transaction
from ..core.context import parent_of, scope_of
from ..core.miter_partition import pair_plane, partition

MODES = ("Equal", "FirstPriority", "FirstTwoPriority")


@dataclass
class Member:
    shape: object
    tangent: object
    side: str
    frame: object
    bounds: object
    cap_bounds: object
    remote: object
    caps: list
    curved: bool


def _validate_inputs(inputs):
    if len(inputs) < 2:
        raise ValueError("AutoMiterJoint needs at least two inputs")
    if any(not isinstance(getattr(f, "Proxy", None), PostFeature) for f in inputs):
        raise ValueError("Inputs must be preceding PostFeatures")
    if len({f.Document.Name for f in inputs}) != 1:
        raise ValueError("Joint inputs must belong to the same document")
    if len({body_of(f).Name for f in inputs}) != len(inputs):
        raise ValueError("Choose exactly one input from each Body")


def _common_point(inputs, tolerance):
    candidates = []
    ends = [f.Proxy.path_endpoints(f) for f in inputs]
    for candidate in ends[0]:
        if all(sum((p - candidate).Length <= tolerance for p in pair) == 1 for pair in ends):
            candidates.append(candidate)
    if len(candidates) > 1:
        raise ValueError("Specify one unambiguous common BasePath endpoint")
    if candidates:
        return candidates[0]
    # Offset reference lines need not coincide. Choose the local endpoint
    # cluster; the stock-overlap solve below decides whether a joint exists.
    return min(ends[0], key=lambda p: sum(min((q-p).Length**2 for q in pair) for pair in ends[1:]))


def _member(feature, joint, tolerance, auto_ends=False):
    if getattr(feature, "ErrorMsg", ""):
        raise UpstreamError(feature.Label + ": " + feature.ErrorMsg)
    body = body_of(feature)
    frames = feature.Proxy.path_frames(feature)
    ends = [frame.Base for frame in frames]
    matches = ([min(range(2), key=lambda i: (ends[i]-joint).Length)] if auto_ends else
               [i for i, p in enumerate(ends) if (p - joint).Length <= tolerance])
    if len(matches) != 1:
        raise ValueError(feature.Label + ": exactly one endpoint must meet JointPoint")
    end = matches[0]
    data = json.loads(feature.ProcessData)
    curved = data['path_type'] != 'Line'
    tangent = (frames[end].Rotation.multVec(App.Vector(0, 0, 1)) * (1 if end == 0 else -1)
               if curved else (ends[1-end]-ends[end]).normalize())
    shape = placed(solid(feature.Shape), body.getGlobalPlacement())
    # Stock bounds and pair planes must follow the actual profile axes. Using
    # only the path frame encloses a rotated section in a larger, false box,
    # allowing a priority member to grow beyond the other members' outer walls.
    rotation = frames[end].Rotation.multiply(App.Rotation(App.Vector(0, 0, 1), data['angle']))
    x = rotation.multVec(App.Vector(1, 0, 0))
    frame = App.Placement(ends[end], App.Rotation(x, tangent.cross(x), tangent, "ZXY"))
    local = placed(shape, frame.inverse())
    caps = [f for f in local.Faces if isinstance(f.Surface, Part.Plane)
            and f.normalAt(0, 0).z < -TOLERANCE
            and (frame.multVec(f.CenterOfMass) - ends[end]).Length
                < (frame.multVec(f.CenterOfMass) - ends[1 - end]).Length]
    if not caps:
        raise ValueError(feature.Label + ": no planar end cap to extend")
    remote = [f for f in shape.Faces if isinstance(f.Surface, Part.Plane)
              and f.normalAt(0, 0).dot(frames[1 - end].Rotation.multVec(App.Vector(0, 0, 1)))
                  * (1 if end == 0 else -1) > TOLERANCE
              and (f.CenterOfMass - ends[1 - end]).Length < (f.CenterOfMass - ends[end]).Length]
    if not remote:
        raise ValueError(feature.Label + ': cannot identify the remote end')
    return Member(shape, tangent, "Start" if end == 0 else "End", frame,
                  local.optimalBoundingBox(False), Part.makeCompound(caps).optimalBoundingBox(False),
                  Part.makeCompound(remote),
                  [placed(f, frame) for f in caps],
                  curved)


def _intersection(a, b, tolerance):
    return a.common((b,), tolerance).removeSplitter()


def _union(shapes, tolerance):
    shapes = [s for s in shapes if not s.isNull() and s.Solids]
    if not shapes:
        return Part.Shape()
    return shapes[0].fuse(tuple(shapes[1:]), tolerance).removeSplitter() if len(shapes) > 1 else shapes[0].copy()


def _cut(shape, tools, tolerance):
    return shape.cut(tuple(tools), tolerance).removeSplitter() if tools else shape.copy()


def _half_space(shape, origin, inward, tolerance):
    return _intersection(shape, plane_tool(shape, origin, inward), tolerance)


def _convex_parts(shape, tolerance, depth=0):
    """Split a planar solid at re-entrant face planes, without tessellation."""
    if depth > 32:
        raise ValueError("Joint cell is too complex to offset reliably")
    result = []
    for piece in shape.Solids:
        for face in piece.Faces:
            if not isinstance(face.Surface, Part.Plane):
                raise ValueError("Joint territories must have planar boundaries")
            outward, point = face.normalAt(0, 0), face.CenterOfMass
            if any((v.Point - point).dot(outward) > 10 * tolerance for v in piece.Vertexes):
                front = _half_space(piece, point, outward, tolerance)
                back = _half_space(piece, point, -outward, tolerance)
                if min(front.Volume, back.Volume) <= tolerance ** 3:
                    raise ValueError("Cannot split a re-entrant joint cell")
                result.extend(_convex_parts(front, tolerance, depth + 1))
                result.extend(_convex_parts(back, tolerance, depth + 1))
                break
        else:
            result.append(piece)
    return result


def _offset(shape, distance, tolerance):
    """Outward polyhedral offset with intersecting (sharp) plane joins.

    Convex-piece union also handles re-entrant cells. The broad bounding box is
    only a half-space construction tool; the caller restricts the result to the
    original assembly envelope and the member's actual stock afterward.
    """
    pieces = []
    for piece in _convex_parts(shape, tolerance):
        box = piece.BoundBox
        margin = box.DiagonalLength + 1000 * distance + 1
        expanded = Part.makeBox(box.XLength + 2 * margin, box.YLength + 2 * margin,
                                box.ZLength + 2 * margin,
                                App.Vector(box.XMin - margin, box.YMin - margin, box.ZMin - margin))
        for face in piece.Faces:
            outward = face.normalAt(0, 0)
            expanded = _half_space(expanded, face.CenterOfMass + outward * distance,
                                   -outward, tolerance)
        pieces.append(expanded)
    result = _union(pieces, tolerance)
    if result.isNull() or not result.isValid() or not result.Solids:
        raise ValueError("Clearance cannot be offset reliably for this joint")
    return result


def _keep_remote_end(shape, member, tolerance):
    """Discard joint offcuts, retaining exactly one remote-end-connected solid."""
    remote = member.remote
    candidates = []
    for piece in shape.Solids:
        if _intersection(piece, remote, tolerance).Area > tolerance ** 2:
            candidates.append(piece)
    if len(candidates) != 1:
        raise ValueError("The joint must leave one solid connected to the remote end")
    return solid(candidates[0])


def _prepare_joint(inputs, joint_point, tolerance, clearance, auto_ends, cache):
    key = (inputs[0].Document.Name, tuple(feature_key(f) for f in inputs),
           tuple(xyz(joint_point)), tolerance, abs(clearance), auto_ends)
    if cache is not None and cache.get('key') == key:
        return cache['stock']
    members = [_member(f, joint_point, tolerance, auto_ends) for f in inputs]
    angles = [a.tangent.getAngle(b.tangent) for i, a in enumerate(members) for b in members[i + 1:]]
    if any(angle <= math.radians(1) for angle in angles):
        raise ValueError("Inward tangents must differ by more than 1 degree")
    seam_point = sum((m.frame.Base for m in members), App.Vector())/len(members)
    radius = max(math.hypot(x, y) for m in members
                 for x in (m.cap_bounds.XMin, m.cap_bounds.XMax)
                 for y in (m.cap_bounds.YMin, m.cap_bounds.YMax))
    reach = ((2 * radius + abs(clearance) + 10 * tolerance) / math.sin(min(angles) / 2)
             + (seam_point-joint_point).Length)
    extended = [extend_end(m.shape, -m.tangent, reach + max(0, m.cap_bounds.ZMax), m.caps) for m in members]
    # Curves can leave a tangent's bisector territory farther down the path.
    # Machine only the bounded joint region and preserve all remote stock.
    zone = None
    if any(m.curved for m in members):
        zone = Part.makeBox(2*reach, 2*reach, 2*reach, joint_point-App.Vector(reach, reach, reach))
        extended = [_intersection(s, zone, tolerance) for s in extended]
    envelopes = []
    for m in members:
        b = m.cap_bounds
        envelope = placed(Part.makeBox(b.XLength, b.YLength, m.bounds.ZMax+reach,
            App.Vector(b.XMin, b.YMin, -reach)), m.frame)
        envelopes.append(_intersection(envelope, zone, tolerance) if zone is not None else envelope)
    stock = members, seam_point, extended, envelopes
    if cache is not None:
        cache.clear()
        cache.update(key=key, stock=stock)
    return stock


def solve_joint(inputs, joint_point, *, joint_mode="Equal", tolerance=1e-6, clearance=0, auto_ends=False, _cache=None):
    """Return (world solids, operation records), without modifying a document.

    joint_point is explicitly in world coordinates. Tolerance is also supplied
    to OCCT's fuzzy Booleans. Results remain in the same order as inputs.
    """
    inputs = list(inputs)
    joint_point = App.Vector(joint_point)
    _validate_inputs(inputs)
    if joint_mode not in MODES:
        raise ValueError("Unknown JointMode: " + str(joint_mode))
    if not math.isfinite(tolerance) or tolerance < TOLERANCE:
        raise ValueError("Tolerance must be finite and at least 1e-7 mm")
    if not math.isfinite(clearance) or not all(math.isfinite(v) for v in xyz(joint_point)):
        raise ValueError("JointPoint and Clearance must be finite")
    if 0 < abs(clearance) <= 2 * tolerance:
        raise ValueError("Nonzero Clearance must exceed twice Tolerance")
    members, seam_point, extended, envelopes = _prepare_joint(
        inputs, joint_point, tolerance, clearance, auto_ends, _cache)
    indices = list(range(len(members)))
    count = 1 if joint_mode == "FirstPriority" else 2
    tiers = [indices] if joint_mode == "Equal" else [indices[:count], indices[count:]]
    tiers = [tier for tier in tiers if tier]
    planes, seams = {}, [[] for _ in members]
    for tier in tiers:
        for offset, i in enumerate(tier):
            for j in tier[offset+1:]:
                point, normal = pair_plane(members[i], members[j])
                planes[i, j], planes[j, i] = (point, normal), (point, -normal)
                for a, b in ((i, j), (j, i)):
                    seams[a].append(dict(peer=inputs[b].Name, point=xyz(point), inward=xyz(planes[a, b][1])))
    shared, allocated, conflicts, repairs, discarded = partition(envelopes, planes, tiers, tolerance,
                                                     [f.Name for f in inputs], members)
    shared = _union(shared, tolerance)
    cells = [_union(pieces, tolerance) for pieces in allocated]
    if any(cell.isNull() for cell in cells):
        raise ValueError('The joint leaves no shared stock for one of its members')
    if clearance > 0:
        offsets = [_offset(cell, clearance/2, tolerance) for cell in cells]
        territories = [_cut(cell, [offsets[j] for j in indices if j != i], tolerance) for i, cell in enumerate(cells)]
    elif clearance < 0:
        territories = [_intersection(_offset(cell, -clearance/2, tolerance), envelopes[i], tolerance)
                       for i, cell in enumerate(cells)]
    else:
        territories = cells
    outside = _cache.get('outside') if _cache is not None else None
    if outside is None:
        outside = [_cut(m.shape, [shared], tolerance) for m in members]
        if _cache is not None:
            _cache['outside'] = outside
    results = [_union([original,
                       _intersection(s, _intersection(cell, shared, tolerance), tolerance)], tolerance)
               for s, cell, original in zip(extended, territories, outside)]
    kept = [_keep_remote_end(s, m, tolerance) for s, m in zip(results, members)]
    records = [{"type": "AutoMiterJoint", "joint_mode": joint_mode, "side": m.side,
                "method": "plane_arrangement", "joint_point": xyz(joint_point), "inward_tangent": xyz(m.tangent),
                "clearance": clearance, "tolerance": tolerance,
                "seams": seams[i], "cyclic_cells": conflicts, "connectivity_repairs": repairs,
                "discarded_extension_volume": discarded,
                "offcut_volume": max(0., results[i].Volume-kept[i].Volume),
                "inputs": [f.Name for f in inputs]} for i, m in enumerate(members)]
    return kept, records


class AutoMiterJointCtrl:
    def __init__(self, obj):
        self._snapshot, self._results, self._records = None, None, None
        self._stock_cache = {}
        for typ, name in (("LinkListGlobal", "Inputs"), ("Vector", "JointPoint"),
                          ("Float", "Tolerance"), ("Distance", "Clearance"),
                          ("Enumeration", "JointMode"), ("String", "ErrorMsg"),
                          ("Integer", "Generation")):
            obj.addProperty("App::Property" + typ, name, "AutoMiterJoint", "",
                            11 if name == "Inputs" else 0)
        obj.Tolerance = 1e-6
        obj.JointMode = list(MODES)
        for name in ("ErrorMsg", "Generation"):
            obj.setEditorMode(name, 1)
        obj.addProperty('App::PropertyLinkListHidden', 'DeleteListner', 'AutoMiterJoint', '', 11)
        obj.addProperty('App::PropertyBool', 'AutoJointPoint', 'AutoMiterJoint')
        obj.addProperty('App::PropertyStringList', 'MemberOrder', 'AutoMiterJoint')
        obj.setEditorMode('MemberOrder', 2)
        obj.AutoJointPoint = True
        self._point_mode(obj)
        obj.Proxy = self
        if App.GuiUp:
            from ..gui.view_provider import ControllerViewProvider
            ControllerViewProvider(obj.ViewObject)

    def _point_mode(self, obj):
        obj.setPropertyStatus('JointPoint', ['ReadOnly', 'Transient', 'Output'] if obj.AutoJointPoint
                              else ['-ReadOnly', '-Transient', '-Output'])

    def onChanged(self, obj, prop):
        if prop == 'AutoJointPoint':
            self._point_mode(obj)
        if App.GuiUp and (prop in ('AutoJointPoint', 'MemberOrder', 'Tolerance', 'Clearance', 'JointMode')
                          or (prop == 'JointPoint' and not obj.AutoJointPoint)):
            # The native property editor dirties dependencies after this
            # callback. Recompute once on the next GUI event, after that work,
            # and ignore controller outputs written during execute().
            from ..gui.recompute import schedule_recompute
            schedule_recompute(obj.Document)

    def snapshot(self, obj):
        return (tuple(feature_key(f) for f in obj.Inputs), tuple(xyz(obj.JointPoint)),
                obj.Tolerance, obj.Clearance.Value, str(obj.JointMode),
                obj.AutoJointPoint, tuple(f.Name for f in obj.DeleteListner),
                tuple(scope_of(obj).toMatrix().A), tuple(obj.MemberOrder))

    def mustExecute(self, obj):
        try:
            return self._snapshot != self.snapshot(obj)
        except Exception:
            return True

    def execute(self, obj):
        sync_inputs(obj)
        # Native dependency touching can call execute even when mustExecute is
        # false (e.g. another edge was drawn in a shared Sketch).
        try:
            if (self._snapshot == self.snapshot(obj)
                    and (self._results is not None or obj.ErrorMsg)):
                return
        except Exception:
            pass
        self._results, self._records = None, None
        try:
            if obj.Inputs and obj.AutoJointPoint:
                _validate_inputs(obj.Inputs)
                point = _common_point(obj.Inputs, obj.Tolerance)
                point = scope_of(obj).inverse().multVec(point)
                if obj.JointPoint != point:
                    obj.JointPoint = point
            results, records = (solve_joint(obj.Inputs, scope_of(obj).multVec(obj.JointPoint), joint_mode=str(obj.JointMode),
                                            tolerance=obj.Tolerance, clearance=obj.Clearance.Value, auto_ends=obj.AutoJointPoint, _cache=self._stock_cache)
                                if obj.Inputs else ([], []))
            self._results = {f.Name: shape for f, shape in zip(obj.Inputs, results)}
            self._records = {f.Name: data for f, data in zip(obj.Inputs, records)}
            obj.ErrorMsg = ""
        except Exception as error:
            message = str(error) or type(error).__name__
            if obj.ErrorMsg != message and not isinstance(error, UpstreamError):
                App.Console.PrintWarning("FrameLab AutoMiterJoint: " + message + "\n")
            obj.ErrorMsg = message
        try:
            self._snapshot = self.snapshot(obj)
        except Exception:
            self._snapshot = None
        obj.Generation += 1  # Publish failures as well as geometry changes downstream.

    def onDocumentRestored(self, obj):
        self._point_mode(obj)
        self.loads(None)

    def dumps(self):
        return None

    def loads(self, state):
        self._snapshot, self._results, self._records = None, None, None
        self._stock_cache = {}


def sync_inputs(ctrl):
    members = [f for f in ctrl.DeleteListner if f.Controller == ctrl]
    order = ctrl.MemberOrder
    members.sort(key=lambda f: order.index(f.Name) if f.Name in order else len(order))
    inputs = [f.BaseFeature for f in members if f.BaseFeature is not None]
    if ctrl.Inputs != inputs:
        ctrl.Inputs = inputs


class AutoMiterJoint(PostFeature):
    kind = "AutoMiterJoint"
    material_categories = ("*",)

    def __init__(self, obj):
        super().__init__(obj)
        obj.addProperty("App::PropertyLinkGlobal", "Controller", "AutoMiterJoint")

    def onChanged(self, obj, prop):
        if prop not in ('BaseFeature', 'Controller'):
            return
        ctrl = getattr(obj, 'Controller', None)
        old = getattr(self, '_controller', None)
        self._controller = ctrl
        if old is not None and old != ctrl and old.Document:
            old.DeleteListner = [f for f in old.DeleteListner if f != obj]
            sync_inputs(old)
        if ctrl is not None and isinstance(ctrl.Proxy, AutoMiterJointCtrl):
            if obj.Name not in ctrl.MemberOrder:
                ctrl.MemberOrder = ctrl.MemberOrder + [obj.Name]
            if obj not in ctrl.DeleteListner:
                ctrl.DeleteListner = ctrl.DeleteListner + [obj]
            sync_inputs(ctrl)

    def onDocumentRestored(self, obj):
        super().onDocumentRestored(obj)
        self._controller = obj.Controller
        self.onChanged(obj, 'Controller')

    def compute(self, obj, previous):
        ctrl = obj.Controller
        if ctrl is None or not isinstance(ctrl.Proxy, AutoMiterJointCtrl):
            raise ValueError("AutoMiterJoint Controller is missing or incompatible")
        if ctrl.ErrorMsg:
            raise UpstreamError(ctrl.Label + ": " + ctrl.ErrorMsg)
        if previous not in ctrl.Inputs:
            raise ValueError("Controller.Inputs must contain this step's BaseFeature")
        if ctrl.Proxy._results is None:
            raise ValueError("AutoMiterJoint controller needs recomputing")
        # PartDesign overwrites the assigned Shape.Placement. Bake the inverse
        # Body pose into geometry, rather than losing it during assignment.
        # A rigid copy preserves planes/cylinders needed by subsequent joints;
        # transformGeometry converts these surfaces to splines.
        shape = ctrl.Proxy._results[previous.Name].transformed(
            body_of(obj).getGlobalPlacement().inverse().toMatrix(), True)
        data = json.loads(previous.ProcessData)
        operation = dict(ctrl.Proxy._records[previous.Name], controller=ctrl.Name)
        data.setdefault("operations", []).append(operation)
        return shape, data

    def parameters(self, obj):
        ctrl = obj.Controller
        if ctrl is None:
            return None, "missing controller"
        return (ctrl.Name, ctrl.Generation, ctrl.ErrorMsg, tuple(f.Name for f in ctrl.Inputs),
                getattr(ctrl.Proxy, "_results", None) is None)


def create_auto_miter_joint_controller(doc):
    """Create an empty, editable controller without any Body outputs."""
    with transaction(doc, "Create AutoMiterJoint controller"):
        ctrl = doc.addObject("App::FeaturePython", "AutoMiterJointCtrl")
        AutoMiterJointCtrl(ctrl)
        doc.recompute()
    return ctrl


def append_members(ctrl, inputs):
    """Append native members; the caller owns transaction and recompute."""
    from ..core.api import _check_cycles, _show_tip, _view
    _validate_inputs(inputs)
    if ctrl.DeleteListner:
        raise ValueError('This controller already has members')
    if any(f.Document != ctrl.Document or body_of(f).Tip != f for f in inputs):
        raise ValueError('Choose current Body tips in the controller document')
    if any(ctrl in f.OutListRecursive for f in inputs):
        raise ValueError('A joint input cannot depend on its controller')
    for previous in inputs:
        body = body_of(previous)
        obj = body.newObject("PartDesign::FeaturePython", "AutoMiterJoint")
        AutoMiterJoint(obj)
        obj.BaseFeature, obj.Controller = previous, ctrl
        _view(obj)
        body.Tip = obj
        _check_cycles(body)
        _show_tip(body)


def add_auto_miter_joint(inputs, *, joint_point=None, joint_mode="Equal", tolerance=1e-6, clearance=0):
    """Append one joint step per input Body, returning the shared controller.

    Inputs are fixed links to the CURRENT tips, never Bodies. An omitted
    joint_point tracks the local end cluster and validates intersecting end
    stock. An explicit world coordinate requires matching endpoints, disables
    AutoJointPoint and remains fixed.
    The complete creation is one undoable transaction. No GUI is required.
    """
    inputs = [item.Tip if getattr(item, "FrameLabBody", False) else item for item in inputs]
    _validate_inputs(inputs)
    if any(body_of(f).Tip != f for f in inputs):
        raise ValueError("New joint inputs must be the current Body tips")
    point = _common_point(inputs, tolerance) if joint_point is None else App.Vector(joint_point)
    doc = inputs[0].Document
    with transaction(doc, "Add AutoMiterJoint"):
        ctrl = doc.addObject("App::FeaturePython", "AutoMiterJointCtrl")
        AutoMiterJointCtrl(ctrl)
        ctrl.AutoJointPoint = joint_point is None
        if joint_mode not in MODES:
            raise ValueError("Unknown JointMode: " + str(joint_mode))
        parents = {parent_of(body_of(f)) for f in inputs}
        if len(parents) == 1 and next(iter(parents)) is not None:
            next(iter(parents)).addObject(ctrl)
        ctrl.JointPoint = scope_of(ctrl).inverse().multVec(point)
        ctrl.JointMode, ctrl.Tolerance, ctrl.Clearance = joint_mode, tolerance, clearance
        append_members(ctrl, inputs)
        doc.recompute()
        if ctrl.ErrorMsg:
            raise ValueError(ctrl.ErrorMsg)
    return ctrl
