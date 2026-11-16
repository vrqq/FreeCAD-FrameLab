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
"""

import json
import math

import FreeCAD as App
import Part

from ..core.feature import PostFeature, UpstreamError, body_of, body_snapshot
from ..core.geometry import TOLERANCE, solids, vector, xyz


def placed(shape, placement):
    result = shape.copy()
    result.Placement = placement.multiply(result.Placement)
    return result


def _planar_trim(stock, target, start, end, clearance, keep_end):
    origin, far = (start, end) if keep_end == "Start" else (end, start)
    direction = far - origin
    if direction.Length <= TOLERANCE:
        raise ValueError("AutoTrim requires a nonzero straight path interval")
    direction.normalize()
    frame = App.Placement(origin, App.Rotation(App.Vector(0, 0, 1), direction))
    local_stock = placed(stock, frame.inverse())
    local_target = placed(target, frame.inverse())
    overlap = local_stock.common(local_target)
    has_overlap = bool(overlap.Solids) and overlap.Volume > TOLERANCE
    if clearance == 0 and not has_overlap:
        return stock.copy(), None
    if clearance > 0 and not has_overlap and local_stock.distToShape(local_target)[0] >= clearance:
        return stock.copy(), None
    bounds = local_stock.optimalBoundingBox(False)

    def prefix(z):
        box = Part.makeBox(bounds.XLength + 2, bounds.YLength + 2,
                           z - bounds.ZMin + 1,
                           App.Vector(bounds.XMin - 1, bounds.YMin - 1, bounds.ZMin - 1))
        return local_stock.common(box)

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
                safe = not retained.Solids or retained.distToShape(local_target)[0] >= clearance
                if safe:
                    low = max(low, candidate)
                else:
                    high = min(high, candidate)
        # Keep the safe (lower) bound, so rounding cannot reduce the gap.
        while high - low > TOLERANCE:
            middle = (low + high) / 2
            retained = prefix(middle)
            if not retained.Solids or retained.distToShape(local_target)[0] >= clearance:
                low = middle
            else:
                high = middle
        high = low
    if high <= bounds.ZMin + TOLERANCE:
        raise ValueError("Target covers the KeepEnd side; no solid material can be retained")
    result = solids(prefix(high).removeSplitter())
    # PartDesign FeaturePython preserves its own Placement on Shape assignment.
    # Bake the path-frame transform into geometry rather than returning it as
    # Shape.Placement, which the native feature would silently replace.
    result = result.transformGeometry(frame.toMatrix())
    return result, origin + direction * high


def trim_shape(stock, target, start, end, *, clearance=0, planar_cut=True, keep_end="Start"):
    """Return (solid/compound, cut point or None), without document mutations."""
    stock, target = solids(stock), solids(target)
    if not math.isfinite(clearance):
        raise ValueError("Clearance must be finite")
    if keep_end not in ("Start", "End"):
        raise ValueError("KeepEnd must be Start or End")
    if planar_cut and clearance >= 0:
        return _planar_trim(stock, target, start, end, clearance, keep_end)
    if abs(clearance) > TOLERANCE:
        try:
            target = solids(target.makeOffsetShape(clearance, TOLERANCE, join=0))
        except Exception as error:
            raise ValueError("Cannot offset Target for this Clearance: " + str(error)) from error
    overlap = stock.common(target)
    if not overlap.Solids or overlap.Volume <= TOLERANCE:
        return stock.copy(), None
    if not planar_cut:
        return solids(stock.cut(target).removeSplitter()), None
    return _planar_trim(stock, target, start, end, 0, keep_end)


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
        return (target.Name, body_snapshot(target), target.Shape.hashCode(), target.ErrorMsg)

    def mustExecute(self, obj):
        try:
            return super().mustExecute(obj) or self._target_snapshot != self.target_snapshot(obj)
        except Exception:
            return True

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
        tool = placed(target.Shape, transform)
        data = json.loads(previous.ProcessData)
        tangent = App.Rotation(*data["frame_rotation"]).multVec(App.Vector(0, 0, 1))
        origin = vector(data["frame_origin"])
        result, point = trim_shape(previous.Shape, tool,
                                   origin + tangent * data["start"], origin + tangent * data["end"],
                                   clearance=obj.Clearance.Value, planar_cut=obj.PlanarCut,
                                   keep_end=str(obj.KeepEnd))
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

    def onDocumentRestored(self, obj):
        self.loads(None)
