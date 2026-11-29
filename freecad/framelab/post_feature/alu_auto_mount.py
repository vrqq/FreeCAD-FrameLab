"""Split mounting controller: outputs depend on Arg, never on native Joints."""
import json
import re
from contextlib import contextmanager

import FreeCAD as App
import Part

from ..core.feature import PostFeature, body_of, feature_key, placement_key, UpstreamError
from ..core.mount_geometry import (mount_data, mounting_plans, inputs, validate_fastener,
                                  pose, pose_data, frame, connector_shape as mount_shape)
from ..core.transaction import transaction

_editing = 0
_watches = {}
if globals().get("_observer") is not None:
    App.removeDocumentObserver(_observer)
_observer = None
JOINT_PROPS = {"JointType", "Reference1", "Reference2", "Detach1", "Detach2",
               "Placement1", "Placement2", "Offset1", "Offset2", "Angle", "Distance",
               "Distance2", "Rotation", "Offset", "Reverse", "Suppressed",
               "EnableLengthMin", "EnableLengthMax", "EnableAngleMin", "EnableAngleMax",
               "LengthMin", "LengthMax", "AngleMin", "AngleMax", "ExpressionEngine"}


@contextmanager
def editing():
    global _editing
    _editing += 1
    try:
        yield
    finally:
        _editing -= 1


def output(obj, typ, name, value=None, *, hidden=False):
    obj.addProperty("App::Property"+typ, name, "ALUAutoMount · OUTPUT", "Edit with ALUAutoMount panel/API", 9)
    if hidden:
        obj.setEditorMode(name, 2)
    if value is not None:
        setattr(obj, name, value)


def _set(obj, prop, value):
    if getattr(obj, prop) != value:
        setattr(obj, prop, value)


def _serial(value):
    if isinstance(value, App.Placement):
        return placement_key(value)
    if hasattr(value, "Document"):
        return value.Name
    if isinstance(value, (list, tuple)):
        return [_serial(v) for v in value]
    if hasattr(value, "Value"):
        return value.Value
    return value


def _watched(joint, prop):
    if prop not in JOINT_PROPS:
        return False
    if prop.startswith("Placement") and not getattr(joint, "Detach"+prop[-1], False):
        return False
    if prop.startswith("Placement") and any(path == prop for path, _ in joint.ExpressionEngine):
        return False
    if prop == "Suppressed" and any(path == "Suppressed" for path, _ in joint.ExpressionEngine):
        return False
    return True


def joint_signature(joints):
    return json.dumps([(j.Name, [(p, _serial(getattr(j, p))) for p in sorted(JOINT_PROPS)
                                if p in j.PropertiesList and _watched(j, p)]) for j in joints], sort_keys=True)


def suppress(ctrl, reason):
    if ctrl is None or not ctrl.Arg:
        return
    _set(ctrl, "suppress", True)
    _set(ctrl, "ErrorMsg", reason)
    arg = ctrl.Arg
    if not arg.Suppressed:
        arg.Suppressed = True
        arg.touch()  # Output properties deliberately do not dirty dependencies.


class JointObserver:
    """Constant-time dispatch; no scanning documents or replacing Joint proxies."""
    def slotChangedObject(self, obj, prop):
        if _editing or obj.Document.Restoring or obj.Document.Transacting or not _watched(obj, prop):
            return
        if prop.startswith("Reference") and obj.Document.Recomputing:
            return  # Native TNP rewrites; repair_ports publishes the new subelement.
        for docname, name in tuple(_watches.get((obj.Document.Name, obj.Name), ())):
            doc = App.getDocument(docname)
            listener = doc.getObject(name) if doc else None
            if listener and listener.Owner:
                suppress(listener.Owner, "Joint parameters changed; review and apply ALUAutoMount")

    def slotDeletedObject(self, obj):
        if _editing or obj.Document.Restoring or obj.Document.Transacting:
            return
        for docname, name in tuple(_watches.pop((obj.Document.Name, obj.Name), ())):
            doc = App.getDocument(docname)
            listener = doc.getObject(name) if doc else None
            if listener and listener.Owner:
                suppress(listener.Owner, "A mounting Joint was deleted; review ALUAutoMount")

    def slotDeletedDocument(self, doc):
        for key in list(_watches):
            if key[0] == doc.Name:
                del _watches[key]

    def slotUndoDocument(self, doc):
        for obj in doc.Objects:
            if isinstance(getattr(obj, "Proxy", None), JointListener):
                watch(obj)

    slotRedoDocument = slotUndoDocument

    def slotRecomputedObject(self, obj):
        if getattr(obj, "FeatureType", "") == "ALUAutoMount":
            repair_ports(obj)


