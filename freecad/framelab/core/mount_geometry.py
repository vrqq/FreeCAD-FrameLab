"""Pure mounting plans in world coordinates; no document mutations or booleans."""
import json
import math

import FreeCAD as App
import Part

from .feature import PostFeature, body_of, UpstreamError
from .geometry import xyz

TOL = 1e-5
NORMALS = {"+X": (1, 0, 0), "-X": (-1, 0, 0), "+Y": (0, 1, 0), "-Y": (0, -1, 0)}


def pose_data(p):
    return [xyz(p.Base), list(p.Rotation.Q)]


def pose(data):
    return App.Placement(App.Vector(*data[0]), App.Rotation(*data[1]))


def frame(origin, x, z):
    return App.Placement(origin, App.Rotation(x, z.cross(x), z, "ZXY"))


def mount_data(obj):
    if obj is None:
        return {}
    if obj.isDerivedFrom("PartDesign::Body"):
        from .api import steps
        history = steps(obj)
        if not history:
            return {}
        obj = history[0]
    asset = getattr(obj, "Asset", obj)
    return json.loads(getattr(asset, "MountData", "{}"))


def inputs(items):
    result = [o.Tip if o.isDerivedFrom("PartDesign::Body") else o for o in items]
    if len(result) != 2 or len({body_of(o) for o in result}) != 2:
        raise ValueError("Choose two different profile Bodies: profile 1, profile 2")
    if result[0].Document != result[1].Document:
        raise ValueError("Profiles must be in the same document")
    for obj in result:
        if not isinstance(getattr(obj, "Proxy", None), PostFeature):
            raise ValueError("Select FrameLab profile features")
        if obj.ErrorMsg:
            raise UpstreamError(obj.Label + ": " + obj.ErrorMsg)
        data = json.loads(obj.ProcessData)
        if data.get("material_category", "").lower() not in ("aluminum", "aluminium", "alu"):
            raise ValueError("ALUAutoMount requires aluminium profiles")
        if data.get("path_type") != "Line":
            raise ValueError("ALUAutoMount currently requires straight profile paths")
    return result


def _section(obj):
    from .api import steps
    init = steps(body_of(obj))[0]
    data = json.loads(init.ProcessData)
    placement = body_of(obj).getGlobalPlacement().multiply(App.Placement(
        App.Vector(*data["frame_origin"]), App.Rotation(*data["frame_rotation"])))
    placement = placement.multiply(App.Placement(App.Vector(), App.Rotation(App.Vector(0, 0, 1), data["angle"])))
    alignment = App.Vector(*json.loads(init.Profil.AlignmentPoints)[init.AlignID])
    placement = placement.multiply(App.Placement(App.Vector(*data["offset"])-alignment, App.Rotation()))
    return init, placement


def _slots(obj):
    init, transform = _section(obj)
    ends = obj.Proxy.path_endpoints(obj)
    direction = (ends[1]-ends[0]).normalize()
    result = []
    for slot in json.loads(init.Profil.Slots).get("items", []):
        p = transform.multVec(App.Vector(*slot["mouth_centre_mm"], 0))
        n = transform.Rotation.multVec(App.Vector(*NORMALS[slot["face"]]))
        result.append((p, n, direction, (ends[1]-ends[0]).Length, slot))
    return result


def _t_frame(items):
    crossbar, stem = inputs(items)
    a, b = crossbar.Proxy.path_endpoints(crossbar)
    c, d = stem.Proxy.path_endpoints(stem)
    h, s = (b-a).normalize(), (d-c).normalize()
    if abs(h.dot(s)) > TOL:
        raise ValueError("The profile paths must be perpendicular for this connector")
    ends = [(end, inward) for end, inward in ((c, s), (d, -s))]
    end, inward = min(ends, key=lambda e: ((e[0]-a)-h*(e[0]-a).dot(h)).Length)
    center = a+h*(end-a).dot(h)
    if not -TOL <= (center-a).dot(h) <= (b-a).Length+TOL:
        raise ValueError("Profile 2 must meet the span of profile 1")
    if (end-center).cross(inward).Length > TOL:
        raise ValueError("Profile 2's path must meet profile 1's path")
    init, transform = _section(crossbar)
    distances = [(transform.multVec(v.Point)-center).dot(inward) for v in init.Profil.Shape.Vertexes]
    near, far = min(distances), max(distances)
    if abs((end-center).dot(inward)-far) > TOL:
        raise ValueError("Profile 2's end must contact profile 1's exterior")
    return crossbar, stem, center, end, h, inward, near, far


