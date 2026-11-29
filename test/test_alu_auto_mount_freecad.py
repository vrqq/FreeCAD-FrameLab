"""Production ALUAutoMount integration tests; run in FreeCAD 1.1.4."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import FreeCAD as App
import FreeCADGui as Gui
import Part

from freecad.framelab.dev.spike_ALUAutoMount import create_fixture
from freecad.framelab.post_feature import alu_auto_mount as am
from freecad.framelab.core.mount_geometry import mounting_plans, pose
from freecad.framelab.core.transaction import finish_transaction
from freecad.framelab.gui.mount_panel import MountPanel

ROOT = Path(__file__).resolve().parents[1]/"freecad/framelab/dev/temp"
SIDE = {"Slot"+str(i): ("framelab/TBolt_M6x16", "framelab/Nut_M6") for i in range(1, 4)}


class AutoMountTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.doc, self.assembly, self.bodies = create_fixture("MountTest")

    def tearDown(self):
        if Gui.Control.activeDialog():
            Gui.Control.closeDialog()
        finish_transaction(self.doc, abort=True)
        App.closeDocument(self.doc.Name)
        if self.previous:
            App.setActiveDocument(self.previous.Name)

    def side(self):
        return am.add_alu_auto_mount(self.bodies, "framelab/TPlate_P6", fasteners=SIDE)

    def direct(self):
        return am.add_alu_auto_mount(self.bodies, fasteners={"BoltX": ("framelab/Bolt_M6x45",)})

    def clean(self):
        self.doc.recompute()
        self.assertEqual([(o.Name, o.State) for o in self.doc.Objects
                          if "Touched" in o.State or "Invalid" in o.State], [])
        for obj in self.doc.Objects:
            obj.OutListRecursive

    def solved(self, ctrl):
        self.assertEqual(self.assembly.solve(), 0)
        self.doc.recompute()
        for joint in ctrl.Listener:
            self.assertFalse(joint.Suppressed)
            a = joint.Reference1[0].getGlobalPlacement().multiply(joint.Placement1)
            b = joint.Reference2[0].getGlobalPlacement().multiply(joint.Placement2)
            self.assertLess((a.Base-b.Base).Length, 1e-6)
            self.assertLess(a.Rotation.inverted().multiply(b.Rotation).Angle, 1e-6)

    def test_dual_mount_geometry_native_joints_and_new_shape_ports(self):
        side, direct = self.side(), self.direct()
        self.assertEqual(len(side.Listener), 7)
        self.assertEqual(len(direct.Listener), 1)
        self.assertEqual(side.Arg.getTypeIdOfProperty("DeleteListener"), "App::PropertyLinkListHidden")
        self.assertEqual(side.getTypeIdOfProperty("Listener"), "App::PropertyLinkListGlobal")
        self.assertNotIn(side, side.Arg.OutList)
        for feature in side.Arg.DeleteListener:
            self.assertEqual(feature.ErrorMsg, "")
            self.assertEqual(feature.getTypeIdOfProperty("JointCtrl"), "App::PropertyLinkGlobal")
            for port in json.loads(feature.Ports).values():
                vertex = feature.Shape.getElement(port["element"])
                self.assertLess((vertex.Point-pose(port["frame"]).Base).Length, 1e-7)
        for feature in direct.Arg.DeleteListener:
            self.assertEqual(feature.ErrorMsg, "")
            self.assertLess(feature.Shape.Volume, feature.BaseFeature.Shape.Volume)
            record = json.loads(feature.ProcessData)["operations"][-1]["machining"][0]
            self.assertIn(record["type"], ("Tap", "ThroughHole"))
            if record["type"] == "Tap":
                self.assertEqual(record["thread"], "M6")
        for slot in json.loads(side.Arg.Plan)["slots"]:
            bolt = self.doc.getObject(json.loads(side.Arg.Config)["bindings"][slot["id"]][0])
            profile = self.doc.getObject(slot["target"]).getParentGeoFeatureGroup()
            bolt_shape = bolt.Tip.Shape.transformed(bolt.getGlobalPlacement().toMatrix(), True)
            stock = profile.Tip.Shape.transformed(profile.getGlobalPlacement().toMatrix(), True)
            self.assertLess(bolt_shape.common(stock).Volume, 1e-6)
        self.solved(side); self.solved(direct); self.clean()

    def test_joint_edit_suppresses_only_its_mount_and_api_rearms(self):
        side, direct = self.side(), self.direct()
        hashes = [f.Shape.hashCode() for f in side.Arg.DeleteListener]
        side.Listener[1].Offset1.Base.x += 2
        self.assertTrue(side.suppress)
        self.assertTrue(side.Arg.Suppressed)
        self.doc.recompute()
        self.assertTrue(all(j.Suppressed for j in side.Listener))
        self.assertFalse(direct.suppress)
        self.assertTrue(any(f.Shape.hashCode() != old for f, old in zip(side.Arg.DeleteListener, hashes)))
        am.update_alu_auto_mount(side)
        self.assertFalse(side.suppress)
        self.solved(side); self.solved(direct); self.clean()

    def test_output_properties_are_readonly_and_do_not_trigger_geometry(self):
        ctrl = self.direct()
        for obj in (ctrl, ctrl.Arg):
            for prop in obj.PropertiesList:
                if obj.getGroupOfProperty(prop) == "ALUAutoMount · OUTPUT":
                    self.assertIn("ReadOnly", obj.getEditorMode(prop))
                    self.assertIn(27, obj.getPropertyStatus(prop))  # Native Prop_Output.
        generation = ctrl.Arg.Generation
        ctrl.ErrorMsg = "display only"
        self.doc.recompute()
        self.assertEqual(ctrl.Arg.Generation, generation)
        self.clean()

    def test_no_work_on_idle_recompute_or_forced_touch(self):
        ctrl = self.side()
        stamps = [(f.Shape.hashCode(), f.ProcessData) for f in ctrl.Arg.DeleteListener]
        with patch.object(am, "mounting_plans", wraps=am.mounting_plans) as plan:
            with patch.object(am.ALUAutoMount, "compute", wraps=am.ALUAutoMount.compute) as compute:
                for obj in [ctrl, ctrl.Arg]+list(ctrl.Arg.DeleteListener):
                    obj.touch()
                self.doc.recompute()
                self.doc.recompute()
                plan.assert_not_called()
                compute.assert_not_called()
        self.assertEqual(stamps, [(f.Shape.hashCode(), f.ProcessData) for f in ctrl.Arg.DeleteListener])
        self.clean()

    def test_tip_rollback_disables_joints_and_restores(self):
        ctrl = self.side()
        feature = self.bodies[0].Tip
        self.bodies[0].Tip = feature.BaseFeature
        self.doc.recompute()
        self.assertTrue(all(j.Suppressed for j in ctrl.Listener))
        self.assertFalse(ctrl.suppress)
        self.bodies[0].Tip = feature
        self.doc.recompute()
        self.solved(ctrl); self.clean()

    def test_existing_hardware_reused_and_cannot_fill_two_slots(self):
        bolt = am.create_mount_body("framelab/TBolt_M6x16", parent=self.assembly)
        nut = am.create_mount_body("framelab/Nut_M6", parent=self.assembly)
        ctrl = am.add_alu_auto_mount(self.bodies, "framelab/TPlate_P6", fasteners={"Slot1": (bolt, nut)})
        self.assertEqual(ctrl.Listener[1].Reference2[0], bolt)
        self.assertEqual(ctrl.Listener[2].Reference2[0], nut)
        before = len(self.doc.Objects)
        with self.assertRaisesRegex(ValueError, "already"):
            am.update_alu_auto_mount(ctrl, fasteners={"Slot1": (bolt, nut), "Slot2": (bolt, nut)})
        self.assertEqual(before, len(self.doc.Objects))
        self.solved(ctrl); self.clean()

    def test_invalid_selection_and_hardware_roll_back(self):
        before = len(self.doc.Objects)
        with self.assertRaises(ValueError):
            am.add_alu_auto_mount(self.bodies, "framelab/TPlate_P6", fasteners={"Slot1": ("framelab/Bolt_M6x45", "framelab/Nut_M6")})
        self.assertEqual(before, len(self.doc.Objects))
        with self.assertRaises(ValueError):
            am.add_alu_auto_mount(list(reversed(self.bodies)))
        self.assertEqual(before, len(self.doc.Objects))
        self.clean()

    def test_actual_slot_interference_rejects_a_head_that_fits_nominal_envelope(self):
        bolt = am.create_mount_body("framelab/TBolt_M6x16", parent=self.assembly)
        nut = am.create_mount_body("framelab/Nut_M6", parent=self.assembly)
        asset = bolt.Tip.Asset
        metadata = json.loads(asset.MountData)
        metadata["head_height"] = 3
        asset.MountData = json.dumps(metadata)
        asset.Shape = Part.makeBox(10, 10, 3, App.Vector(-5, -5, -3)).fuse(Part.makeCylinder(3, 16))
        self.doc.recompute()
        before = len(self.doc.Objects)
        with self.assertRaisesRegex(ValueError, "intersects profile material"):
            am.add_alu_auto_mount(self.bodies, "framelab/TPlate_P6", fasteners={"Slot1": (bolt, nut)})
        self.assertEqual(before, len(self.doc.Objects))
        self.clean()

    def test_position_edit_preserves_outputs_and_bodies(self):
        ctrl = self.side()
        members = list(ctrl.Arg.DeleteListener)
        hardware = json.loads(ctrl.Arg.Config)["bindings"]
        am.update_alu_auto_mount(ctrl, position="Side-")
        self.assertEqual(members, list(ctrl.Arg.DeleteListener))
        self.assertEqual(hardware, json.loads(ctrl.Arg.Config)["bindings"])
        self.assertGreater(ctrl.Arg.Connector.getParentGeoFeatureGroup().getGlobalPlacement().Base.y, 0)
        self.solved(ctrl); self.clean()

    def test_deletion_and_undo_restore_native_dependencies(self):
        ctrl = self.side()
        feature = ctrl.Arg.DeleteListener[1]
        name = feature.Name
        self.doc.openTransaction("Delete mounting output")
        self.doc.removeObject(name)
        self.doc.recompute()
        finish_transaction(self.doc)
        self.assertIn("deleted", ctrl.Arg.ErrorMsg)
        self.assertTrue(ctrl.Arg.DeleteListener[0].ErrorMsg)
        self.doc.undo()
        self.doc.recompute()
        self.assertEqual(ctrl.Arg.ErrorMsg, "")
        self.assertIsNotNone(self.doc.getObject(name))
        self.clean()

    def test_deleted_joint_suppresses_and_apply_repairs(self):
        ctrl = self.direct()
        self.doc.removeObject(ctrl.Listener[0].Name)
        self.doc.recompute()
        self.assertTrue(ctrl.suppress)
        am.update_alu_auto_mount(ctrl)
        self.assertEqual(len(ctrl.Listener), 1)
        self.solved(ctrl); self.clean()

    def test_save_reopen_then_edit_joint_and_rearm(self):
        side, direct = self.side(), self.direct()
        names = side.Name, direct.Name
        path = ROOT/"alu_auto_mount_roundtrip.FCStd"
        self.doc.saveAs(str(path))
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(str(path))
        self.assembly = self.doc.Assembly
        self.doc.recompute()
        side, direct = [self.doc.getObject(n) for n in names]
        self.solved(side); self.solved(direct)
        side.Listener[1].Offset1.Base.y += 1
        self.assertTrue(side.suppress)
        am.update_alu_auto_mount(side)
        self.solved(side); self.clean()

    def test_new_panel_slots_and_cancel_roll_back_imports(self):
        before = len(self.doc.Objects)
        panel = MountPanel(bodies=self.bodies)
        panel.connector.addItem("TPlate", "new:framelab/TPlate_P6")
        panel.connector.setCurrentIndex(panel.connector.count()-1)
        self.assertTrue(panel.refresh(), panel.message.text())
        self.assertEqual(set(panel.rows), {"Slot1", "Slot2", "Slot3"})
        self.assertIsInstance(panel.getStandardButtons(), int)
        self.assertTrue(panel.reject())
        self.assertEqual(before, len(self.doc.Objects))
        self.clean()

    def test_edit_panel_reuses_bodies_and_applies_position(self):
        ctrl = self.side()
        before = len(self.doc.Objects)
        panel = MountPanel(ctrl)
        panel.position.setCurrentText("Side-")
        self.assertTrue(panel.accept(), panel.message.text())
        self.assertEqual(json.loads(ctrl.Arg.Config)["position"], "Side-")
        self.assertEqual(before, len(self.doc.Objects))
        self.solved(ctrl); self.clean()

    def test_changed_input_geometry_invalidates_plan_with_explicit_error(self):
        ctrl = self.direct()
        self.bodies[0].Group[0].XYOffset.y += 4
        self.doc.recompute()
        self.assertTrue(ctrl.Arg.ErrorMsg)
        self.assertTrue(all(f.ErrorMsg for f in ctrl.Arg.DeleteListener))
        self.bodies[0].Group[0].XYOffset.y -= 4
        self.doc.recompute()
        self.assertEqual(ctrl.Arg.ErrorMsg, "")
        self.assertEqual(ctrl.ErrorMsg, "")
        self.clean()

    def test_controller_deletion_and_undo_publish_and_restore_errors(self):
        ctrl = self.direct()
        arg = ctrl.Arg
        self.doc.openTransaction("Delete controller")
        self.doc.removeObject(ctrl.Name)
        self.doc.recompute()
        finish_transaction(self.doc)
        self.assertIn("controller", arg.ErrorMsg)
        self.assertTrue(all(f.ErrorMsg for f in arg.DeleteListener))
        self.doc.undo()
        self.doc.recompute()
        self.assertEqual(arg.ErrorMsg, "")
        self.clean()

    def test_machining_edit_changes_hole_and_invalid_values_roll_back(self):
        ctrl = self.direct()
        feature = ctrl.Arg.DeleteListener[0]
        volume = feature.Shape.Volume
        am.update_alu_auto_mount(ctrl, clearance=7)
        self.assertLess(feature.Shape.Volume, volume)
        before = feature.Shape.Volume
        with self.assertRaises(ValueError):
            am.update_alu_auto_mount(ctrl, tap_depth=1000)
        self.assertAlmostEqual(feature.Shape.Volume, before, places=5)
        self.assertFalse(ctrl.suppress)
        self.solved(ctrl); self.clean()

    def test_editor_can_switch_between_plate_and_end_tapping(self):
        ctrl = self.side()
        profiles = list(ctrl.Arg.DeleteListener[:2])
        am.update_alu_auto_mount(ctrl, connector=None, position="End:centre_bore",
                                 fasteners={"BoltX": ("framelab/Bolt_M6x45",)})
        self.assertEqual(profiles, list(ctrl.Arg.DeleteListener))
        self.assertIsNone(ctrl.Arg.Connector)
        self.solved(ctrl)
        am.update_alu_auto_mount(ctrl, connector="framelab/TPlate_P6", position="Side+", fasteners=SIDE)
        self.assertEqual(profiles, list(ctrl.Arg.DeleteListener[:2]))
        self.assertEqual(len(ctrl.Arg.DeleteListener), 3)
        self.solved(ctrl); self.clean()

    def test_new_panel_can_install_and_accept_slot_hardware(self):
        panel = MountPanel(bodies=self.bodies)
        self.assertTrue(panel.refresh(), panel.message.text())
        combo = panel.rows["BoltX"][0]
        combo.setCurrentIndex(combo.findData("new:framelab/Bolt_M6x45"))
        self.assertTrue(panel.accept(), panel.message.text())
        self.assertEqual(len(panel.ctrl.Listener), 1)
        self.solved(panel.ctrl); self.clean()