def repair_ports(feature):
    """Heal native TNP references after a cut, suppression, deletion or Undo.

    JCS expressions use stable named frames; subelements are refreshed from
    the same named port map. An inactive step references the Body origin.
    """
    ports = json.loads(feature.Ports) if not feature.ErrorMsg and not feature.Shape.isNull() else {}
    for joint in feature.InList:
        if getattr(joint, "MountFeature", None) != feature:
            continue
        port = ports.get(joint.MountPort)
        element = feature.Name+"."+port["element"] if port else ""
        reference = (body_of(feature), [element, element])
        if joint.Reference1 != reference:
            with editing():
                joint.Reference1 = reference
                for docname, name in tuple(_watches.get((joint.Document.Name, joint.Name), ())):
                    doc = App.getDocument(docname)
                    listener = doc.getObject(name) if doc else None
                    if listener:
                        listener.Baseline = joint_signature(listener.Joints)


def watch(listener):
    global _observer
    if _observer is None:
        _observer = JointObserver()
        App.addDocumentObserver(_observer)
    identity = (listener.Document.Name, listener.Name)
    for key in list(_watches):
        _watches[key].discard(identity)
        if not _watches[key]:
            del _watches[key]
    for joint in listener.Joints:
        _watches.setdefault((joint.Document.Name, joint.Name), set()).add(identity)


class JointListener:
    def __init__(self, obj, owner):
        output(obj, "LinkHidden", "Owner", owner, hidden=True)
        output(obj, "LinkListGlobal", "Joints", [])
        output(obj, "String", "Baseline", "[]", hidden=True)
        obj.Proxy = self

    def mustExecute(self, obj):
        # Native Joint dependencies dirty this object; the observer handles
        # edits before recompute. Do not serialize every Joint on idle passes.
        return False

    def execute(self, obj):
        if _editing:
            return
        signature = joint_signature(obj.Joints)
        if signature != obj.Baseline:
            suppress(obj.Owner, "Joint parameters changed; review and apply ALUAutoMount")
            obj.Baseline = signature
        watch(obj)

    def onDocumentRestored(self, obj):
        watch(obj)

    def dumps(self):
        return None

    def loads(self, state):
        pass


class MountArg:
    def __init__(self, obj, ctrl):
        for typ, name, value in (("LinkHidden", "Controller", ctrl), ("LinkListGlobal", "Inputs", []),
                                 ("LinkGlobal", "Connector", None), ("LinkListHidden", "DeleteListener", []),
                                 ("String", "Config", "{}"), ("String", "Plan", "{}"),
                                 ("Bool", "Suppressed", False), ("String", "ErrorMsg", ""),
                                 ("Integer", "Generation", 0)):
            output(obj, typ, name, value, hidden=name in ("Controller", "Config", "Plan", "DeleteListener"))
        self._key = None
        obj.Proxy = self

    def snapshot(self, obj):
        members = list(obj.DeleteListener)
        cfg = json.loads(obj.Config)
        geometry = (cfg.get("position"), cfg.get("machining"), cfg.get("member_count"))
        return (tuple(feature_key(f) for f in obj.Inputs), feature_key(obj.Connector),
                geometry, obj.Suppressed, getattr(obj.Controller, "Name", None),
                tuple((m.Name, getattr(m.BaseFeature, "Name", "")) for m in members))

    def mustExecute(self, obj):
        try:
            return self._key != self.snapshot(obj)
        except Exception:
            return True

    def execute(self, obj):
        key = self.snapshot(obj)
        if key == getattr(self, "_key", None):
            return
        try:
            cfg = json.loads(obj.Config)
            if obj.Controller is None:
                raise ValueError("ALUAutoMount controller was deleted")
            members = obj.DeleteListener
            if len(members) != cfg["member_count"] or any(m.JointCtrl != obj for m in members):
                raise ValueError("A mounting feature was deleted or disconnected")
            # Keep references aligned with native BaseFeature history edits.
            sources = [m.BaseFeature for m in members if m.Role == "Profile"]
            if any(s is None for s in sources):
                raise ValueError("Mounting input was deleted")
            _set(obj, "Inputs", sources)
            connector = next((m.BaseFeature for m in members if m.Role == "Connector"), None)
            _set(obj, "Connector", connector)
            if obj.Suppressed:
                plan = {}
            else:
                plans = mounting_plans(sources, connector, **cfg["machining"])
                if cfg["position"] not in plans:
                    raise ValueError("Selected mounting position is no longer available")
                plan = plans[cfg["position"]]
            _set(obj, "Plan", json.dumps(plan))
            _set(obj, "ErrorMsg", "")
        except Exception as error:
            _set(obj, "Plan", "{}")
            _set(obj, "ErrorMsg", str(error))
        obj.Generation += 1
        self._key = self.snapshot(obj)

    def onDocumentRestored(self, obj):
        self._key = None

    def dumps(self):
        return None

    def loads(self, state):
        self._key = None


