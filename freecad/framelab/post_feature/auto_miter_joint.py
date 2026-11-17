"""Multi-member, spatial end joints; all construction is in world millimetres.

Equal uses the angular Voronoi half-spaces (t_i - t_j).(x - J) >= 0.
The directions point INTO the members, irrespective of Start/End orientation.
There is no projection onto an assumed common plane.

Priority is a butt/miter combination. Build a finite assembly envelope from the
zero-clearance Equal cuts of the members' rectangular stock envelopes. Within
that envelope the first tier claims all available stock; members of one tier
miter equally, and later tiers divide the remainder. The tiers are [all],
[first, rest], or [first two, rest]. "First" means Inputs[0] in Python.
Rectangular envelopes deliberately exclude neither bores nor T-slots: mating
members must not grow fingers into another extrusion's internal voids. They
are aligned with the section rotation, not a world-axis bounding box. Actual
output material always comes from the input solid and its extruded end cap.

Clearance moves each shared boundary toward its owner by Clearance/2. Equal
uses exact plane translations. Priority cells use plane offsets of convex pieces
of their neighbours for positive clearance, and grow their own territory for
negative clearance. Exterior assembly boundaries and remote ends stay fixed.
An offset plane outside the available stock does not create material sideways;
stock is extended along its path tangent only, including for negative clearance.
Clearance is a normal seam-plane allowance, not a global closest-distance
constraint between exposed edges of unequal sections.
Decomposing the planar cells avoids the high-valence vertex limitations of
OCCT BRepOffsetAPI_MakeOffsetShape. Keep the unique solid connected to the
original remote end; detached joint offcuts are discarded. Ambiguous remote
end connectivity is an error.

The current FrameLab stock pipeline supports straight BasePaths. Reject other
path types explicitly rather than treating a curved member as a straight prism.
The controller only links predecessor features; it never links output Bodies
or writes another object's Shape. Cached world shapes are regenerated on load.
"""

from dataclasses import dataclass
import json
import math

import FreeCAD as App
import Part

from ..core.feature import PostFeature, UpstreamError, body_of, body_snapshot
from ..core.geometry import TOLERANCE, extend_end, solid, xyz
from ..core.transaction import transaction

MODES = ("Equal", "FirstPriority", "FirstTwoPriority")


@dataclass
class Member:
    feature: object
    body: object
    shape: object
    tangent: object
    side: str
    frame: object
    bounds: object
    cap_bounds: object


def _placed(shape, placement):
    result = shape.copy()
    result.Placement = placement.multiply(result.Placement)
    return result


def _endpoints(feature):
    body = body_of(feature)
    link = body.BasePath
    if not link or link[0] is None:
        raise ValueError(feature.Label + ": BasePath is missing")
    source, names = link
    if len(names) > 1:
        raise ValueError("Select a single BasePath edge")
    shape = source.Shape.getElement(names[0]) if names and names[0] else source.Shape
    if len(shape.Edges) != 1:
        raise ValueError("AutoMiterJoint requires one straight BasePath edge")
    edge = shape.Edges[0]
    if not isinstance(edge.Curve, Part.Line) or edge.Length <= TOLERANCE:
        raise ValueError("AutoMiterJoint currently supports nonzero straight BasePaths")
    if 'BasePathReference' in body.PropertiesList:
        from ..core.attachment import attachment_frame
        # Derive endpoints from the source, not a shortened machining interval.
        frame = attachment_frame(body)
        local = body.BasePathReference.Shape
        transform = body.getGlobalPlacement().multiply(frame.inverse())
        return [transform.multVec(v.Point) for v in (local.Vertexes[0], local.Vertexes[-1])]
    parent = body.getParentGeoFeatureGroup()
    scope = parent.getGlobalPlacement() if parent else App.Placement()
    transform = body.getGlobalPlacement().multiply(scope.inverse()).multiply(
        source.getGlobalPlacement()).multiply(source.Placement.inverse())
    return [transform.multVec(v.Point) for v in (edge.Vertexes[0], edge.Vertexes[-1])]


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
    ends = [_endpoints(f) for f in inputs]
    for candidate in ends[0]:
        if all(sum((p - candidate).Length <= tolerance for p in pair) == 1 for pair in ends):
            candidates.append(candidate)
    if len(candidates) != 1:
        raise ValueError("Specify one unambiguous common BasePath endpoint")
    return candidates[0]


