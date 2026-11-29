"""Endpoint-only trimming with exact planar clearance and convex-hull tools.

Feature inputs must meet at a BasePath endpoint. Planar mode searches the first
contact of the complete section; Boolean mode uses an exact convex envelope
and retains only the solid connected to the remote end. Ambiguity is an error.
PreparedTrim also exposes document-independent BRep cutting/clearance helpers.
Its transient caches reuse frames and prismatic offsets across parameter edits.
"""

import json
import math

import FreeCAD as App
import Part

from ..core.feature import PostFeature, UpstreamError, body_of, feature_key
from ..core.geometry import TOLERANCE, solid, solids, vector, xyz, placed, plane_tool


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


def _curve_trim(stock, target, path, cut_end, clearance):
    """Search the first contact of the retained stock with tangent cut planes."""
    if not math.isfinite(clearance):
        raise ValueError('Clearance must be finite')
    if clearance < 0:
        target = solids(target.makeOffsetShape(clearance, TOLERANCE, join=0))
        clearance = 0
    overlap = stock.common(target)
    if not overlap.Solids and (clearance == 0 or stock.distToShape(target)[0] >= clearance):
        return stock.copy(), None
    first, last = path.FirstParameter, path.LastParameter
    if cut_end == 0:
        first, last = last, first
    def prefix(fraction):
        u = first + (last-first)*fraction
        origin, tangent = path.valueAt(u), path.tangentAt(u)
        inward = tangent * (1 if cut_end == 0 else -1)
        retained = stock.common(plane_tool(stock, origin, inward)).removeSplitter()
        if not retained.Solids:
            return None, True, origin
        retained = solid(retained)
        common = retained.common(target)
        safe = not common.Solids or common.Volume <= TOLERANCE**3
        if safe and clearance > 0:
            safe = retained.distToShape(target)[0] >= clearance
        return retained, safe, origin
    samples = [prefix(i/16) for i in range(17)]
    safe = [item[1] for item in samples]
    transitions = [i for i in range(16) if safe[i] and not safe[i+1]]
    if len(transitions) != 1 or any(not safe[i] and safe[i+1] for i in range(16)):
        raise ValueError('Curved AutoTrim has ambiguous end contact')
    low, high = transitions[0]/16, (transitions[0]+1)/16
    while (high-low)*path.Length > TOLERANCE:
        middle = (low+high)/2
        if prefix(middle)[1]:
            low = middle
        else:
            high = middle
    retained, _, point = prefix(low)
    if retained is None:
        raise ValueError('Target consumes the retained endpoint')
    return retained, point


class AutoTrim(PostFeature):
    kind = "AutoTrim"
    material_categories = ("*",)

    def __init__(self, obj):
        super().__init__(obj)
        for typ, name in (("LinkGlobal", "Target"), ("Distance", "Clearance"),
                          ("Bool", "PlanarCut"), ("Enumeration", "KeepEnd")):
            obj.addProperty("App::Property" + typ, name, "AutoTrim")
        obj.PlanarCut = True
        obj.KeepEnd = ["None", "Start", "End"]

    def parameters(self, obj):
        return (feature_key(obj.Target), obj.Clearance.Value, obj.PlanarCut, str(obj.KeepEnd))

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
        geometry_key = (feature_key(previous), feature_key(target), tuple(transform.toMatrix().A))
        if geometry_key != getattr(self, "_geometry_key", None):
            path = previous.Path
            target_path = placed(target.Path, transform)
            ends = [path.valueAt(p) for p in (path.FirstParameter, path.LastParameter)]
            matches = [i for i, p in enumerate(ends)
                       if Part.Vertex(p).distToShape(target_path)[0] <= TOLERANCE]
            if not matches:
                raise ValueError('A BasePath endpoint must lie on the target BasePath; internal cuts are forbidden')
            self._matches, self._ends = matches, ends
            self._tool, self._prism = placed(target.Shape, transform), _init_prism(target, transform)
            self._whole_tool = self._tool
            self._prepared = PreparedTrim(previous.Shape, self._tool, *ends, self._prism)
            self._hull = None
            self._end_key = None
            self._geometry_key = geometry_key
        if len(self._matches) == 1:
            cut_end = self._matches[0]
        elif obj.KeepEnd == 'None':
            raise ValueError('Both endpoints meet the target path; choose Start or End')
        else:
            cut_end = int(obj.KeepEnd == 'End')
        if len(self._matches) == 2 and self._end_key != cut_end:
            # Both ends can meet a curved target. Isolate the selected contact
            # so trimming it cannot machine the opposite end as a side effect.
            midpoint = (self._ends[0]+self._ends[1])/2
            toward_cut = self._ends[cut_end]-self._ends[1-cut_end]
            self._half_tool = plane_tool(self._whole_tool, midpoint, toward_cut)
            middle_face = min(self._half_tool.Faces, key=lambda f: (f.CenterOfMass-midpoint).Length)
            if previous.Shape.common(self._whole_tool).common(middle_face).Area > TOLERANCE**2:
                raise ValueError('End contacts meet through interior material; trimming is ambiguous')
            self._tool = self._whole_tool.common(self._half_tool)
            self._prepared = PreparedTrim(previous.Shape, self._tool, *self._ends)
            self._hull = None
            self._end_key = cut_end
        if obj.PlanarCut:
            if data['path_type'] == 'Line':
                shape, point = self._prepared.trim(obj.Clearance.Value, True,
                                                   'End' if cut_end == 0 else 'Start')
            else:
                shape, point = _curve_trim(previous.Shape, self._tool, previous.Path,
                                           cut_end, obj.Clearance.Value)
        else:
            if self._hull is None:
                from ..core.hull import convex_hull
                tool, prism = convex_hull(self._whole_tool, self._prism)
                if len(self._matches) == 2:
                    tool, prism = tool.common(self._half_tool), None
                self._hull = PreparedTrim(previous.Shape, tool, *self._ends, prism)
            shape, point = self._hull.trim(obj.Clearance.Value, False)
            # A hull may split the stock only at its selected endpoint. Keep
            # exactly one solid connected to the other original endpoint.
            from ..core.geometry import end_caps
            remote_index = 1-cut_end
            direction = App.Rotation(*data['path_rotations'][remote_index]).multVec(
                App.Vector(0, 0, 1)) * (1 if remote_index else -1)
            caps = end_caps(previous.Shape, direction, self._ends[remote_index], self._ends[cut_end])
            remote = Part.makeCompound(caps)
            candidates = [s for s in shape.Solids if s.common(remote).Area > TOLERANCE**2]
            if len(candidates) != 1:
                raise ValueError('AutoTrim must leave one unambiguous endpoint-connected solid')
            shape = candidates[0]
        if point is not None and data['path_type'] == 'Line':
            tangent = App.Rotation(*data['frame_rotation']).multVec(App.Vector(0, 0, 1))
            data['start' if cut_end == 0 else 'end'] = (point-vector(data['frame_origin'])).dot(tangent)
        data['operations'].append({'type': self.kind, 'target': target.Name,
            'clearance': obj.Clearance.Value, 'planar_cut': obj.PlanarCut,
            'cut_end': 'End' if cut_end else 'Start', 'plane_origin': xyz(point) if point else None})
        return shape, data

    def loads(self, state):
        super().loads(state)
        self._geometry_key = self._prepared = self._hull = self._end_key = None
