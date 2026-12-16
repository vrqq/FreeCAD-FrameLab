"""Focused direct-XML catalogue, alignment and native placement checks."""
import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import FreeCAD as App
import FreeCADGui as Gui
import Part

from freecad.framelab.core.api import create_body
from freecad.framelab.core.profil import _config
from freecad.framelab.core import vendor
from freecad.framelab.core.transaction import finish_transaction
from freecad.framelab.gui.panels import CreateBodyPanel

ROOT = Path(__file__).resolve().parents[1]
TEMP = ROOT/"freecad/framelab/dev/temp"
EXPECTED = dict(middle=[0, 0, 0], center0=[0, 10, 0], center1=[0, -10, 0],
    A=[0, 20, 0], B=[10, 10, 0], C=[10, -10, 0], D=[0, -20, 0], E=[-10, -10, 0], F=[-10, 10, 0],
    cornerAB=[10, 20, 0], midBC=[10, 0, 0], cornerCD=[10, -20, 0],
    cornerDE=[-10, -20, 0], midEF=[-10, 0, 0], cornerFA=[-10, 20, 0])


class BoschAlignmentTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.doc = App.newDocument("BoschXMLTest")
        self.config = _config("bosch_framepro")

    def tearDown(self):
        if Gui.Control.activeDialog():
            Gui.Control.closeDialog()
        finish_transaction(self.doc, abort=True)
        App.closeDocument(self.doc.Name)
        if self.previous and self.previous.Name in App.listDocuments():
            App.setActiveDocument(self.previous.Name)

    def body(self, key="3842993696"):
        profile = self.config.create_asset(self.doc, key)
        path = self.doc.addObject("Part::Feature", "WallPath")
        path.Shape = Part.makeLine(App.Vector(), App.Vector(0, 0, 100))
        body = create_body(path, profile, reference_direction=App.Vector(1, 0, 0))
        return body, profile, path

    def test_all_local_xml_files_are_indexed_without_json_or_geometry_loading(self):
        with patch.object(Path, "read_text", side_effect=AssertionError("Read an old JSON catalogue")), \
             patch.object(Part, "read", side_effect=AssertionError("Catalogue loaded STEP")):
            config = _config("bosch_framepro")
        self.assertEqual(set(config.XML_HASHES), {p.name for p in config.COMPONENT_ROOT.glob("*.xml")})
        expected = sum(n.find("Name") is not None and n.tag != "Language"
                       for p in config.COMPONENT_ROOT.glob("*.xml") for n in ET.parse(p).getroot().iter())
        self.assertEqual(len(config.RECORDS), expected)
        self.assertEqual(expected, 1251)
        profiles = [a for a in config.FRAMELAB_ASSETS.values() if a["kind"] == "profil"]
        self.assertEqual(len(profiles), 109)
        self.assertEqual(sum(a["available"] for a in profiles), 107)
        self.assertIn("Machining.xml", {r["source"] for r in config.RECORDS})
        self.assertIn("Panels.xml", {r["source"] for r in config.RECORDS})
        self.assertIn("InchComponents.xml", {r["source"] for r in config.RECORDS})

    def test_new_xml_file_and_changed_machining_rule_take_effect_directly(self):
        with tempfile.TemporaryDirectory(dir=TEMP) as folder:
            folder = Path(folder)
            shutil.copy(self.config.ROOT/"config.py", folder/"config.py")
            (folder/"Components").mkdir()
            for source in self.config.COMPONENT_ROOT.glob("*.xml"):
                shutil.copy(source, folder/"Components"/source.name)
            machining = folder/"Components/Machining.xml"
            tree = ET.parse(machining)
            rule = next(n for n in tree.getroot().iter() if n.findtext("Name") == "DB8")
            rule.find("Depth").text = "17.25"
            tree.write(machining)
            (folder/"Components/Extra.xml").write_text('<MGE><SNR ID="TestXML"><Name>Extra article</Name></SNR></MGE>')
            spec = importlib.util.spec_from_file_location("bosch_xml_test", folder/"config.py")
            config = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(config)
            self.assertIn("TestXML", config.FRAMELAB_ASSETS)
            self.assertEqual(config.mount_metadata("3842537013")["depth"], 17.25)

    def test_align_ids_are_exact_xml_references_with_coincident_centres_retained(self):
        body, profile, _ = self.body()
        self.assertEqual(json.loads(profile.AlignmentPoints), EXPECTED)
        self.assertEqual(str(body.Tip.AlignID), "middle")
        self.assertEqual(body.Tip.getEnumerationsOfProperty("AlignID"), list(EXPECTED))
        self.assertAlmostEqual(profile.Shape.BoundBox.XLength, 20)
        self.assertAlmostEqual(profile.Shape.BoundBox.YLength, 40)
        self.assertEqual(json.loads(profile.TappingPoints)[0]["position_mm"], EXPECTED["center0"][:2])
        square = self.config.create_asset(self.doc, "3842993694")
        points = json.loads(square.AlignmentPoints)
        self.assertEqual(points["middle"], points["center0"])
        self.assertIn("center0", points)
        self.assertNotIn("center", points)
        self.assertFalse(any(k.startswith(("middleX", "middleY")) for k in points))

    def test_fem_section_values_are_direct_and_unit_normalized(self):
        metric = self.config.FRAMELAB_ASSETS["3842993696"]["mechanics"]
        self.assertEqual(metric["area_mm2"], 290)
        self.assertEqual(metric["Ix_mm4"], 46000)
        self.assertEqual(metric["Iy_mm4"], 12000)
        self.assertEqual(metric["density_kg_m3"], 2700)
        profile = self.config.create_asset(self.doc, "3842993696")
        self.assertAlmostEqual(profile.Ix.Value, 46000)
        self.assertAlmostEqual(profile.Iy.Value, 12000)
        self.assertAlmostEqual(profile.Density.getValueAs("kg/m^3").Value, 2700)
        imperial = self.config.FRAMELAB_ASSETS["980992456"]["mechanics"]
        self.assertAlmostEqual(imperial["area_mm2"], .4239 * 25.4 ** 2)
        self.assertAlmostEqual(imperial["Ix_mm4"], .0468 * 25.4 ** 4)
        self.assertAlmostEqual(imperial["linear_density_kg_m"], .4962 * 1.48816394357)

    def test_l_profile_uses_only_xml_module_centres_and_named_inner_slots(self):
        profile = self.config.create_asset(self.doc, "3842993757")
        points = json.loads(profile.AlignmentPoints)
        self.assertEqual([k for k in points if k.startswith("center")], ["center"+str(i) for i in range(5)])
        self.assertEqual(points["center0"], [-40, 40, 0])
        self.assertEqual(points["E"], [-20, 40, 0])
        self.assertEqual(points["L"], [-40, -60, 0])
        angle = self.config.create_asset(self.doc, "3842993708")
        self.assertEqual(list(json.loads(angle.AlignmentPoints)),
                         ["middle", "center0", "middleXMin", "middleXMax", "middleYMin", "middleYMax"])

    def test_envelope_midpoints_follow_actual_geometry_without_slots_or_centres(self):
        shape = Part.Face(Part.makePolygon([App.Vector(x, y, 0) for x, y in
                                           ((5, -30), (25, -30), (25, 10), (5, 10), (5, -30))]))
        node = ET.fromstring('<Profile><xDim>999</xDim><yDim>999</yDim></Profile>')
        record = dict(node=node, length_scale=1.0)
        self.assertEqual(self.config.profile_alignment_points(shape, record), dict(
            middle=[15, -10, 0], middleXMin=[5, -10, 0], middleXMax=[25, -10, 0],
            middleYMin=[15, -30, 0], middleYMax=[15, 10, 0]))
        # Tiny geometry noise must not turn a coincident XML centre into a miss.
        ET.SubElement(node, "CenterLines").append(ET.fromstring(
            '<CenterLine><xPos>15.0000001</xPos><yPos>-10</yPos></CenterLine>'))
        self.assertEqual(list(self.config.profile_alignment_points(shape, record)),
                         ["middle", "center0", "middleXMin", "middleXMax", "middleYMin", "middleYMax"])

    def test_reusing_embedded_vendor_profile_refreshes_saved_alignment_points(self):
        vendor.asset_catalogue(refresh=True)
        profile = vendor.link_vendor_asset('bosch/3842993696', self.doc)
        body, _, _ = self.body()
        body.Tip.Profil = profile
        profile.AlignmentPoints = json.dumps({'middle': [0, 0, 0]})
        self.doc.recompute()
        self.assertEqual(body.Tip.getEnumerationsOfProperty('AlignID'), ['middle'])
        name = profile.Name
        refreshed = vendor.link_vendor_asset('bosch/3842993696', self.doc)
        self.assertEqual(refreshed.Name, name)
        self.assertEqual(body.Tip.Profil, refreshed)
        self.assertEqual(json.loads(refreshed.AlignmentPoints), EXPECTED)
        self.assertEqual(body.Tip.getEnumerationsOfProperty('AlignID'), list(EXPECTED))
        body.Tip.AlignID = 'midBC'
        self.doc.recompute()
        self.assertEqual(body.Tip.ErrorMsg, '')

    def test_envelope_midpoints_place_2040_against_wall_at_middle_height(self):
        body, _, _ = self.body()
        for align, axis, side in (("midEF", "X", "Min"), ("midBC", "X", "Max"),
                                  ("D", "Y", "Min"), ("A", "Y", "Max")):
            for angle in (0, 37):
                body.Tip.AlignID = align
                body.Tip.Angle = angle
                self.doc.recompute()
                self.assertEqual(body.Tip.ErrorMsg, "")
                # Bring the rotated section back into its wall frame.
                shape = body.Tip.Shape.copy()
                shape.rotate(App.Vector(), App.Vector(0, 0, 1), -angle)
                bounds = shape.optimalBoundingBox(False, False)
                self.assertAlmostEqual(getattr(bounds, axis+side), 0, places=6)
                other = "Y" if axis == "X" else "X"
                self.assertAlmostEqual(getattr(bounds.Center, other.lower()), 0, places=6)
                origin = App.Vector(-100, -100, -1)
                if axis == "X":
                    origin.x = -5 if side == "Min" else 0
                    wall = Part.makeBox(5, 200, 102, origin)
                else:
                    origin.y = -5 if side == "Min" else 0
                    wall = Part.makeBox(200, 5, 102, origin)
                self.assertLess(shape.common(wall).Volume, 1e-6)
                self.assertLess(shape.distToShape(wall)[0], 1e-6)

    def test_xml_slot_names_place_profile_flush_to_wall_and_survive_rotation(self):
        body, profile, _ = self.body()
        for align, dimension, side in (("A", "Y", "Max"), ("D", "Y", "Min"),
                                      ("B", "X", "Max"), ("E", "X", "Min")):
            body.Tip.AlignID = align
            self.doc.recompute()
            shape = body.Tip.Shape
            self.assertEqual(body.Tip.ErrorMsg, "")
            self.assertAlmostEqual(getattr(shape.BoundBox, dimension+side), 0, places=6)
            origin = App.Vector(-100, -100, -1)
            if dimension == "X":
                origin.x = -5 if side == "Min" else 0
                wall = Part.makeBox(5, 200, 102, origin)
            else:
                origin.y = -5 if side == "Min" else 0
                wall = Part.makeBox(200, 5, 102, origin)
            self.assertLess(shape.common(wall).Volume, 1e-6)
            self.assertLess(shape.distToShape(wall)[0], 1e-6)
        body.Tip.Angle = 37
        body.Tip.AlignID = "center1"
        self.doc.recompute()
        expected = App.Rotation(App.Vector(0, 0, 1), 37).multVec(App.Vector(0, 10, 0))+App.Vector(0, 0, 50)
        self.assertLess((body.Tip.Shape.CenterOfMass-expected).Length, 1e-6)

    def test_closed_slots_and_source_geometry_use_the_same_xml_frame(self):
        profile = self.config.create_asset(self.doc, "3842993690")
        record = self.config.FRAMELAB_ASSETS["3842993690"]["record"]
        node = record["node"]
        for slot in node.findall("Slots/Slot"):
            normal = App.Vector(*self.config.NORMALS[slot.findtext("direction")], 0)
            point = App.Vector(*self.config._xy(record, slot))-normal*.1
            self.assertEqual(profile.Shape.isInside(point, 1e-6, True), slot.findtext("open") == "false")
        self.assertEqual([s["id"] for s in json.loads(profile.Slots)["items"]], ["A"])
        self.assertTrue(all(name in json.loads(profile.AlignmentPoints) for name in ("A", "B", "C", "D")))

    def test_corner_between_adjacent_slot_planes_is_selectable_in_init(self):
        body, profile, _ = self.body("3842993694")
        points = json.loads(profile.AlignmentPoints)
        self.assertEqual(points["cornerBC"], [10, 10, 0])
        body.Tip.AlignID = "cornerBC"
        self.doc.recompute()
        self.assertEqual(body.Tip.ErrorMsg, "")
        self.assertAlmostEqual(body.Tip.Shape.BoundBox.XMax, 0, places=6)
        self.assertAlmostEqual(body.Tip.Shape.BoundBox.YMax, 0, places=6)
        lprofile = self.config.create_asset(self.doc, "3842993697")
        self.assertEqual(json.loads(lprofile.AlignmentPoints)["cornerDE"], [0, 0, 0])

    def test_native_panel_and_save_reopen_keep_middle_and_envelope_choice(self):
        body, profile, path = self.body()
        panel = CreateBodyPanel((path, [""]))
        panel._profil_changed(profile)
        self.assertEqual(panel.alignment.currentText(), "middle")
        panel.reject()
        body.Tip.AlignID = "midBC"
        self.doc.recompute()
        saved = str(TEMP/"BoschXMLRoundtrip.FCStd")
        name = body.Name
        self.doc.saveAs(saved)
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(saved)
        init = self.doc.getObject(name).Tip
        self.doc.recompute()
        self.assertEqual(str(init.AlignID), "midBC")
        self.assertEqual(init.getEnumerationsOfProperty("AlignID"), list(EXPECTED))
        self.assertEqual(init.ErrorMsg, "")
        self.assertAlmostEqual(init.Shape.BoundBox.XMax, 0, places=6)
        self.assertAlmostEqual(init.Profil.Ix.Value, 46000)
        self.assertAlmostEqual(init.Profil.Iy.Value, 12000)
        self.assertAlmostEqual(init.Profil.Density.getValueAs("kg/m^3").Value, 2700)