def _on_slot(point, normal, candidates):
    matches = []
    for obj, slots in candidates:
        for origin, n, axis, length, spec in slots:
            along = (point-origin).dot(axis)
            if (n-normal).Length < TOL and TOL < along < length-TOL:
                if (point-origin-axis*along).Length < TOL:
                    matches.append((obj, spec, axis, along, length))
    if len(matches) != 1:
        raise ValueError("Each connector hole must match exactly one profile slot")
    return matches[0]


def mounting_plans(items, connector=None, *, clearance=6.6, tap_diameter=5., tap_depth=25., thread="M6"):
    """Return compatible positions and their slots; expensive Shape cuts happen later.

    Profile 1 then profile 2. A connector uses explicit MountData.holes in its XY
    bearing plane. None selects end tapping. Machining sizes are API inputs,
    never guessed from unspecified vendor machining limits.
    """
    metadata = mount_data(connector)
    if metadata.get("mode") == "bracket_ports":
        return _port_plans(inputs(items), connector, metadata)
    crossbar, stem, center, end, h, inward, near, far = _t_frame(items)
    if not all(math.isfinite(v) and v > 0 for v in (clearance, tap_diameter, tap_depth)):
        raise ValueError("Machining dimensions must be finite and positive")
    plans = {}
    if connector is None:
        init, transform = _section(stem)
        points = json.loads(getattr(init.Profil, "TappingPoints", "[]"))
        for point in points:
            if thread not in point["supported_threads"]:
                continue
            # Move the section's original bore axis to the selected end.
            bore = transform.multVec(App.Vector(*point["position_mm"], 0))
            bore += inward*(end-bore).dot(inward)
            top = bore+inward*(near-far)
            length = (stem.Proxy.path_endpoints(stem)[1]-stem.Proxy.path_endpoints(stem)[0]).Length
            if tap_depth >= length or tap_diameter >= clearance:
                raise ValueError("Tap depth must fit the stem; tap drill must be smaller than clearance")
            plans["End:"+point["id"]] = dict(mode="end_tap", slots=[dict(
                id="BoltX", target=crossbar.Name, tap_target=stem.Name,
                point=xyz(top), tap_point=xyz(bore), axis=xyz(inward), x=xyz(h),
                depth=far-near, tap_depth=tap_depth, diameter=clearance,
                tap_diameter=tap_diameter, thread=thread, pitch=1. if thread == "M6" else None)])
        if not plans:
            raise ValueError("No drawing-supported tapping point for " + thread)
        return plans
    if metadata.get("mode") == "inner_gusset_r":
        return _inner_plans(crossbar, stem, end, h, inward, connector, metadata)
    if metadata.get("mode") == "quick_connector":
        return _quick_plans(crossbar, stem, end, h, inward, metadata)
    if metadata.get("mode") == "bracket":
        return _bracket_plans(crossbar, stem, end, h, inward, connector, metadata)
    if metadata.get("mode") != "side_plate":
        raise ValueError(metadata.get("unavailable_reason", "Connector needs measured side-plate or bracket interfaces"))
    if metadata["thickness"] <= 0 or metadata["diameter"] <= 0 or not metadata["holes"]:
        raise ValueError("Invalid connector dimensions")
    candidates = [(o, _slots(o)) for o in (crossbar, stem)]
    normal = h.cross(-inward).normalize()
    for sign, key in ((1, "Side+"), (-1, "Side-")):
        n, x = normal*sign, h*sign
        offsets = {round((p-center).dot(n), 6) for p, sn, *_ in candidates[0][1] if (sn-n).Length < TOL}
        for offset, turn in ((o, t) for o in sorted(offsets) for t in metadata.get("turns", [0])):
            placement = frame(center+n*offset, x, n).multiply(
                App.Placement(App.Vector(), App.Rotation(App.Vector(0, 0, 1), turn)))
            slots = []
            try:
                for index, (u, v) in enumerate(metadata["holes"], 1):
                    point = placement.multVec(App.Vector(u, v, 0))
                    target, spec, axis, along, length = _on_slot(point, n, candidates)
                    slots.append(dict(id="Slot"+str(index), target=target.Name, point=xyz(point),
                                      axis=xyz(n), x=xyz(axis), slot=spec, along=along,
                                      available_length=length, thickness=metadata["thickness"],
                                      diameter=metadata["diameter"]))
                if {s["target"] for s in slots} != {crossbar.Name, stem.Name}:
                    raise ValueError("Connector must fasten both profiles")
            except ValueError:
                continue
            name = key if len(offsets) == 1 else key+":"+str(offset)
            if turn:
                name += ":"+str(turn)
            plans[name] = dict(mode="side_plate", connector_pose=pose_data(placement), slots=slots)
    if not plans:
        raise ValueError("No connector position matches the slots of both profiles")
    return plans