class ALUAutoMountCtrl:
    def __init__(self, obj):
        for typ, name, value in (("LinkHidden", "Arg", None), ("LinkListGlobal", "Listener", []),
                                 ("LinkHidden", "JointListener", None), ("LinkHidden", "MountGroup", None),
                                 ("LinkListGlobal", "Inputs", []), ("LinkGlobal", "Connector", None),
                                 ("Bool", "suppress", False), ("String", "ErrorMsg", "")):
            output(obj, typ, name, value, hidden=name in ("Arg", "JointListener", "MountGroup"))
        obj.Proxy = self
        if App.GuiUp:
            from ..gui.mount_panel import MountViewProvider
            MountViewProvider(obj.ViewObject)

    def mustExecute(self, obj):
        return bool(obj.Arg and (obj.Inputs != obj.Arg.Inputs or obj.Connector != obj.Arg.Connector
                                 or obj.suppress != obj.Arg.Suppressed
                                 or (obj.Arg.ErrorMsg and obj.ErrorMsg != obj.Arg.ErrorMsg)
                                 or (not obj.Arg.ErrorMsg and not obj.Arg.Suppressed and obj.ErrorMsg)))

    def execute(self, obj):
        if obj.Arg:
            _set(obj, "Inputs", obj.Arg.Inputs)
            _set(obj, "Connector", obj.Arg.Connector)
            _set(obj, "suppress", obj.Arg.Suppressed)
            if obj.Arg.ErrorMsg:
                _set(obj, "ErrorMsg", obj.Arg.ErrorMsg)
            elif not obj.Arg.Suppressed:
                _set(obj, "ErrorMsg", "")

    def dumps(self):
        return None

    def loads(self, state):
        pass


class AssetInit(PostFeature):
    """Persistent immutable asset copy; also supports imported connector Bodies."""
    kind = "Init"
    material_categories = ("*",)

    def __init__(self, obj, asset):
        super().__init__(obj)
        output(obj, "LinkGlobal", "Asset", asset)

    def input_key(self, obj):
        return feature_key(obj.Asset)

    def execute(self, obj):
        key = self.input_key(obj)
        if key == getattr(self, "_input_key", None) and self.output_key(obj) == getattr(self, "_output_key", None):
            return
        try:
            if not obj.Asset or obj.Asset.Shape.isNull():
                raise ValueError("Mounting asset is missing")
            obj.Shape = obj.Asset.Shape.copy()
            obj.ProcessData = json.dumps(dict(material_category="Hardware", operations=[]))
            obj.ErrorMsg = ""
        except Exception as error:
            obj.Shape = Part.Shape()
            obj.ErrorMsg = str(error)
        self._input_key, self._output_key = key, self.output_key(obj)


