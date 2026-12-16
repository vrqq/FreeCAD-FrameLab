"""FRAMEpro import, real Bosch geometry and ALUAutoMount integration."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import FreeCAD as App
import FreeCADGui as Gui
import Part

from freecad.framelab.core.vendor import asset_catalogue, link_vendor_asset, resolve_asset
from freecad.framelab.core.profil import _config
from freecad.framelab.core.mount_geometry import mounting_plans
from freecad.framelab.core.transaction import finish_transaction
from freecad.framelab.dev.spike_ALUAutoMount import create_fixture
from freecad.framelab.post_feature import alu_auto_mount as am
from freecad.framelab.gui.mount_panel import MountPanel

ROOT = Path(__file__).resolve().parents[1]
PAIR = {key: ("bosch/example-m4x8", "bosch/3842523135") for key in ("leg_y", "leg_z")}


class BoschMountTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.doc, self.assembly, self.bodies = create_fixture("BoschMountTest", profil_id="bosch/3842993694")
        self.profile = self.bodies[0].Group[0].Profil

    def tearDown(self):
        if Gui.Control.activeDialog():
            Gui.Control.closeDialog()
        finish_transaction(self.doc, abort=True)
        App.closeDocument(self.doc.Name)
        if self.previous and self.previous.Name in App.listDocuments():
            App.setActiveDocument(self.previous.Name)

    def mount(self):
        return am.add_alu_auto_mount(self.bodies, "bosch/3842551596", fasteners=PAIR)

    def clean(self):
        self.doc.recompute()
        self.assertEqual([(o.Name, o.State) for o in self.doc.Objects if "Touched" in o.State or "Invalid" in o.State], [])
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

    def test_xml_catalogue_is_lazy_preserves_occurrences_and_model_variants(self):
        config = _config("bosch_framepro")
        self.assertEqual(len(config.RECORDS), 1251)
        self.assertEqual(len({r["node"].get("ID") for r in config.RECORDS if r["node"].get("ID")}), 1126)
        self.assertGreater(len(config.FRAMELAB_ASSETS), 1126)
        count = len(self.doc.Objects)
        with patch.object(Part, "read", side_effect=AssertionError("Catalogue loaded STEP")):
            records = asset_catalogue(refresh=True)
            self.assertGreater(len(records), 1100)
        self.assertEqual(count, len(self.doc.Objects))
        for key, data in config.FRAMELAB_ASSETS.items():
            if "__" in key:
                article, suffix = key.split("__", 1)
                self.assertEqual(Path(data["source_model"]).stem[len(article):].strip("_-"), suffix)
                self.assertTrue(data["source_model"].startswith("highDetail/"))

    def test_all_available_bosch_sections_import_with_xml_slots(self):
        sections = [a for a in asset_catalogue() if a.path.startswith("bosch/") and a.kind == "profil" and a.available]
        self.assertEqual(len(sections), 107)
        for asset in sections:
            with self.subTest(asset=asset.path):
                obj = link_vendor_asset(asset.path, self.doc, recompute=False)
                self.assertTrue(obj.Shape.isValid())
                self.assertEqual(obj.Shape.ShapeType, "Face")
                self.assertEqual(obj.MaterialCategory, "Aluminum")
                self.assertIn("items", json.loads(obj.Slots))
        self.clean()

    def test_rejected_source_sections_are_unavailable_without_document_side_effects(self):
        before = len(self.doc.Objects)
        for key in ("3842993753", "3842993767"):
            self.assertFalse(resolve_asset("bosch/"+key).available)
            with self.assertRaisesRegex(ValueError, "wires must be closed"):
                link_vendor_asset("bosch/"+key, self.doc)
        self.assertEqual(before, len(self.doc.Objects))

    def test_generic_t_connector_keeps_every_source_solid(self):
        key = "3842532195"
        source = Part.read(str(ROOT/"vendor/bosch_framepro/Components/highDetail"/(key+".stp")))
        obj = link_vendor_asset("bosch/"+key, self.doc)
        self.assertEqual(len(obj.Shape.Solids), len(source.Solids))
        self.assertAlmostEqual(obj.Shape.Volume, source.Volume, places=4)
        with self.assertRaisesRegex(ValueError, "not been measured"):
            mounting_plans(self.bodies, obj)

    def test_real_bracket_nuts_and_explicit_screws_fit_and_solve(self):
        ctrl = self.mount()
        self.assertEqual(len(ctrl.Listener), 5)
        connector = ctrl.Arg.Connector.getParentGeoFeatureGroup()
        shape = connector.Tip.Shape.transformed(connector.getGlobalPlacement().toMatrix(), True)
        for body in self.bodies:
            stock = body.Tip.Shape.transformed(body.getGlobalPlacement().toMatrix(), True)
            self.assertLess(shape.common(stock).Volume, 1e-6)
        for slot in json.loads(ctrl.Arg.Plan)["slots"]:
            profile = self.doc.getObject(slot["target"]).getParentGeoFeatureGroup()
            stock = profile.Tip.Shape.transformed(profile.getGlobalPlacement().toMatrix(), True)
            for name in json.loads(ctrl.Arg.Config)["bindings"][slot["id"]]:
                body = self.doc.getObject(name)
                tool = body.Tip.Shape.transformed(body.getGlobalPlacement().toMatrix(), True)
                self.assertLess(tool.common(stock).Volume, 1e-6)
                self.assertLess(tool.common(shape).Volume, 1e-6)
        self.solved(ctrl); self.clean()

    def test_long_screw_hits_actual_slot_floor_and_rolls_back(self):
        before = len(self.doc.Objects)
        pairs = {k: ("bosch/example-m4x10", "bosch/3842523135") for k in PAIR}
        with self.assertRaisesRegex(ValueError, "intersects profile"):
            am.add_alu_auto_mount(self.bodies, "bosch/3842551596", fasteners=pairs)
        self.assertEqual(before, len(self.doc.Objects))
        self.clean()

    def test_incompatible_n10_bracket_does_not_fit_n6_profiles(self):
        before = len(self.doc.Objects)
        with self.assertRaisesRegex(ValueError, "No bracket corner"):
            am.add_alu_auto_mount(self.bodies, "bosch/3842551603")
        self.assertEqual(before, len(self.doc.Objects))
        self.clean()

    def test_right_corner_edit_panel_and_hardware_identity(self):
        ctrl = self.mount()
        bindings = json.loads(ctrl.Arg.Config)["bindings"]
        panel = MountPanel(ctrl)
        self.assertEqual(set(panel.rows), set(PAIR))
        panel.position.setCurrentText("CornerRight")
        self.assertTrue(panel.accept(), panel.message.text())
        self.assertEqual(bindings, json.loads(ctrl.Arg.Config)["bindings"])
        self.assertGreater(ctrl.Arg.Connector.getParentGeoFeatureGroup().Placement.Base.x, 0)
        self.solved(ctrl); self.clean()

    def test_joint_edit_suppresses_then_rearms_bosch_mount(self):
        ctrl = self.mount()
        ctrl.Listener[1].Offset1.Base.x += 1
        self.assertTrue(ctrl.suppress)
        self.doc.recompute()
        self.assertTrue(all(j.Suppressed for j in ctrl.Listener))
        am.update_alu_auto_mount(ctrl)
        self.solved(ctrl); self.clean()

    def test_bosch_bracket_and_end_tap_coexist_and_reopen(self):
        ctrl = self.mount()
        direct = am.add_alu_auto_mount(self.bodies, fasteners={"BoltX": ("framelab/Bolt_M6x45",)})
        self.assertEqual(json.loads(direct.Arg.Plan)["slots"][0]["thread"], "M6")
        self.solved(ctrl); self.solved(direct)
        names = ctrl.Name, direct.Name
        filename = ROOT/"freecad/framelab/dev/temp/BoschAutoMount_roundtrip.FCStd"
        self.doc.saveAs(str(filename))
        App.closeDocument(self.doc.Name)
        with patch.object(Part, "read", side_effect=AssertionError("Reopen reread source STEP")):
            self.doc = App.openDocument(str(filename))
            self.assembly = self.doc.Assembly
            self.doc.recompute()
        for name in names:
            self.solved(self.doc.getObject(name))
        self.clean()

    def test_idle_and_forced_touch_reuse_geometry(self):
        ctrl = self.mount()
        shapes = [f.Shape.hashCode() for f in ctrl.Arg.DeleteListener]
        with patch.object(am, "mounting_plans", side_effect=AssertionError("Repeated plan")):
            for obj in [ctrl, ctrl.Arg]+list(ctrl.Arg.DeleteListener):
                obj.touch()
            self.doc.recompute()
            self.doc.recompute()
        self.assertEqual(shapes, [f.Shape.hashCode() for f in ctrl.Arg.DeleteListener])
        self.clean()