def _port_plans(items, connector, metadata):
    """Rigidly fit two measured bearing ports to finite slot centre lines.

    Normals fix rotation; the two line parameters fix translation. No angular
    sampling, world-axis assumptions or guessed offsets are needed.
    """
    ports = metadata["ports"]
    if len(ports) != 2:
        raise ValueError("Exactly two bearing ports are required")
    local = [App.Vector(*p["origin_mm"]) for p in ports]
    normals = [-App.Vector(*p["z_axis"]).normalize() for p in ports]
    cosine = normals[0].dot(normals[1])
    if abs(cosine) > 1-TOL:
        raise ValueError("Bracket bearing planes must be nonparallel")
    basis = App.Rotation(normals[0], normals[1], normals[0].cross(normals[1]), "ZXY")
    candidates = [(obj, _slots(obj)) for obj in items]
    stocks = [obj.Shape.Solids[0].transformed(body_of(obj).getGlobalPlacement().toMatrix(), True) for obj in items]
    shape = getattr(connector, "Asset", connector).Shape
    plans = {}
    for reverse in (False, True):
        first, second = candidates[::-1] if reverse else candidates
        for p, n, a, length, spec in first[1]:
            for q, m, b, other_length, other in second[1]:
                if abs(n.dot(m)-cosine) > TOL:
                    continue
                rotation = App.Rotation(n, m, n.cross(m), "ZXY").multiply(basis.inverted())
                delta = q-p-rotation.multVec(local[1]-local[0])
                c = a.dot(b)
                if abs(c) > 1-TOL:
                    continue
                along = (delta.dot(a)-c*delta.dot(b))/(1-c*c)
                placement = App.Placement(p+a*along-rotation.multVec(local[0]), rotation)
                slots = []
                try:
                    for port, obj in zip(ports, (first[0], second[0])):
                        point = placement.multVec(App.Vector(*port["origin_mm"]))
                        normal = -rotation.multVec(App.Vector(*port["z_axis"]))
                        target, found, tangent, distance, size = _on_slot(point, normal, candidates)
                        if target != obj or abs(found["mouth_width_mm"]-port["slot_size_mm"]) > .3:
                            raise ValueError("Incompatible bracket port")
                        x = tangent.cross(normal).normalize()
                        slot = dict(id=port["id"], target=obj.Name, point=xyz(point), axis=xyz(normal), x=xyz(x),
                            slot=found, along=distance, available_length=size, thickness=port["thickness"],
                            diameter=port["diameter"], fastening="slot_nut",
                            bolt_frame=pose_data(frame(point+normal*port["thickness"], x, -normal)),
                            nut_frame=pose_data(frame(point, x, normal)))
                        slots.append(slot)
                except ValueError:
                    continue
                placed = shape.transformed(placement.toMatrix(), True)
                if any(placed.common(stock).Volume > 1e-6 for stock in stocks):
                    continue
                key = f"Slots:{spec['id']}:{other['id']}:{int(reverse)}"
                plans[key] = dict(mode="bracket", connector_pose=pose_data(placement), slots=slots)
    if not plans:
        raise ValueError("No collision-free bracket position fits the profiles' angle and finite slots")
    return plans