def _member(feature, joint, tolerance):
    if getattr(feature, "ErrorMsg", ""):
        raise UpstreamError(feature.Label + ": " + feature.ErrorMsg)
    body = body_of(feature)
    ends = _endpoints(feature)
    matches = [i for i, p in enumerate(ends) if (p - joint).Length <= tolerance]
    if len(matches) != 1:
        raise ValueError(feature.Label + ": exactly one endpoint must meet JointPoint")
    end = matches[0]
    tangent = ends[1 - end] - ends[end]
    tangent.normalize()
    shape = _placed(solid(feature.Shape), body.getGlobalPlacement())
    data = json.loads(feature.ProcessData)
    rotation = body.getGlobalPlacement().Rotation.multiply(App.Rotation(*data["frame_rotation"]))
    x = rotation.multVec(App.Rotation(App.Vector(0, 0, 1), data.get("angle", 0)).multVec(App.Vector(1, 0, 0)))
    x -= tangent * x.dot(tangent)
    x.normalize()
    frame = App.Placement(joint, App.Rotation(x, tangent.cross(x), tangent, "ZXY"))
    local = _placed(shape, frame.inverse())
    caps = [f for f in local.Faces if isinstance(f.Surface, Part.Plane)
            and f.normalAt(0, 0).z < -TOLERANCE]
    if not caps:
        raise ValueError(feature.Label + ": no planar end cap to extend")
    return Member(feature, body, shape, tangent, "Start" if end == 0 else "End", frame,
                  local.optimalBoundingBox(False), Part.makeCompound(caps).optimalBoundingBox(False))


def _intersection(a, b, tolerance):
    return a.common((b,), tolerance).removeSplitter()


def _union(shapes, tolerance):
    if not shapes:
        return Part.Shape()
    return shapes[0].fuse(tuple(shapes[1:]), tolerance).removeSplitter() if len(shapes) > 1 else shapes[0].copy()


def _cut(shape, tools, tolerance):
    return shape.cut(tuple(tools), tolerance).removeSplitter() if tools else shape.copy()


def _half_space(shape, origin, inward, tolerance):
    radius = (shape.BoundBox.Center - origin).Length + shape.BoundBox.DiagonalLength + 1
    box = Part.makeBox(2 * radius, 2 * radius, 2 * radius, App.Vector(-radius, -radius, 0))
    box.Placement = App.Placement(origin, App.Rotation(App.Vector(0, 0, 1), inward))
    return _intersection(shape, box, tolerance)


def _equal_cell(shape, index, peers, members, joint, clearance, tolerance):
    for other in peers:
        if other != index:
            normal = members[index].tangent - members[other].tangent
            normal.normalize()
            shape = _half_space(shape, joint + normal * (clearance / 2), normal, tolerance)
            if not shape.Solids:
                raise ValueError("The joint consumes an entire member")
    return shape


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
    far_faces = []
    inverse = member.frame.inverse()
    for face in member.shape.Faces:
        if face.normalAt(0, 0).dot(member.tangent) > TOLERANCE:
            local = _placed(face, inverse)
            if abs(local.optimalBoundingBox(False).ZMax - member.bounds.ZMax) <= 10 * tolerance:
                far_faces.append(face)
    if not far_faces:
        raise ValueError("Cannot identify the member's remote end")
    remote = Part.makeCompound(far_faces)
    candidates = []
    for piece in shape.Solids:
        if _intersection(piece, remote, tolerance).Area > tolerance ** 2:
            candidates.append(piece)
    if len(candidates) != 1:
        raise ValueError("The joint must leave one solid connected to the remote end")
    return solid(candidates[0])


def solve_joint(inputs, joint_point, *, joint_mode="Equal", tolerance=1e-6, clearance=0):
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
    members = [_member(f, joint_point, tolerance) for f in inputs]
    angles = [a.tangent.getAngle(b.tangent) for i, a in enumerate(members) for b in members[i + 1:]]
    if any(not 10 + 1e-9 < math.degrees(angle) < 170 - 1e-9 for angle in angles):
        raise ValueError("Every pair of inward tangents must satisfy 10 < angle < 170 degrees")
    radius = max(math.hypot(x, y) for m in members
                 for x in (m.cap_bounds.XMin, m.cap_bounds.XMax)
                 for y in (m.cap_bounds.YMin, m.cap_bounds.YMax))
    reach = (2 * radius + abs(clearance) + 10 * tolerance) / math.sin(min(angles) / 2)
    extended = [extend_end(m.shape, -m.tangent, reach + max(0, m.cap_bounds.ZMax)) for m in members]
    indices = list(range(len(members)))
    if joint_mode == "Equal" or (joint_mode == "FirstTwoPriority" and len(members) == 2):
        results = [_equal_cell(s, i, indices, members, joint_point, clearance, tolerance)
                   for i, s in enumerate(extended)]
    else:
        envelopes = []
        for m in members:
            b = m.bounds
            envelope = Part.makeBox(b.XLength, b.YLength, b.ZMax + reach,
                                    App.Vector(b.XMin, b.YMin, -reach))
            envelopes.append(_placed(envelope, m.frame))
        equal = [_equal_cell(s, i, indices, members, joint_point, 0, tolerance)
                 for i, s in enumerate(envelopes)]
        assembly = _union(equal, tolerance)
        count = 1 if joint_mode == "FirstPriority" else 2
        tiers = (indices[:count], indices[count:])
        cells, occupied = [None] * len(inputs), []
        for tier in tiers:
            remaining = _cut(assembly, occupied, tolerance)
            for i in tier:
                candidate = _intersection(envelopes[i], remaining, tolerance)
                cells[i] = _equal_cell(candidate, i, tier, members, joint_point, 0, tolerance)
                if not cells[i].Solids:
                    raise ValueError("Priority leaves no space for " + inputs[i].Label)
            occupied.extend(cells[i] for i in tier)
        if clearance > 0:
            offsets = [_offset(cell, clearance / 2, tolerance) for cell in cells]
            territories = [_cut(cell, [offsets[j] for j in indices if j != i], tolerance)
                           for i, cell in enumerate(cells)]
        elif clearance < 0:
            territories = [_intersection(_offset(cell, -clearance / 2, tolerance), assembly, tolerance)
                           for cell in cells]
        else:
            territories = cells
        results = [_intersection(s, cell, tolerance) for s, cell in zip(extended, territories)]
    results = [_keep_remote_end(s, m, tolerance) for s, m in zip(results, members)]
    records = [{"type": "AutoMiterJoint", "joint_mode": joint_mode, "side": m.side,
                "joint_point": xyz(joint_point), "inward_tangent": xyz(m.tangent),
                "clearance": clearance, "tolerance": tolerance,
                "inputs": [f.Name for f in inputs]} for m in members]
    return results, records


