"""Trim against a fixed predecessor in another Body, in the subject's coordinates.

Clearance is a true normal offset of the target's boundary: positive expands
the cutting tool (round joins), negative contracts it. Never substitute a box
when OCCT cannot offset a target. Test solid overlap after offsetting, so mere
tangency is a no-op. Boolean mode retains every disconnected solid remnant.

Planar mode stops at the first contact of the ENTIRE stock with the target,
travelling from KeepEnd along the straight path. A centreline-only intersection
can leave section edges penetrating an oblique target or miss a hollow target.
At zero clearance the cut is at the leading extremum of the actual overlap.
For positive clearance, retained half-spaces are nested: their distance to the
target decreases monotonically. Bisection finds the last safe plane using exact
BRep distances, without constructing an often self-intersecting global offset
of a thin, slotted extrusion. This is equivalent to avoiding the target's round
outward offset, including when slots close at the requested clearance.
Negative clearance uses the contracted target. Stock is never extended, and
complete removal reports an error. Every disconnected retained solid is kept.

An Init target is an exact prism. Away from its end caps, offsetting its planar
section and extruding gives the same round clearance as a 3D offset, including
slot/hole closure, without the latter's self-intersecting corner surfaces.
This shortcut is deliberately inapplicable beyond the caps: a positive offset
there has spherical/toric transitions, not an extended straight extrusion.
"""

import json
import math

import FreeCAD as App
import Part

from ..core.feature import PostFeature, UpstreamError, body_of, body_snapshot, feature_key
from ..core.geometry import TOLERANCE, solids, vector, xyz


def placed(shape, placement):
    result = shape.copy()
    result.Placement = placement.multiply(result.Placement)
    return result


def _planar_frame(stock, target, start, end, keep_end):
    origin, far = (start, end) if keep_end == "Start" else (end, start)
    direction = far - origin
    if direction.Length <= TOLERANCE:
        raise ValueError("AutoTrim requires a nonzero straight path interval")
    direction.normalize()
    frame = App.Placement(origin, App.Rotation(App.Vector(0, 0, 1), direction))
    local_stock = placed(stock, frame.inverse())
    local_target = placed(target, frame.inverse())
    bounds = local_stock.optimalBoundingBox(False)
    target_bounds = local_target.optimalBoundingBox(False)
    return origin, direction, frame, local_stock, local_target, bounds, target_bounds


def _level_faces(shape, z):
    # Only exact planar faces qualify for the support-plane certificate.
    return [face for face in shape.Faces if isinstance(face.Surface, Part.Plane)
            and abs(face.BoundBox.ZMin - z) <= TOLERANCE
            and face.BoundBox.ZLength <= TOLERANCE]


def _planar_trim(stock, target, start, end, clearance, keep_end, prepared=None,
                 prism_offset=None):
    origin, direction, frame, local_stock, local_target, bounds, target_bounds = (
        prepared or _planar_frame(stock, target, start, end, keep_end))
    separation = math.sqrt(sum(max(getattr(bounds, axis + 'Min') - getattr(target_bounds, axis + 'Max'),
                                   getattr(target_bounds, axis + 'Min') - getattr(bounds, axis + 'Max'), 0) ** 2
                               for axis in 'XYZ'))
    if separation > TOLERANCE and separation >= clearance:
        return stock.copy(), None

    def prefix(z):
        box = Part.makeBox(bounds.XLength + 2, bounds.YLength + 2,
                           z - bounds.ZMin + 1,
                           App.Vector(bounds.XMin - 1, bounds.YMin - 1, bounds.ZMin - 1))
        # Cut in the original coordinates. Native PartDesign discards a
        # result's Shape.Placement; cutting locally and transforming afterward
        # would require an expensive geometry bake (and new surface topology).
        return stock.common(placed(box, frame))

    def finished(retained, z):
        result = solids(retained.removeSplitter())
        return result, origin + direction * z

    # A plane before the nearest target extent is provably collision-free.
    # For face-to-face contacts, a single exact distance check establishes the
    # requested gap; avoid a full stock/tool Boolean and repeated trial cuts.
    candidate = target_bounds.ZMin - clearance
    if clearance > 0 and bounds.ZMin + TOLERANCE < candidate < bounds.ZMax:
        retained = prefix(candidate)
        if retained.Solids:
            # Bounding extents prove distance >= clearance. A witness on the
            # two support faces proves equality, without all face pairs of
            # two complicated solids entering BRepExtrema's distance search.
            caps = _level_faces(placed(retained, frame.inverse()), candidate)
            supports = _level_faces(local_target, target_bounds.ZMin)
            distance = (Part.makeCompound(caps).distToShape(Part.makeCompound(supports))[0]
                        if caps and supports else math.inf)
            if abs(distance - clearance) <= TOLERANCE:
                return finished(retained, candidate)

    if clearance > 0 and prism_offset is not None:
        offset_target = prism_offset(clearance)
        if offset_target is not None:
            return _planar_trim(stock, offset_target, start, end, 0, keep_end)

    overlap = local_stock.common(local_target)
    has_overlap = bool(overlap.Solids) and overlap.Volume > TOLERANCE
    if clearance == 0 and not has_overlap:
        return stock.copy(), None
    if clearance > 0 and not has_overlap and local_stock.distToShape(local_target)[0] >= clearance:
        return stock.copy(), None

    high = overlap.optimalBoundingBox(False).ZMin if has_overlap else bounds.ZMax
    if clearance > 0:
        low = bounds.ZMin
        # The common perpendicular-face case has its solution one clearance
        # before first contact. Verify both sides of that guess before falling
        # back to full bisection for oblique/curved mating surfaces.
        guess = high - clearance
        if low < guess < high:
            for candidate in (guess, min(high, guess + 1e-6)):
                retained = prefix(candidate)
                safe = not retained.Solids or retained.distToShape(target)[0] >= clearance
                if safe:
                    low = max(low, candidate)
                else:
                    high = min(high, candidate)
        # Keep the safe (lower) bound, so rounding cannot reduce the gap.
        while high - low > TOLERANCE:
            middle = (low + high) / 2
            retained = prefix(middle)
            if not retained.Solids or retained.distToShape(target)[0] >= clearance:
                low = middle
            else:
                high = middle
        high = low
    if high <= bounds.ZMin + TOLERANCE:
        raise ValueError("Target covers the KeepEnd side; no solid material can be retained")
    return finished(prefix(high), high)