def _integral_slot(obj, point, normal, candidates, slot_id):
    target, spec, tangent, along, length = _on_slot(point, normal, candidates)
    if target != obj:
        raise ValueError("Integral connector does not match the required profile slot")
    return dict(id=slot_id, target=obj.Name, point=xyz(point), axis=xyz(normal), slot=spec,
                fastening="integral", joint_frame=pose_data(frame(point, tangent, normal)))


def _inner_plans(crossbar, stem, end, h, inward, connector, metadata):
    candidates = [(obj, _slots(obj)) for obj in (crossbar, stem)]
    asset = getattr(connector, "Asset", connector)
    shape = asset.Shape
    stocks = [obj.Shape.Solids[0].transformed(body_of(obj).getGlobalPlacement().toMatrix(), True)
              for obj in (crossbar, stem)]
    plans = {}
    for sign, name in ((-1, "CornerLeft"), (1, "CornerRight")):
        normal = h*sign
        for mouth, n, *_ in candidates[1][1]:
            if (n-normal).Length > TOL:
                continue
            origin = end+normal*(mouth-end).dot(normal)
            for swapped in (False, True):
                y, z = (-inward, normal) if swapped else (-normal, inward)
                canonical = App.Placement(origin, App.Rotation(y.cross(z), y, z, "ZXY"))
                placement = canonical.multiply(App.Placement(App.Vector(), App.Rotation(*metadata["source_rotation"])))
                points = [canonical.multVec(App.Vector(0, -metadata["bar_reach"]/2, 0)),
                          canonical.multVec(App.Vector(0, 0, metadata["stem_reach"]/2))]
                sizes = [metadata["bar_slot_size"], metadata["stem_slot_size"]]
                if swapped:
                    points.reverse()
                    sizes.reverse()
                try:
                    slots = [_integral_slot(crossbar, points[0], inward, candidates, "bar"),
                             _integral_slot(stem, points[1], normal, candidates, "stem")]
                    if any(abs(s["slot"]["mouth_width_mm"]-size) > .3 for s, size in zip(slots, sizes)):
                        continue
                except ValueError:
                    continue
                placed = shape.transformed(placement.toMatrix(), True)
                if any(placed.common(stock).Volume > 1e-6 for stock in stocks):
                    continue
                key = name+(":LegsSwapped" if swapped else "")
                plans[key] = dict(mode="integral", subtype="inner_gusset_r",
                                  connector_pose=pose_data(placement), slots=slots, machining=[])
    if not plans:
        raise ValueError("No collision-free inner gusset R position matches these profile slots")
    return plans