class AutoMiterJointCtrl:
    def __init__(self, obj):
        self._snapshot, self._results, self._records = None, None, None
        for typ, name in (("LinkListGlobal", "Inputs"), ("Vector", "JointPoint"),
                          ("Float", "Tolerance"), ("Distance", "Clearance"),
                          ("Enumeration", "JointMode"), ("String", "ErrorMsg"),
                          ("Integer", "Generation")):
            obj.addProperty("App::Property" + typ, name, "AutoMiterJoint")
        obj.Tolerance = 1e-6
        obj.JointMode = list(MODES)
        for name in ("ErrorMsg", "Generation"):
            obj.setEditorMode(name, 1)
        obj.Proxy = self

    def snapshot(self, obj):
        return (tuple((f.Name, body_snapshot(f), f.Shape.hashCode(), f.ProcessData,
                       f.ErrorMsg) for f in obj.Inputs), tuple(xyz(obj.JointPoint)),
                obj.Tolerance, obj.Clearance.Value, str(obj.JointMode))

    def mustExecute(self, obj):
        try:
            return self._snapshot != self.snapshot(obj)
        except Exception:
            return True

    def execute(self, obj):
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
            results, records = (solve_joint(obj.Inputs, obj.JointPoint, joint_mode=str(obj.JointMode),
                                            tolerance=obj.Tolerance, clearance=obj.Clearance.Value)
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
        self.loads(None)

    def dumps(self):
        return None

    def loads(self, state):
        self._snapshot, self._results, self._records = None, None, None


class AutoMiterJoint(PostFeature):
    kind = "AutoMiterJoint"
    material_categories = ("*",)

    def __init__(self, obj):
        super().__init__(obj)
        obj.addProperty("App::PropertyLinkGlobal", "Controller", "AutoMiterJoint")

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


def add_auto_miter_joint(inputs, *, joint_point=None, joint_mode="Equal", tolerance=1e-6, clearance=0):
    """Append one joint step per input Body, returning the shared controller.

    Inputs are fixed links to the CURRENT tips, never Bodies. JointPoint is a
    world coordinate; omit it only when exactly one common endpoint exists.
    The complete creation is one undoable transaction. No GUI is required.
    """
    from ..core.api import _check_cycles, _show_tip, _view

    inputs = [item.Tip if getattr(item, "FrameLabBody", False) else item for item in inputs]
    _validate_inputs(inputs)
    if any(body_of(f).Tip != f for f in inputs):
        raise ValueError("New joint inputs must be the current Body tips")
    point = _common_point(inputs, tolerance) if joint_point is None else App.Vector(joint_point)
    doc = inputs[0].Document
    with transaction(doc, "Add AutoMiterJoint"):
        ctrl = doc.addObject("App::FeaturePython", "AutoMiterJointCtrl")
        AutoMiterJointCtrl(ctrl)
        if joint_mode not in MODES:
            raise ValueError("Unknown JointMode: " + str(joint_mode))
        ctrl.Inputs, ctrl.JointPoint = inputs, point
        ctrl.JointMode, ctrl.Tolerance, ctrl.Clearance = joint_mode, tolerance, clearance
        for previous in inputs:
            body = body_of(previous)
            obj = body.newObject("PartDesign::FeaturePython", "AutoMiterJoint")
            AutoMiterJoint(obj)
            obj.BaseFeature, obj.Controller = previous, ctrl
            _view(obj)
            body.Tip = obj
            _check_cycles(body)
            _show_tip(body)
        doc.recompute()
        if ctrl.ErrorMsg:
            raise ValueError(ctrl.ErrorMsg)
    return ctrl