class ALUAutoMount(PostFeature):
    kind = "ALUAutoMount"
    material_categories = ("*",)
    reference_geometry = True

    def __init__(self, obj, arg, role):
        super().__init__(obj)
        output(obj, "LinkGlobal", "JointCtrl", arg)
        output(obj, "String", "Role", role, hidden=True)
        output(obj, "String", "Ports", "{}")

    def parameters(self, obj):
        arg = obj.JointCtrl
        return (arg.Name, arg.Generation, arg.Suppressed, arg.ErrorMsg, obj.Role) if arg else (None,)

    def execute(self, obj):
        self.allow_multiple_solids = obj.Role == "Connector"
        super().execute(obj)

    def compute(self, obj, previous):
        arg = obj.JointCtrl
        if arg is None or not isinstance(arg.Proxy, MountArg):
            raise ValueError("ALUAutoMount Arg is missing")
        if arg.ErrorMsg:
            raise UpstreamError(arg.ErrorMsg)
        data = json.loads(previous.ProcessData)
        _set(obj, "Ports", "{}")
        if arg.Suppressed:
            data.setdefault("operations", []).append(dict(type=self.kind, suppressed=True))
            return previous.Shape.copy(), data
        plan = json.loads(arg.Plan)
        if not plan:
            raise ValueError("Mounting plan is unavailable")
        shape = (mount_shape(previous.Shape, plan) if obj.Role == "Connector"
                 else previous.Shape.Solids[0].copy())
        inverse = body_of(obj).getGlobalPlacement().inverse()
        ports, tools, records = {}, [], []
        if obj.Role == "Profile" and previous == arg.Inputs[0] and "connector_pose" in plan:
            ports["ConnectorPlace"] = pose_data(inverse.multiply(pose(plan["connector_pose"])))
        for slot in plan["slots"]:
            direction = App.Vector(*slot["axis"])
            point = App.Vector(*slot["point"])
            if slot.get("fastening") == "integral":
                if obj.Role == "Connector" or slot["target"] == previous.Name:
                    ports["MountPlace"+slot["id"]] = pose_data(inverse.multiply(pose(slot["joint_frame"])))
                continue
            if slot.get("fastening") == "slot_nut":
                name = ("BoltPlace" if obj.Role == "Connector" else "NutPlace")+slot["id"]
                if obj.Role == "Connector" or slot["target"] == previous.Name:
                    placement = slot["bolt_frame"] if obj.Role == "Connector" else slot["nut_frame"]
                    ports[name] = pose_data(inverse.multiply(pose(placement)))
                continue
            if obj.Role == "Connector":
                origin = point+direction*slot["thickness"]
                name = "NutPlace"+slot["id"]
            elif slot["target"] == previous.Name:
                origin = point-direction*slot["slot"]["lip_thickness_mm"] if "slot" in slot else point
                name = "BoltPlace"+slot["id"]
            else:
                name = None
            if name:
                ports[name] = pose_data(inverse.multiply(frame(origin, App.Vector(*slot["x"]), direction)))
            if plan["mode"] == "end_tap" and previous.Name in (slot["target"], slot["tap_target"]):
                tapping = previous.Name == slot["tap_target"]
                start = App.Vector(*(slot["tap_point"] if tapping else slot["point"]))
                diameter = slot["tap_diameter"] if tapping else slot["diameter"]
                depth = slot["tap_depth"] if tapping else slot["depth"]
                local_start = inverse.multVec(start)
                local_axis = inverse.Rotation.multVec(direction)
                tools.append(Part.makeCylinder(diameter/2, depth+2e-4,
                                              local_start-local_axis*1e-4, local_axis))
                records.append(dict(type="Tap" if tapping else "ThroughHole", diameter=diameter, depth=depth,
                                    origin=list(local_start), axis=list(local_axis),
                                    thread=slot["thread"] if tapping else None,
                                    pitch=slot["pitch"] if tapping else None, thread_geometry="cosmetic"))
        for operation in plan.get("machining", []):
            if obj.Role != "Profile" or operation["target"] != previous.Name:
                continue
            start = inverse.multVec(App.Vector(*operation["origin"]))
            axis = inverse.Rotation.multVec(App.Vector(*operation["axis"]))
            # Bore depth is measured from the actual exterior face.
            tools.append(Part.makeCylinder(operation["diameter"]/2, operation["depth"]+1e-4,
                                           start-axis*1e-4, axis))
            records.append(dict(operation, origin=list(start), axis=list(axis)))
        if tools:
            shape = shape.cut(Part.makeCompound(tools)).removeSplitter()
        # Native joints reference these actual newly created subelements.
        offset = len(shape.Vertexes)
        mapping = {name: dict(frame=placement, element="Vertex"+str(offset+i))
                   for i, (name, placement) in enumerate(ports.items(), 1)}
        if ports:
            shape = Part.makeCompound([shape]+[Part.Vertex(pose(p).Base) for p in ports.values()])
        _set(obj, "Ports", json.dumps(mapping))
        for name, placement in ports.items():
            if name not in obj.PropertiesList:
                output(obj, "Placement", name)
            _set(obj, name, pose(placement))
        data.setdefault("operations", []).append(dict(type=self.kind, controller=arg.Name,
                                                       machining=records, ports=mapping))
        return shape, data


def create_mount_body(asset, *, parent=None, name=None, recompute=True):
    """Instantiate one library asset as a Body + FeaturePython Init."""
    from ..core.api import _view, _show_tip
    from ..core.vendor import link_vendor_asset
    doc = parent.Document if parent else (asset.Document if hasattr(asset, "Document") else App.ActiveDocument)
    if doc is None:
        raise ValueError("Open a document")
    with transaction(doc, "Create mounting Body"), editing():
        asset = link_vendor_asset(asset, doc, recompute=False) if isinstance(asset, str) else asset
        if asset.Document != doc or not mount_data(asset):
            raise ValueError("Asset needs MountData in the same document")
        body = doc.addObject("PartDesign::Body", name or mount_data(asset)["kind"].title())
        body.Label = getattr(asset, "AssetPath", asset.Label)
        body.addProperty("App::PropertyBool", "FrameLabBody", "FrameLab")
        body.FrameLabBody = True
        body.setEditorMode("FrameLabBody", 2)
        if parent:
            parent.addObject(body)
        init = body.newObject("PartDesign::FeaturePython", "Init")
        AssetInit(init, asset)
        _view(init)
        body.Tip = init
        if recompute:
            doc.recompute()
        _show_tip(body)
        return body