def _quick_plans(crossbar, stem, end, h, inward, metadata):
    candidates = [(obj, _slots(obj)) for obj in (crossbar, stem)]
    init, section = _section(stem)
    bores = json.loads(getattr(init.Profil, "TappingPoints", "[]"))
    plans = {}
    for bore in bores:
        point = section.multVec(App.Vector(*bore["position_mm"], 0))
        point += inward*(end-point).dot(inward)
        try:
            bar_slot = _integral_slot(crossbar, point, inward, candidates, "bar")
        except ValueError:
            continue
        if abs(bar_slot["slot"]["mouth_width_mm"]-metadata["bar_slot_size"]) > .3:
            continue
        for angle in metadata["orientations"]:
            for sign, side in ((1, "Front"), (-1, "Back")):
                x, z = -inward, h*sign
                rotation = App.Rotation(x, z.cross(x), z, "ZXY")
                # The N6 square head permits both sleeve orientations in one asset.
                if metadata["orientations"] == [0, 90] and angle == 90:
                    rotation = rotation.multiply(App.Rotation(App.Vector(1, 0, 0), -90))
                direction = rotation.multVec(App.Vector(0, 1, 0) if angle == 0 or len(metadata["orientations"]) == 2
                                             else App.Vector(0, 0, -1))
                normal = -direction
                matches = [(p, s, a, length) for p, n, a, length, s in candidates[1][1]
                           if (n-normal).Length < TOL]
                if not matches:
                    continue
                for mouth, spec, axis, length in matches:
                    # Center the transverse bore on the original core axis.
                    transverse = (point-mouth)-axis*(point-mouth).dot(axis)
                    if (transverse-normal*transverse.dot(normal)).Length > TOL:
                        continue
                    if abs(spec["mouth_width_mm"]-metadata["stem_slot_size"]) > .3:
                        continue
                    extents = [section.multVec(v.Point).dot(normal) for v in init.Profil.Shape.Vertexes]
                    thickness = max(extents)-min(extents)
                    if metadata["distance"] == "p/2":
                        pitch = getattr(init.Profil, "ModularDimension", None)
                        if pitch is None:
                            continue
                        distance = pitch/2
                    else:
                        distance = metadata["distance"]
                    center = point+inward*distance
                    entry = center+normal*abs((point-mouth).dot(normal))
                    try:
                        stem_slot = _integral_slot(stem, entry, normal, candidates, "stem")
                    except ValueError:
                        continue
                    depth = metadata["depth"] or thickness
                    if distance+metadata["diameter"]/2 >= length or depth > thickness+TOL:
                        continue
                    offsets = {str(i): [metadata["source_bore_x"]-distance, 0, 0]
                               for i in metadata["adjustable_solids"]}
                    key = f"{bore['id']}:{angle}:{side}"
                    plans[key] = dict(mode="integral", subtype="quick_connector",
                        connector_pose=pose_data(App.Placement(point, rotation)), slots=[bar_slot, stem_slot],
                        component_offsets=offsets, elastic_solids=metadata["elastic_solids"],
                        machining=[dict(target=stem.Name, type="BlindHole" if metadata["depth"] else "ThroughHole",
                                        origin=xyz(entry), axis=xyz(direction), diameter=metadata["diameter"],
                                        depth=depth, distance_from_end=distance, source_rule=metadata["rule"])])
    if not plans:
        raise ValueError("Quick connector requires compatible slots, a core axis and sufficient machining depth")
    return plans


def connector_shape(shape, plan, *, rigid=False):
    """Retain source solids; adjust only explicitly movable source components."""
    offsets = plan.get("component_offsets", {})
    elastic = plan.get("elastic_solids", []) if rigid else []
    pieces = []
    for i, solid in enumerate(shape.Solids):
        if i in elastic:
            continue
        piece = solid.copy()
        if str(i) in offsets:
            piece.translate(App.Vector(*offsets[str(i)]))
        pieces.append(piece)
    return pieces[0] if len(pieces) == 1 else Part.makeCompound(pieces)