def _init_prism(target, transform):
    """Extract the actual Init end face, including alignment, rotation and holes."""
    if getattr(target.Proxy, "kind", None) != "Init":
        return None
    data = json.loads(target.ProcessData)
    if data.get("operations") or data.get('path_type', 'Line') != 'Line':
        return None
    axis = App.Rotation(*data["frame_rotation"]).multVec(App.Vector(0, 0, 1))
    base = vector(data["frame_origin"]) + axis * data["start"]
    caps = [face for face in target.Shape.Faces if isinstance(face.Surface, Part.Plane)
            and abs(abs(face.normalAt(0, 0).dot(axis)) - 1) <= TOLERANCE
            and abs((face.CenterOfMass - base).dot(axis)) <= TOLERANCE]
    if len(caps) != 1:
        return None
    return (placed(caps[0], transform), transform.Rotation.multVec(axis),
            data["end"] - data["start"])


def _offset_section(cap, clearance):
    # FreeCAD's makeOffset2D on a multi-wire face offsets the inner wires in
    # the same direction as the outer wire. Treat holes as complementary
    # material instead: dilation shrinks holes, erosion expands them.
    outer = cap.OuterWire
    section = Part.Face(outer).makeOffset2D(clearance, join=0)
    for wire in cap.Wires:
        if wire.isSame(outer):
            continue
        hole = Part.Face(wire)
        if clearance > 0:
            frame = App.Placement(hole.CenterOfMass,
                                  App.Rotation(App.Vector(0, 0, 1), hole.normalAt(0, 0)))
            bounds = placed(hole, frame.inverse()).optimalBoundingBox(False)
            # A disk wider than the hole's bounding strip cannot fit inside
            # it: the eroded hole is empty. Do not confuse an arbitrary OCCT
            # failure with this proven topology change.
            if min(bounds.XLength, bounds.YLength) <= 2 * clearance:
                continue
        section = section.cut(hole.makeOffset2D(-clearance, join=0))
    return section


