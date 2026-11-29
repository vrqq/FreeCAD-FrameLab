"""QuickMatch organization and complete Bosch captive-connector assemblies."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import FreeCAD as App
import FreeCADGui as Gui

from freecad.framelab.core.vendor import link_vendor_asset, resolve_asset
from freecad.framelab.core.mount_geometry import mounting_plans, connector_shape, pose
from freecad.framelab.core.transaction import finish_transaction
from freecad.framelab.dev.spike_ALUAutoMount import create_fixture
from freecad.framelab.post_feature import alu_auto_mount as am
from freecad.framelab.gui.mount_panel import MountPanel

ROOT = Path(__file__).resolve().parents[1]
PROFILES = {6: "bosch/3842993694", 8: "bosch/3842993703", 10: "bosch/3842993724"}
QUICK = {
    "3842537013": (6, 6), "3842535458": (10, 10), "3842535459": (8, 8),
    "3842535464": (10, 8), "3842541412": (10, 10), "3842548934": (8, 8),
    "3842548935": (10, 8), "3842548936": (10, 10), "3842535465": (8, 8),
    "3842548937": (8, 8), "3842535466": (10, 10), "3842541410": (10, 10),
    "3842548938": (10, 10),
}


class QuickMatchConnectorTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.doc = None
        self.fixture()

    def fixture(self, bar=6, stem=6):
        if self.doc:
            App.closeDocument(self.doc.Name)
        self.doc, self.assembly, self.bodies = create_fixture("QuickMatchConnectors",
            profil_id=PROFILES[bar], stem_profil_id=PROFILES[stem])

    def tearDown(self):
        if Gui.Control.activeDialog():
            Gui.Control.closeDialog()
        finish_transaction(self.doc, abort=True)
        App.closeDocument(self.doc.Name)
        if self.previous and self.previous.Name in App.listDocuments():
            App.setActiveDocument(self.previous.Name)

    def mount(self, key, **kw):
        return am.add_alu_auto_mount(self.bodies, "bosch/"+key, **kw)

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

    def fits(self, ctrl):
        plan = json.loads(ctrl.Arg.Plan)
        solid = connector_shape(ctrl.Arg.Connector.Shape, plan, rigid=True).transformed(
            pose(plan["connector_pose"]).toMatrix(), True)
        for feature in ctrl.Arg.DeleteListener:
            self.assertEqual(feature.ErrorMsg, "")
            if feature.Role == "Profile":
                stock = feature.Shape.transformed(feature.getParentGeoFeatureGroup().getGlobalPlacement().toMatrix(), True)
                self.assertLess(solid.common(stock).Volume, 1e-6)

    def test_controller_is_in_named_group_and_generated_joints_use_profile_labels(self):
        first = self.mount("3842523511")
        second = self.mount("3842535575")
        self.assertEqual(first.MountGroup.Label, "ALU1_ALU2_MatchGroup01")
        self.assertEqual(second.MountGroup.Label, "ALU1_ALU2_MatchGroup02")
        for ctrl in (first, second):
            self.assertIn(ctrl, ctrl.MountGroup.Group)
            self.assertEqual(ctrl.getParentGroup(), ctrl.MountGroup)
            for joint in ctrl.Listener:
                self.assertRegex(joint.Label, r"^ALU1_ALU2_Fixed\d{3}$")
                self.assertEqual(joint.getParentGroup(), self.doc.Joints)
        labels = [j.Label for c in (first, second) for j in c.Listener]
        self.assertEqual(len(labels), len(set(labels)))
        self.assertEqual(labels[:2], ["ALU1_ALU2_Fixed001", "ALU1_ALU2_Fixed002"])
        self.clean()

    def test_vendor_reference_labels_include_canonical_id_and_catalogue_label(self):
        for key in ("bosch/3842993694", "bosch/3842535571", "bosch/3842523511", "bosch/3842537013"):
            asset = link_vendor_asset(key, self.doc)
            self.assertEqual(asset.Label, key+" ("+resolve_asset(key).label+")")
        self.assertEqual(self.doc.getObjectsByLabel(
            "bosch/3842535571 (INNER GUSSETS R · 3842535571)")[0].AssetPath, "bosch/3842535571")

    def test_unicode_profile_labels_and_user_renamed_group_are_preserved(self):
        self.bodies[0].Label, self.bodies[1].Label = "横梁 A", "立柱 B"
        ctrl = self.mount("3842523511")
        self.assertEqual(ctrl.MountGroup.Label, "横梁 A_立柱 B_MatchGroup01")
        self.assertTrue(all(j.Label.startswith("横梁 A_立柱 B_Fixed") for j in ctrl.Listener))
        ctrl.MountGroup.Label = "My connection"
        self.bodies[0].Label = "Crossbar"
        am.update_alu_auto_mount(ctrl)
        self.assertEqual(ctrl.MountGroup.Label, "My connection")
        self.assertTrue(all(j.Label.startswith("Crossbar_立柱 B_Fixed") for j in ctrl.Listener))
        self.clean()

    def test_default_group_follows_profile_label_change_on_apply(self):
        ctrl = self.mount("3842523511")
        self.bodies[0].Label = "Horizontal"
        am.update_alu_auto_mount(ctrl)
        self.assertEqual(ctrl.MountGroup.Label, "Horizontal_ALU2_MatchGroup01")
        self.clean()

    def test_bracket_20_20_contains_its_fasteners_and_no_duplicate_hardware(self):
        ctrl = self.mount("3842523511")
        self.assertEqual(len(ctrl.Listener), 2)
        self.assertEqual(json.loads(ctrl.Arg.Config)["bindings"], {})
        self.assertEqual(len([o for o in self.doc.Objects if o.isDerivedFrom("PartDesign::Body")]), 3)
        self.assertAlmostEqual(ctrl.Arg.Connector.Shape.Volume,
                               ctrl.Arg.Connector.getParentGeoFeatureGroup().Tip.Shape.Volume, places=6)
        self.solved(ctrl); self.fits(ctrl); self.clean()

    def test_inner_r_validates_n6_n8_n10_and_mixed_leg_orientation(self):
        for key, bar, stem in (("3842535575", 6, 6), ("3842535577", 8, 8),
                               ("3842535576", 10, 8), ("3842535571", 10, 10)):
            with self.subTest(part=key):
                self.fixture(bar, stem)
                ctrl = self.mount(key)
                self.assertEqual(len(ctrl.Listener), 2)
                if key in ("3842535576", "3842535571"):
                    self.assertIn("LegsSwapped", json.loads(ctrl.Arg.Config)["position"])
                plans = mounting_plans(ctrl.Arg.Inputs, ctrl.Arg.Connector)
                opposite = next(p for p in plans if p.startswith("CornerRight"))
                am.update_alu_auto_mount(ctrl, position=opposite)
                self.solved(ctrl); self.fits(ctrl); self.clean()

    def test_mixed_r_source_interference_is_rejected_without_invented_cuts(self):
        self.fixture(6, 8)
        before = len(self.doc.Objects)
        with self.assertRaisesRegex(ValueError, "No collision-free"):
            self.mount("3842535573")
        self.assertEqual(len(self.doc.Objects), before)
        self.assertTrue(all(body.Tip.FeatureType == "Init" for body in self.bodies))
        self.clean()

    def test_all_thirteen_quick_connector_articles_retain_solids_and_machine_stem(self):
        for key, sizes in QUICK.items():
            with self.subTest(part=key):
                self.fixture(*sizes)
                ctrl = self.mount(key)
                init = ctrl.Arg.Connector
                output = init.getParentGeoFeatureGroup().Tip
                self.assertEqual(len(output.Shape.Solids), len(init.Shape.Solids))
                self.assertEqual(json.loads(ctrl.Arg.Plan)["subtype"], "quick_connector")
                for feature in ctrl.Arg.DeleteListener:
                    if feature.Role == "Profile" and feature.BaseFeature == ctrl.Arg.Inputs[1]:
                        self.assertLess(feature.Shape.Volume, feature.BaseFeature.Shape.Volume)
                        op = json.loads(feature.ProcessData)["operations"][-1]["machining"][0]
                        self.assertIn(op["type"], ("BlindHole", "ThroughHole"))
                        self.assertIn(op["source_rule"], ("DB8", "DB11", "DB17", "D9.8", "D17"))
                self.solved(ctrl); self.fits(ctrl); self.clean()

    def test_n6_quick_connector_both_bore_orientations_and_both_entry_sides(self):
        ctrl = self.mount("3842537013")
        plans = mounting_plans(ctrl.Arg.Inputs, ctrl.Arg.Connector)
        self.assertEqual(len(plans), 4)
        for position in plans:
            with self.subTest(position=position):
                am.update_alu_auto_mount(ctrl, position=position)
                self.assertEqual(json.loads(ctrl.Arg.Plan)["machining"][0]["depth"], 18.5)
                self.solved(ctrl); self.fits(ctrl); self.clean()

    def test_d9_8_uses_xml_pitch_and_moves_only_sleeve_and_screw(self):
        for key in ("3842541412", "3842541410"):
            with self.subTest(part=key):
                self.fixture(10, 10)
                ctrl = self.mount(key)
                plan = json.loads(ctrl.Arg.Plan)
                self.assertEqual(plan["machining"][0]["distance_from_end"], 20)
                self.assertEqual(plan["component_offsets"], {"0": [2.5, 0, 0], "2": [2.5, 0, 0]})
                init = ctrl.Arg.Connector
                result = init.getParentGeoFeatureGroup().Tip
                before, after = init.Shape.Solids, result.Shape.Solids
                for i in (0, 2):
                    self.assertAlmostEqual(after[i].CenterOfMass.x-before[i].CenterOfMass.x, 2.5, places=6)
                for i in (1, 3):
                    self.assertLess((after[i].CenterOfMass-before[i].CenterOfMass).Length, 1e-6)
                self.solved(ctrl); self.fits(ctrl); self.clean()

    def test_panel_displays_integral_fastening_and_source_machining(self):
        ctrl = self.mount("3842537013")
        panel = MountPanel(ctrl)
        self.assertTrue(panel.plans)
        self.assertTrue(all(not choices for choices in panel.rows.values()))
        self.assertIn("DB8", panel.details.text())
        panel.position.setCurrentText("centre_bore_1:90:Back")
        self.assertTrue(panel.accept(), panel.message.text())
        self.solved(ctrl); self.fits(ctrl); self.clean()

    def test_explicit_external_fasteners_are_rejected_for_captive_connector(self):
        before = len(self.doc.Objects)
        with self.assertRaisesRegex(ValueError, "includes its fastening components"):
            self.mount("3842537013", fasteners={"bar": ("bosch/example-m4x8", "bosch/3842523135")})
        self.assertEqual(before, len(self.doc.Objects))
        self.clean()

    def test_suppression_undo_and_save_reopen_preserve_group_and_complete_connector(self):
        ctrl = self.mount("3842537013")
        ctrl.Listener[0].Offset1.Base.x += 1
        self.assertTrue(ctrl.suppress)
        self.doc.recompute()
        self.assertTrue(all(j.Suppressed for j in ctrl.Listener))
        am.update_alu_auto_mount(ctrl)
        feature = ctrl.Arg.DeleteListener[1]
        self.doc.openTransaction("Remove quick machining")
        self.doc.removeObject(feature.Name)
        self.doc.recompute()
        finish_transaction(self.doc)
        self.assertTrue(ctrl.Arg.ErrorMsg)
        self.doc.undo(); self.doc.recompute()
        self.assertEqual(ctrl.Arg.ErrorMsg, "")
        filename = ROOT/"freecad/framelab/dev/temp/QuickMatchConnectors_roundtrip.FCStd"
        name = ctrl.Name
        self.doc.saveAs(str(filename))
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(str(filename))
        self.assembly = self.doc.Assembly
        self.doc.recompute()
        ctrl = self.doc.getObject(name)
        self.assertIn(ctrl, ctrl.MountGroup.Group)
        self.assertEqual(ctrl.MountGroup.Label, "ALU1_ALU2_MatchGroup01")
        self.assertEqual(len(ctrl.Arg.Connector.getParentGeoFeatureGroup().Tip.Shape.Solids), 3)
        self.solved(ctrl); self.fits(ctrl); self.clean()

    def test_idle_and_forced_touch_skip_planning_and_boolean_machining(self):
        ctrl = self.mount("3842537013")
        features = list(ctrl.Arg.DeleteListener)
        hashes = [f.Shape.hashCode() for f in features]
        with patch.object(am, "mounting_plans", side_effect=AssertionError("Repeated planning")):
            for obj in [ctrl, ctrl.Arg]+features:
                obj.touch()
            self.doc.recompute(); self.doc.recompute()
        self.assertEqual(hashes, [f.Shape.hashCode() for f in features])
        self.clean()

    def test_rotated_assembly_keeps_integral_frames_and_machining_in_scope(self):
        self.assembly.Placement = App.Placement(App.Vector(120, -30, 40),
                                                App.Rotation(App.Vector(1, 2, 3), 37))
        self.doc.recompute()
        ctrl = self.mount("3842537013")
        self.assertEqual(json.loads(ctrl.Arg.Plan)["machining"][0]["diameter"], 8)
        self.solved(ctrl); self.fits(ctrl); self.clean()