class TipGate:
    def __init__(self, obj, required):
        output(obj, "LinkListGlobal", "Required", required)
        output(obj, "Bool", "Active", False)
        self._key = None
        obj.Proxy = self

    def snapshot(self, obj):
        branches = []
        for required in obj.Required:
            body = required.getParentGeoFeatureGroup()
            current, chain = body.Tip if body else None, []
            while current and current.Name not in chain:
                chain.append(current.Name)
                current = getattr(current, "BaseFeature", None)
            branches.append((required.Name, required.ErrorMsg, tuple(chain)))
        return tuple(branches)

    def execute(self, obj):
        active = bool(obj.Required)
        for required in obj.Required:
            body = required.getParentGeoFeatureGroup()
            current, seen = body.Tip if body else None, set()
            while current and current not in seen and current != required:
                seen.add(current)
                current = getattr(current, "BaseFeature", None)
            active = active and current == required and not required.ErrorMsg
        _set(obj, "Active", active)
        self._key = self.snapshot(obj)

    def mustExecute(self, obj):
        return getattr(self, "_key", None) != self.snapshot(obj)

    def dumps(self):
        return None

    def loads(self, state):
        self._key = None

    def onDocumentRestored(self, obj):
        self._key = None


def _assembly(obj):
    seen = set()
    while obj and obj not in seen:
        if obj.TypeId == "Assembly::AssemblyObject":
            return obj
        seen.add(obj)
        obj = obj.getParentGeoFeatureGroup() or obj.getParentGroup()
    raise ValueError("Place both profiles inside the same native Assembly")


def _step(previous, arg, role):
    from ..core.api import _view, _show_tip
    body = body_of(previous)
    step = body.newObject("PartDesign::FeaturePython", "QuickMatch")
    ALUAutoMount(step, arg, role)
    step.BaseFeature = previous
    _view(step)
    body.Tip = step
    _show_tip(body)
    return step


def _prefix(sources):
    return "_".join(body_of(f).Label for f in sources)


def _next_label(doc, prefix, digits):
    pattern = re.compile(re.escape(prefix)+r"(\d+)$")
    indices = [int(m[1]) for obj in doc.Objects if (m := pattern.fullmatch(obj.Label))]
    return prefix+str(max(indices, default=0)+1).zfill(digits)


def _fixed(assembly, target, moving, port, *, required, arg):
    import JointObject
    group = next((o for o in assembly.Group if o.TypeId == "Assembly::JointGroup"), None)
    if group is None:
        group = assembly.newObject("Assembly::JointGroup", "Joints")
    label = _next_label(assembly.Document, _prefix(arg.Inputs)+"_Fixed", 3)
    joint = group.newObject("App::FeaturePython", label)
    joint.Label = label
    JointObject.Joint(joint, 0)
    if App.GuiUp:
        JointObject.ViewProviderJoint(joint.ViewObject)
    body = body_of(target)
    element = target.Name+"."+port["element"] if port["element"] else ""
    joint.Reference1, joint.Reference2 = (body, [element, element]), (moving, ["", ""])
    joint.Detach1 = joint.Detach2 = True
    joint.Placement1 = pose(port["frame"])
    joint.Placement2 = pose(port["moving_frame"]) if "moving_frame" in port else App.Placement()
    if "name" in port:
        joint.setExpression("Placement1", target.Name+"."+port["name"])
        output(joint, "LinkGlobal", "MountFeature", target, hidden=True)
        output(joint, "String", "MountPort", port["name"], hidden=True)
    if "moving_name" in port:
        joint.setExpression("Placement2", port["moving_feature"].Name+"."+port["moving_name"])
    gate = assembly.newObject("App::FeaturePython", "MountTipGate")
    TipGate(gate, required)
    if App.GuiUp:
        gate.ViewObject.ShowInTree = False
    joint.setExpression("Suppressed", f"{arg.Name}.Suppressed ? 1 : ({gate.Name}.Active == 0)")
    # JCS frames are equal at creation; native solve can subsequently move hardware.
    moving.Placement = (moving.getParentGeoFeatureGroup().getGlobalPlacement().inverse()
                        .multiply(body.getGlobalPlacement()).multiply(joint.Placement1)
                        .multiply(joint.Placement2.inverse()))
    return joint, gate