def _bracket_plans(crossbar, stem, end, horizontal, inward, connector, metadata):
    """Fit the two measured, perpendicular mounting planes to actual slots."""
    candidates = [(obj, _slots(obj)) for obj in (crossbar, stem)]
    plans = {}
    ports = metadata["ports"]
    if len(ports) != 2 or {p["id"] for p in ports} != {"leg_y", "leg_z"}:
        raise ValueError("Bracket needs measured leg_y and leg_z mounting frames")
    for sign, name in ((-1, "CornerLeft"), (1, "CornerRight")):
        normal = horizontal*sign
        for mouth, n, *_ in candidates[1][1]:
            if (n-normal).Length > TOL:
                continue
            origin = end+normal*(mouth-end).dot(normal)
            rotation = App.Rotation((-normal).cross(inward), -normal, inward, "ZXY")
            placement = App.Placement(origin, rotation)
            slots = []
            try:
                for port in ports:
                    point = placement.multVec(App.Vector(*port["origin_mm"]))
                    outward = -rotation.multVec(App.Vector(*port["z_axis"]))
                    target, spec, tangent, along, length = _on_slot(point, outward, candidates)
                    expected = stem if port["id"] == "leg_y" else crossbar
                    if target != expected or abs(spec["mouth_width_mm"]-port["slot_size_mm"]) > .3:
                        raise ValueError("Bracket does not match the selected profile slots")
                    transverse = tangent.cross(outward).normalize()
                    slots.append(dict(id=port["id"], target=target.Name, point=xyz(point),
                        axis=xyz(outward), x=xyz(transverse), slot=spec, along=along, available_length=length,
                        thickness=port["thickness"], diameter=port["diameter"], fastening="slot_nut",
                        bolt_frame=pose_data(frame(point+outward*port["thickness"], transverse, -outward)),
                        nut_frame=pose_data(frame(point, transverse, outward))))
            except ValueError:
                continue
            if metadata.get("integral"):
                for slot in slots:
                    slot["fastening"] = "integral"
                    slot["joint_frame"] = pose_data(frame(App.Vector(*slot["point"]),
                                                         App.Vector(*slot["x"]), App.Vector(*slot["axis"])))
                    slot.pop("bolt_frame")
                    slot.pop("nut_frame")
                plans[name] = dict(mode="integral", subtype="bracket_set", connector_pose=pose_data(placement),
                                   slots=slots, machining=[])
            else:
                plans[name] = dict(mode="bracket", connector_pose=pose_data(placement), slots=slots)
    if not plans:
        raise ValueError("No bracket corner fits both profiles' measured slot positions")
    return plans


def validate_fastener(slot, bolt, nut=None):
    """Validate explicit dimensions before creating or moving any Body."""
    b, n = mount_data(bolt), mount_data(nut)
    if not b or b.get("kind") != "bolt":
        raise ValueError("Select a bolt with MountData")
    if b["diameter"] > slot["diameter"]+TOL:
        raise ValueError("Bolt does not fit the clearance hole")
    if slot.get("fastening") == "slot_nut":
        if (b.get("role") != "socket_bolt" or n.get("role") != "slot_nut"
                or b.get("thread") != n.get("thread")
                or abs(n["slot_size"]-slot["slot"]["mouth_width_mm"]) > .3):
            raise ValueError("Bracket needs a matching socket screw and slot nut")
        engagement = b["length"]-slot["thickness"]-n["engagement_start"]
        available = n["engagement_end"]-n["engagement_start"]
        if min(engagement, available) < b["diameter"]-TOL or b["head_diameter"] <= slot["diameter"]:
            raise ValueError("Screw engagement or head bearing does not fit the bracket")
        return
    if "slot" not in slot:
        engagement = b["length"]-slot["depth"]
        if (b.get("role") != "tap_bolt" or b.get("thread") != slot["thread"]
                or engagement < b["diameter"] or engagement > slot["tap_depth"]+TOL):
            raise ValueError("End bolt thread or engagement does not fit the tapped hole")
        if nut is not None:
            raise ValueError("End tapping does not use a nut")
        return
    spec = slot["slot"]
    dimensions = [spec.get(k) for k in ("mouth_width_mm", "cavity_width_mm", "cavity_depth_mm", "lip_thickness_mm")]
    if any(v is None for v in dimensions):
        raise ValueError("Slot cavity dimensions are unknown; cannot validate a T bolt")
    mouth, cavity, depth, lip = dimensions
    if (b.get("role") != "slot_bolt" or b["diameter"] > mouth
            or not mouth < b["head_width"] < cavity or b["head_height"]+lip > depth
            or min(slot["along"], slot["available_length"]-slot["along"]) < b["head_length"]/2):
        raise ValueError("T bolt head or shaft does not fit the profile slot")
    if (n.get("role") != "nut" or n.get("thread") != b["thread"]
            or n["across_flats"] <= slot["diameter"]
            or b["length"] < lip+slot["thickness"]+n["height"]):
        raise ValueError("Nut thread, bearing face or bolt length does not fit")
