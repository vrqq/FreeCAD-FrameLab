"""Universal vendor geometry, slot, native-fastener and FEM contract checks."""

import json
from pathlib import Path
import unittest

import FreeCAD as App

from freecad.framelab.core.profil import _config
from freecad.framelab.core.transaction import finish_transaction


ROOT = Path(__file__).resolve().parents[1]


class UniversalVendorTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.doc = App.newDocument("UniversalVendorTest")
        self.config = _config("universal")

    def tearDown(self):
        finish_transaction(self.doc, abort=True)
        App.closeDocument(self.doc.Name)
        if self.previous and self.previous.Name in App.listDocuments():
            App.setActiveDocument(self.previous.Name)

    def test_catalogue_has_every_requested_asset_and_preview(self):
        self.assertEqual(len(self.config.PROFILE_SPECS), 14)
        self.assertEqual(len(self.config.CONNECTOR_SPECS), 4)
        self.assertEqual(len(self.config.FASTENER_SPECS), 6)
        self.assertEqual(sum(k.startswith("END_CAP_") for k in self.config.FRAMELAB_ASSETS), 14)
        self.assertEqual(len(self.config.BASE_PLATE_SPECS), 3)
        self.assertEqual(len(self.config.FRAMELAB_ASSETS), 41)
        for key, data in self.config.FRAMELAB_ASSETS.items():
            preview = ROOT / "vendor/universal" / data["preview"]
            self.assertTrue(preview.is_file(), (key, preview))
            self.assertGreater(preview.stat().st_size, 1000)

    def test_profiles_are_open_full_slot_faces_with_complete_fem_data(self):
        for key, spec in self.config.PROFILE_SPECS.items():
            with self.subTest(key=key):
                obj = self.config.create_asset(self.doc, key)
                self.assertEqual(obj.Shape.ShapeType, "Face")
                self.assertTrue(obj.Shape.isValid())
                self.assertAlmostEqual(obj.Shape.BoundBox.XLength, spec["width"], places=6)
                self.assertAlmostEqual(obj.Shape.BoundBox.YLength, spec["height"], places=6)
                slots = json.loads(obj.Slots)
                expected = 2 if spec["curved"] else 2 * (
                    round(spec["width"] / spec["module"]) +
                    round(spec["height"] / spec["module"]))
                self.assertEqual(len(slots["items"]), expected)
                self.assertTrue(slots["full_slots"])
                self.assertEqual(slots["skipped_slots"], 0)
                self.assertTrue(all(item["usable"] and item["continuous"] for item in slots["items"]))
                self.assertEqual([item["id"] for item in slots["items"]],
                                 ["slot_" + self.config._slot_label(i) for i in range(expected)])
                points = json.loads(obj.AlignmentPoints)
                centers = [name for name in points if name.startswith("center")]
                expected_centers = 1 if spec["curved"] else round(spec["width"] / spec["module"]) * round(spec["height"] / spec["module"])
                self.assertEqual(centers, [f"center{i}" for i in range(expected_centers)])
                for name in ("Ixx", "Iyy", "Ix", "Iy", "YoungsModulus", "ElasticModules",
                             "PoissonRatio", "Density", "ShearModulus", "TorsionalConstant"):
                    self.assertIn(name, obj.PropertiesList)
                self.assertAlmostEqual(obj.YoungsModulus.getValueAs("MPa").Value, 69000)
                self.assertAlmostEqual(obj.PoissonRatio, 0.33)
                self.assertAlmostEqual(obj.Density.getValueAs("kg/m^3").Value, 2700)

    def test_2040_alignment_ids_follow_bosch_perimeter_semantics(self):
        obj = self.config.create_asset(self.doc, "ALU_20x40")
        expected = {
            "middle": [0.0, 0.0, 0.0],
            "center0": [0.0, 10.0, 0.0],
            "center1": [0.0, -10.0, 0.0],
            "slot_A": [0.0, 20.0, 0.0],
            "slot_B": [10.0, 10.0, 0.0],
            "slot_C": [10.0, -10.0, 0.0],
            "slot_D": [0.0, -20.0, 0.0],
            "slot_E": [-10.0, -10.0, 0.0],
            "slot_F": [-10.0, 10.0, 0.0],
            "cornerAB": [10.0, 20.0, 0.0],
            "midBC": [10.0, 0.0, 0.0],
            "cornerCD": [10.0, -20.0, 0.0],
            "cornerDE": [-10.0, -20.0, 0.0],
            "midEF": [-10.0, 0.0, 0.0],
            "cornerFA": [-10.0, 20.0, 0.0],
        }
        self.assertEqual(json.loads(obj.AlignmentPoints), expected)
        obj.AssetVersion = "2026.12"
        obj.AlignmentPoints = json.dumps({"slot_01": [0, 20, 0]})
        self.config.upgrade_asset_metadata(obj)
        self.assertEqual(obj.AssetVersion, self.config.VERSION)
        self.assertEqual(json.loads(obj.AlignmentPoints), expected)

    def test_hardware_assets_are_valid_solids(self):
        keys = set(self.config.FRAMELAB_ASSETS) - set(self.config.PROFILE_SPECS)
        for key in keys:
            with self.subTest(key=key):
                obj = self.config.create_asset(self.doc, key)
                self.assertTrue(obj.Shape.isValid())
                self.assertTrue(obj.Shape.Solids)
                self.assertGreater(obj.Shape.Volume, 0)
                for name in ("YoungsModulus", "PoissonRatio", "Density", "MaterialSource"):
                    self.assertIn(name, obj.PropertiesList)

    def test_native_fastener_types_and_slot_compatibility(self):
        for key, spec in self.config.FASTENER_SPECS.items():
            with self.subTest(key=key):
                obj = self.config.create_asset(self.doc, key)
                self.assertEqual(str(obj.Type), spec["type"])
                self.assertEqual(str(obj.Diameter), spec["diameter"])
                self.assertEqual(json.loads(obj.MountData)["compatible_slot_width_mm"], spec["slot_width"])
                self.assertEqual(obj.GeometryStatus, "native_FreeCAD_Fasteners")


if __name__ == "__main__":
    unittest.main()