def _bind(ctrl, bindings):
    """Rebuild only owned joints. Existing fastener Bodies retain identity."""
    doc, arg = ctrl.Document, ctrl.Arg
    assembly = _assembly(body_of(arg.Inputs[0]))
    listener = ctrl.JointListener
    old_gates = [doc.getObject(n) for n in json.loads(arg.Config).get("gates", [])]
    for joint in list(ctrl.Listener):
        doc.removeObject(joint.Name)
    for gate in old_gates:
        if gate:
            doc.removeObject(gate.Name)
    joints, gates = [], []
    plan = json.loads(arg.Plan)
    members = list(arg.DeleteListener)
    connector_step = next((f for f in members if f.Role == "Connector"), None)
    connector_body = body_of(connector_step) if connector_step else None
    if connector_body:
        placement = assembly.getGlobalPlacement().inverse().multiply(pose(plan["connector_pose"]))
        if placement_key(placement) != placement_key(connector_body.Placement):
            connector_body.Placement = placement
        doc.recompute()
        if plan["mode"] == "integral":
            connector_ports = json.loads(connector_step.Ports)
            for slot in plan["slots"]:
                target = next(f for f in members if f.BaseFeature.Name == slot["target"])
                name = "MountPlace"+slot["id"]
                port = dict(json.loads(target.Ports)[name], name=name,
                            moving_frame=connector_ports[name]["frame"],
                            moving_feature=connector_step, moving_name=name)
                joint, gate = _fixed(assembly, target, connector_body, port, required=members, arg=arg)
                joints.append(joint); gates.append(gate)
        else:
            crossbar = next(f for f in members if f.BaseFeature == arg.Inputs[0])
            port = dict(json.loads(crossbar.Ports)["ConnectorPlace"], name="ConnectorPlace")
            joint, gate = _fixed(assembly, crossbar, connector_body, port,
                                 required=members, arg=arg)
            joints.append(joint); gates.append(gate)
    slots = {s["id"]: s for s in plan["slots"]}
    for slot_id, hardware in bindings.items():
        slot = slots[slot_id]
        profile_step = next(f for f in members if f.BaseFeature.Name == slot["target"])
        target = connector_step if slot.get("fastening") == "slot_nut" else profile_step
        bolt = hardware[0]
        port = dict(json.loads(target.Ports)["BoltPlace"+slot_id], name="BoltPlace"+slot_id)
        joint, gate = _fixed(assembly, target, bolt, port, required=members, arg=arg)
        joints.append(joint); gates.append(gate)
        if len(hardware) == 2:
            target = profile_step if slot.get("fastening") == "slot_nut" else connector_step
            port = dict(json.loads(target.Ports)["NutPlace"+slot_id], name="NutPlace"+slot_id)
            joint, gate = _fixed(assembly, target, hardware[1], port, required=members, arg=arg)
            joints.append(joint); gates.append(gate)
    cfg = json.loads(arg.Config)
    cfg.update(gates=[g.Name for g in gates], bindings={k: [o.Name for o in v] for k, v in bindings.items()})
    arg.Config = json.dumps(cfg)
    ctrl.Listener = joints
    listener.Joints, listener.Baseline = joints, joint_signature(joints)
    watch(listener)


def add_alu_auto_mount(items, connector=None, *, position=None, fasteners=None, **machining):
    """Create an undoable mount. See mounting_plans for positions.

    fasteners maps slot ID to (bolt, nut) or (bolt,), each a Body or library ID.
    Omitted slots remain empty. A connector is a Body or a library ID; None
    drills the crossbar and taps the stem. Use update_alu_auto_mount to edit.
    """
    sources = inputs(items)
    doc = sources[0].Document
    assembly = _assembly(body_of(sources[0]))
    if _assembly(body_of(sources[1])) != assembly:
        raise ValueError("Profiles must share one Assembly")
    if any(body_of(f).Tip != f for f in sources):
        raise ValueError("New mounting inputs must be current Body tips")
    with transaction(doc, "Add ALUAutoMount"), editing():
        label = _next_label(doc, _prefix(sources)+"_MatchGroup", 2)
        group = assembly.newObject("App::DocumentObjectGroup", label)
        group.Label = label
        if isinstance(connector, str):
            connector = create_mount_body(connector, parent=assembly, name="Connector", recompute=False)
            group.addObject(connector)
        connector_feature = connector.Tip if connector is not None else None
        if connector and (connector.Document != doc or _assembly(connector) != assembly
                          or connector in [body_of(f) for f in sources]):
            raise ValueError("Connector must be a different Body in the same Assembly")
        plans = mounting_plans(sources, connector_feature, **machining)
        position = position or next(iter(plans))
        if position not in plans:
            raise ValueError("Unavailable mounting position: "+position)
        ctrl = assembly.newObject("App::FeaturePython", "ALUAutoMountCtrl")
        ALUAutoMountCtrl(ctrl)
        ctrl.MountGroup = group
        group.addObject(ctrl)
        arg = doc.addObject("App::FeaturePython", "MountArg")
        MountArg(arg, ctrl)
        ctrl.Arg = arg
        listener = doc.addObject("App::FeaturePython", "MountJointListener")
        JointListener(listener, ctrl)
        ctrl.JointListener = listener
        members = [_step(f, arg, "Profile") for f in sources]
        if connector_feature:
            members.append(_step(connector_feature, arg, "Connector"))
        arg.Inputs, arg.Connector, arg.DeleteListener = sources, connector_feature, members
        arg.Config = json.dumps(dict(position=position, machining=machining, member_count=len(members), bindings={},
                                     group_label=group.Label, group_prefix=_prefix(sources)))
        arg.touch()
        doc.recompute()
        _check(arg)
        bindings = _hardware(ctrl, fasteners or {}, plans[position])
        _bind(ctrl, bindings)
        ctrl.Inputs, ctrl.Connector = sources, connector_feature
        doc.recompute()
        _check(arg)
        for obj in [ctrl, arg]+members:
            obj.OutListRecursive
        return ctrl