class PreparedTrim:
    """Bounded, transient geometry cache; clearance edits reuse validation/frames.

    A prism is supplied only for a known, unmachined Init. General targets and
    stock crossing end caps use the native 3D offset. No bounding-box cutter or
    filled-in profile is substituted if an exact offset cannot be constructed.
    """

    def __init__(self, stock, target, start, end, prism=None):
        self.stock, self.target = solids(stock), solids(target)
        self.start, self.end, self.prism = start, end, prism
        self.frames = {}
        self.offset_cache = None
        self.prism_interval = None
        if prism is not None:
            cap, axis, length = prism
            frame = App.Placement(cap.CenterOfMass, App.Rotation(App.Vector(0, 0, 1), axis))
            bounds = placed(self.stock, frame.inverse()).optimalBoundingBox(False)
            self.prism_interval = bounds.ZMin, bounds.ZMax

    def prism_offset(self, clearance):
        if self.prism is None:
            return None
        cap, axis, length = self.prism
        low, high = self.prism_interval
        if clearance > 0 and (low < TOLERANCE or high > length - TOLERANCE):
            return None
        if length + 2 * min(clearance, 0) <= TOLERANCE:
            raise ValueError("Clearance removes the entire Target")
        if self.offset_cache is not None and self.offset_cache[0] == clearance:
            return self.offset_cache[1]
        try:
            section = _offset_section(cap, clearance)
            if clearance < 0:
                section.translate(axis * -clearance)
            tool = solids(section.extrude(axis * (length + 2 * min(clearance, 0))))
        except Exception:
            # A failed 2D operation must not break the robust planar distance
            # search; Boolean mode can still try the general native offset.
            return None
        self.offset_cache = clearance, tool
        return tool

    def trim(self, clearance=0, planar_cut=True, keep_end="Start"):
        if not math.isfinite(clearance):
            raise ValueError("Clearance must be finite")
        if keep_end not in ("Start", "End"):
            raise ValueError("KeepEnd must be Start or End")
        stock, target = self.stock, self.target
        if planar_cut and clearance >= 0:
            if keep_end not in self.frames:
                self.frames[keep_end] = _planar_frame(stock, target, self.start, self.end, keep_end)
            return _planar_trim(stock, target, self.start, self.end, clearance, keep_end,
                                self.frames[keep_end], self.prism_offset)
        if abs(clearance) > TOLERANCE:
            try:
                offset = self.prism_offset(clearance)
                target = offset if offset is not None else solids(
                    target.makeOffsetShape(clearance, TOLERANCE, join=0))
            except Exception as error:
                raise ValueError("Cannot offset Target for this Clearance: " + str(error)) from error
        if not planar_cut:
            # cut already handles disjoint/tangent tools. Computing common
            # first repeats the same expensive intersection for no benefit.
            return solids(stock.cut(target).removeSplitter()), None
        return _planar_trim(stock, target, self.start, self.end, 0, keep_end)


def trim_shape(stock, target, start, end, *, clearance=0, planar_cut=True, keep_end="Start"):
    """Return (solid/compound, cut point or None), without document mutations."""
    return PreparedTrim(stock, target, start, end).trim(clearance, planar_cut, keep_end)


class AutoTrim(PostFeature):
    kind = "AutoTrim"
    material_categories = ("*",)
    allow_multiple_solids = True

    def __init__(self, obj):
        super().__init__(obj)
        obj.addProperty("App::PropertyLinkGlobal", "Target", "AutoTrim")
        obj.addProperty("App::PropertyDistance", "Clearance", "AutoTrim")
        obj.addProperty("App::PropertyBool", "PlanarCut", "AutoTrim")
        obj.PlanarCut = True
        obj.addProperty("App::PropertyEnumeration", "KeepEnd", "AutoTrim")
        obj.KeepEnd = ["Start", "End"]
        self._target_snapshot = None

    def target_snapshot(self, obj):
        target = obj.Target
        if target is None:
            return None
        return (target.Name, body_snapshot(target), target.Shape.hashCode(), target.ErrorMsg)

    def parameters(self, obj):
        return (self.target_snapshot(obj), obj.Clearance.Value, obj.PlanarCut, str(obj.KeepEnd))

    def mustExecute(self, obj):
        return super().mustExecute(obj)

    def compute(self, obj, previous):
        target = obj.Target
        if not isinstance(getattr(target, "Proxy", None), PostFeature):
            raise ValueError("AutoTrim Target must be a PostFeature")
        body, target_body = body_of(obj), body_of(target)
        if target.Document != obj.Document or target_body == body:
            raise ValueError("Target must belong to another Body in the same document")
        if target.ErrorMsg:
            raise UpstreamError(target.Label + ": " + target.ErrorMsg)
        transform = body.getGlobalPlacement().inverse().multiply(target_body.getGlobalPlacement())
        data = json.loads(previous.ProcessData)
        if obj.PlanarCut and data.get('path_type', 'Line') != 'Line':
            raise ValueError('Planar AutoTrim currently requires a straight BasePath; use Boolean mode')
        tangent = App.Rotation(*data["frame_rotation"]).multVec(App.Vector(0, 0, 1))
        origin = vector(data["frame_origin"])
        geometry_key = (feature_key(previous), feature_key(target), tuple(transform.toMatrix().A))
        if geometry_key != getattr(self, "_geometry_key", None):
            self._prepared = PreparedTrim(previous.Shape, placed(target.Shape, transform),
                                          origin + tangent * data["start"],
                                          origin + tangent * data["end"],
                                          _init_prism(target, transform))
            self._geometry_key = geometry_key
        result, point = self._prepared.trim(obj.Clearance.Value, obj.PlanarCut, str(obj.KeepEnd))
        if point is not None:
            data["end" if obj.KeepEnd == "Start" else "start"] = (point - origin).dot(tangent)
        data.setdefault("operations", []).append({"type": self.kind, "target": target.Name,
            "clearance": obj.Clearance.Value, "planar_cut": obj.PlanarCut,
            "keep_end": str(obj.KeepEnd), "plane_origin": xyz(point) if point is not None else None})
        self._target_snapshot = self.target_snapshot(obj)
        return result, data

    def loads(self, state):
        super().loads(state)
        self._target_snapshot = None
        self._geometry_key = self._prepared = None

    def onDocumentRestored(self, obj):
        self.loads(None)