def _check(arg):
    errors = [arg.ErrorMsg]+[f.ErrorMsg for f in arg.DeleteListener]
    if any(errors):
        raise ValueError(next(e for e in errors if e))


def _hardware(ctrl, selections, plan):
    from ..core.vendor import link_vendor_asset
    assembly = _assembly(ctrl)
    slots = {s["id"]: s for s in plan["slots"]}
    bindings, used = {}, set()
    connector_shape = None
    if plan["mode"] == "integral":
        if selections:
            raise ValueError("This connector includes its fastening components; no external fasteners are needed")
        shape = mount_shape(ctrl.Arg.Connector.Shape, plan, rigid=True)
        placed = shape.transformed(pose(plan["connector_pose"]).toMatrix(), True)
        for feature in ctrl.Arg.DeleteListener:
            if feature.Role == "Profile":
                stock = feature.Shape.transformed(body_of(feature).getGlobalPlacement().toMatrix(), True)
                if placed.common(stock).Volume > 1e-6:
                    raise ValueError("Integral connector intersects profile material at this position")
        return {}
    if plan["mode"] == "bracket":
        connector_shape = ctrl.Arg.Connector.Shape.transformed(pose(plan["connector_pose"]).toMatrix(), True)
        for source in ctrl.Arg.Inputs:
            stock = source.Shape.transformed(body_of(source).getGlobalPlacement().toMatrix(), True)
            if connector_shape.common(stock).Volume > 1e-6:
                raise ValueError("Bracket intersects profile material")
    for key, choices in selections.items():
        if key not in slots:
            raise ValueError("Unknown mounting slot: "+key)
        choices = list(choices) if isinstance(choices, (tuple, list)) else [choices]
        if len(choices) != (1 if plan["mode"] == "end_tap" else 2):
            raise ValueError("Connector needs bolt + nut; end tapping needs one bolt")
        assets = [link_vendor_asset(c, ctrl.Document, recompute=False) if isinstance(c, str) else c for c in choices]
        validate_fastener(slots[key], *assets)
        slot = slots[key]
        if slot.get("fastening") == "slot_nut":
            source = ctrl.Document.getObject(slot["target"])
            stock = source.Shape.transformed(body_of(source).getGlobalPlacement().toMatrix(), True)
            for asset, position in zip(assets, (slot["bolt_frame"], slot["nut_frame"])):
                shape = asset.Tip.Shape if asset.isDerivedFrom("PartDesign::Body") else asset.Shape
                if shape.transformed(pose(position).toMatrix(), True).common(stock).Volume > 1e-6:
                    raise ValueError("Bracket fastener intersects profile material")
                if shape.transformed(pose(position).toMatrix(), True).common(connector_shape).Volume > 1e-6:
                    raise ValueError("Bracket fastener intersects connector material")
        elif "slot" in slot:
            bolt_shape = assets[0].Tip.Shape if assets[0].isDerivedFrom("PartDesign::Body") else assets[0].Shape
            direction = App.Vector(*slot["axis"])
            origin = App.Vector(*slot["point"])-direction*slot["slot"]["lip_thickness_mm"]
            bolt_shape = bolt_shape.transformed(frame(origin, App.Vector(*slot["x"]), direction).toMatrix(), True)
            source = ctrl.Document.getObject(slot["target"])
            stock = source.Shape.transformed(body_of(source).getGlobalPlacement().toMatrix(), True)
            if bolt_shape.common(stock).Volume > 1e-6:
                raise ValueError("T bolt intersects profile material; select a different head")
        bodies = []
        for choice, asset in zip(choices, assets):
            if isinstance(choice, str):
                body = create_mount_body(asset, parent=assembly, recompute=False)
                ctrl.MountGroup.addObject(body)
            else:
                body = choice
                if (not body.isDerivedFrom("PartDesign::Body") or body.Document != ctrl.Document
                        or _assembly(body) != assembly or body in [body_of(f) for f in ctrl.Arg.DeleteListener]):
                    raise ValueError("Fastener must be a separate Body in this Assembly")
                if body in used or any(j for j in assembly.OutListRecursive
                                     if 'Reference2' in j.PropertiesList and j.Reference2 and j.Reference2[0] == body
                                     and j not in ctrl.Listener):
                    raise ValueError("Fastener already belongs to another mounting slot or Joint")
            if body.hasExtension("Part::AttachExtension") and str(body.MapMode) != "Deactivated":
                raise ValueError("Deactivate the fastener attachment before mounting with native Joints")
            used.add(body)
            bodies.append(body)
        bindings[key] = bodies
    return bindings


_UNSET = object()


def _replace_members(ctrl, items, connector):
    from ..core.api import _rewire, steps
    arg, doc = ctrl.Arg, ctrl.Document
    assembly = _assembly(ctrl)
    members = list(arg.DeleteListener)
    profiles = [m for m in members if m.Role == "Profile"]
    if items is None:
        sources = [m.BaseFeature for m in profiles]
    else:
        sources = []
        for item in items:
            if item.isDerivedFrom("PartDesign::Body"):
                member = next((m for m in profiles if body_of(m) == item), None)
                item = member.BaseFeature if member else item.Tip
            sources.append(item)
        inputs(sources)
    if connector is _UNSET:
        connector_source = arg.Connector
    else:
        if isinstance(connector, str):
            connector = create_mount_body(connector, parent=assembly, name="Connector", recompute=False)
            ctrl.MountGroup.addObject(connector)
        own = next((m for m in members if m.Role == "Connector"
                    and body_of(m) == connector), None)
        connector_source = own.BaseFeature if own else connector.Tip if connector else None
    desired = [(s, "Profile") for s in sources]
    if connector_source:
        desired.append((connector_source, "Connector"))
    if len({body_of(s) for s, _ in desired}) != len(desired):
        raise ValueError("Choose different profile and connector Bodies")
    if any(s.Document != doc or _assembly(body_of(s)) != assembly for s, _ in desired):
        raise ValueError("All mounting Bodies must share the controller's Assembly")
    retained = []
    for source, role in desired:
        member = next((m for m in members if m.BaseFeature == source and m.Role == role), None)
        if member is None:
            if body_of(source).Tip != source:
                raise ValueError("New mounting inputs must be current Body tips")
            if arg in source.OutListRecursive:
                raise ValueError("Mounting input depends on this controller")
            member = _step(source, arg, role)
        retained.append(member)
    for member in members:
        if member not in retained:
            body = body_of(member)
            order = [f for f in steps(body) if f != member]
            doc.removeObject(member.Name)
            _rewire(body, order)
    arg.DeleteListener = retained
    arg.Inputs, arg.Connector = sources, connector_source
    ctrl.Inputs, ctrl.Connector = sources, connector_source


def update_alu_auto_mount(ctrl, *, items=None, connector=_UNSET, position=None, fasteners=None, **machining):
    """The sole editing entry: revalidate geometry/hardware and rearm listeners.

    Existing slots retain their Bodies when fasteners is omitted. Suppression
    is cleared only after the complete configuration passes validation.
    """
    if not isinstance(getattr(ctrl, "Proxy", None), ALUAutoMountCtrl):
        raise ValueError("Expected an ALUAutoMount controller")
    doc, arg = ctrl.Document, ctrl.Arg
    with transaction(doc, "Edit ALUAutoMount"), editing():
        cfg = json.loads(arg.Config)
        _replace_members(ctrl, items, connector)
        prefix = _prefix(arg.Inputs)
        if prefix != cfg["group_prefix"]:
            if ctrl.MountGroup.Label == cfg["group_label"]:
                ctrl.MountGroup.Label = _next_label(doc, prefix+"_MatchGroup", 2)
                cfg["group_label"] = ctrl.MountGroup.Label
            cfg["group_prefix"] = prefix
        cfg["member_count"] = len(arg.DeleteListener)
        cfg["machining"].update(machining)
        cfg["position"] = position or cfg["position"]
        plans = mounting_plans(arg.Inputs, arg.Connector, **cfg["machining"])
        if cfg["position"] not in plans:
            raise ValueError("Unavailable mounting position")
        selections = fasteners if fasteners is not None else {
            k: [doc.getObject(n) for n in names] for k, names in cfg["bindings"].items()}
        if any(o is None for values in selections.values() for o in (values if isinstance(values, (list, tuple)) else [values])):
            raise ValueError("A selected fastener was deleted; choose a replacement")
        arg.Config, arg.Suppressed = json.dumps(cfg), False
        arg.touch()
        doc.recompute()
        _check(arg)
        bindings = _hardware(ctrl, selections, plans[cfg["position"]])
        _bind(ctrl, bindings)
        ctrl.suppress, ctrl.ErrorMsg = False, ""
        doc.recompute()
        _check(arg)
    return ctrl
