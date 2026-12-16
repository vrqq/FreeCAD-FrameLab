"""Run with FreeCAD's Python interpreter; assertions use real OpenCASCADE solids."""

import json
from pathlib import Path
import unittest

import FreeCAD as App
import Part

from freecad.framelab.core import (create_body, add_miter, create_profil, rectangle_profil,
                                  move_feature, remove_feature, update_feature,
                                  load_vendor_profil, add_post_feature)
from freecad.framelab.core.api import steps
from freecad.framelab.core.feature import PostFeature

TEMP = Path(__file__).resolve().parents[1] / "freecad/framelab/dev/temp"


class WoodOnly(PostFeature):
    kind = "WoodOnly"
    material_categories = ("Wood",)

    def compute(self, obj, previous):
        return previous.Shape.copy(), json.loads(previous.ProcessData)


class PlacementConsumer:
    def execute(self, obj):
        obj.Position = obj.Input.getGlobalPlacement().Base


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.active = App.ActiveDocument
        self.doc = App.newDocument("FrameLabTest")
        self.doc.UndoMode = 1
        self.line = self.doc.addObject("Part::Feature", "Line")
        self.line.Shape = Part.makeLine(App.Vector(), App.Vector(0, 0, 100))
        self.profil = rectangle_profil(self.doc)
        self.body = create_body(self.line, self.profil)

    def tearDown(self):
        if self.doc.Name in App.listDocuments():
            App.closeDocument(self.doc.Name)
        if self.active and self.active.Name in App.listDocuments():
            App.setActiveDocument(self.active.Name)

    def valid(self, obj, volume=None):
        self.assertEqual(obj.ErrorMsg, "")
        self.assertTrue(obj.Shape.isValid())
        self.assertEqual(len(obj.Shape.Solids), 1)
        if volume is not None:
            self.assertAlmostEqual(obj.Shape.Volume, volume, places=4)

    def complete_miter_cap(self, obj, area):
        """The whole projected section reaches the plane, with no flat remainder."""
        data = json.loads(obj.ProcessData)
        rotation = App.Rotation(*data["frame_rotation"])
        tangent = rotation.multVec(App.Vector(0, 0, 1))
        normal = rotation.multVec(obj.PlaneNormal)
        normal.normalize()
        origin = App.Vector(*data["operations"][-1]["plane_origin"])
        outward = tangent * (-1 if obj.Side == "Start" else 1)
        caps = [face for face in obj.Shape.Faces if face.normalAt(0, 0).dot(outward) > 1e-7]
        self.assertEqual(len(caps), 1)
        cap = caps[0]
        self.assertAlmostEqual(abs(cap.normalAt(0, 0).dot(normal)), 1)
        for vertex in cap.Vertexes:
            self.assertAlmostEqual((vertex.Point - origin).dot(normal), 0, places=6)
        self.assertAlmostEqual(cap.Area * abs(normal.dot(tangent)), area, places=4)

    def test_init_line_and_live_length(self):
        self.valid(self.body.Tip, 40000)
        self.assertEqual(self.body.BasePath, self.line)
        self.line.Shape = Part.makeLine(App.Vector(), App.Vector(0, 0, 130))
        self.doc.recompute()
        self.valid(self.body.Tip, 52000)

    def test_alignment_offset_rotation_order(self):
        p = rectangle_profil(self.doc, 10, 20)
        b = create_body(self.line, p, alignment_id="bottom_left",
                        offset=App.Vector(2, 3, 0), angle=90)
        self.valid(b.Tip, 20000)
        bb = b.Shape.BoundBox
        self.assertAlmostEqual(bb.XMin, -23)
        self.assertAlmostEqual(bb.XMax, -3)
        self.assertAlmostEqual(bb.YMin, 2)
        self.assertAlmostEqual(bb.YMax, 12)

    def test_oblique_line_and_body_transform(self):
        self.line.Shape = Part.makeLine(App.Vector(20, 30, 40), App.Vector(80, 30, 120))
        self.doc.recompute()
        self.valid(self.body.Tip, 40000)
        before = self.body.Tip.Shape.CenterOfMass
        self.body.MapMode = 'Deactivated'
        self.body.Placement.Base = App.Vector(100, 0, 0)
        self.doc.recompute()
        self.assertLess((self.body.Tip.Shape.CenterOfMass - before).Length, 1e-7)
        self.assertAlmostEqual(self.body.Tip.getGlobalPlacement().Base.x, 100)

    def test_part_scopes_and_source_placement(self):
        part = self.doc.addObject("App::Part", "Frame")
        part.Placement.Base = App.Vector(50, 0, 0)
        part.addObject(self.line)
        self.line.Placement.Base = App.Vector(5, 0, 0)
        b = create_body(self.line, self.profil, parent=part)
        self.assertAlmostEqual(b.Tip.Shape.CenterOfMass.x, 0)
        self.assertAlmostEqual(b.getGlobalPlacement().Base.x, 55)
        part.Placement.Base = App.Vector(90, 0, 0)
        self.doc.recompute()
        self.assertAlmostEqual(b.Tip.Shape.CenterOfMass.x, 0)
        self.assertAlmostEqual(b.Tip.getGlobalPlacement().Base.x, 95)

    def test_hollow_profile_and_live_sketch(self):
        import Sketcher
        p = rectangle_profil(self.doc, 20, 20, wall=2, material_category="Steel")
        b = create_body(self.line, p)
        self.valid(b.Tip, 14400)
        sketch = self.doc.addObject("Sketcher::SketchObject", "Section")
        sketch.addGeometry(Part.Circle(App.Vector(), App.Vector(0, 0, 1), 5), False)
        radius = sketch.addConstraint(Sketcher.Constraint("Radius", 0, 5))
        self.doc.recompute()
        live = create_profil(self.doc, sketch)
        member = create_body(self.line, live)
        self.assertAlmostEqual(member.Shape.Volume, 2500 * 3.141592653589793)
        sketch.setDatum(radius, App.Units.Quantity("8 mm"))
        self.doc.recompute()
        self.assertAlmostEqual(member.Shape.Volume, 6400 * 3.141592653589793)
        self.doc.removeObject(sketch.Name)
        self.doc.recompute()
        self.assertTrue(member.Tip.ErrorMsg)
        self.assertTrue(member.Tip.Shape.isNull())

    def test_custom_feature_material_contract(self):
        feature = add_post_feature(self.body, WoodOnly)
        self.assertIn("material category", feature.ErrorMsg)
        tail = add_miter(self.body)
        self.assertTrue(tail.ErrorMsg)
        self.profil.MaterialCategory = "Wood"
        self.doc.recompute()
        self.valid(feature, 40000)
        self.valid(tail, 40000)

    def test_body_placement_propagates_to_external_link(self):
        consumer = self.doc.addObject("App::FeaturePython", "PlacementConsumer")
        consumer.addProperty("App::PropertyLinkGlobal", "Input")
        consumer.addProperty("App::PropertyVector", "Position")
        consumer.Input = self.body.Tip
        consumer.Proxy = PlacementConsumer()
        self.doc.recompute()
        self.body.AttachmentOffset.Base = App.Vector(17, 23, 5)
        self.doc.recompute()
        self.assertLess((consumer.Position - App.Vector(17, 23, 5)).Length, 1e-7)

    def test_deleted_path_propagates_and_undo_recovers(self):
        tail = add_miter(self.body)
        self.doc.openTransaction("Delete test path")
        self.doc.removeObject(self.line.Name)
        self.doc.recompute()
        self.doc.commitTransaction()
        self.assertTrue(steps(self.body)[0].ErrorMsg)
        self.assertTrue(tail.ErrorMsg)
        self.assertTrue(tail.Shape.isNull())
        self.doc.undo()
        self.doc.recompute()
        self.valid(tail, 40000)

    def test_miter_sides_signed_extension_and_cut_volume(self):
        m = add_miter(self.body, extension=10, plane_normal=App.Vector(1, 0, 1))
        self.valid(m, 44000)  # Full x+z=110 end plane spans z=100..120.
        self.assertAlmostEqual(m.Shape.BoundBox.ZMax, 120)
        self.complete_miter_cap(m, 400)
        update_feature(m, Side="Start", Extension=-10)
        self.valid(m, 36000)
        self.assertAlmostEqual(m.Shape.BoundBox.ZMin, 0)
        update_feature(m, PlaneNormal=App.Vector(0, 0, -1))
        self.valid(m, 36000)
        self.assertAlmostEqual(m.Shape.BoundBox.ZMin, 10)

    def test_chain_preserves_previous_cut(self):
        first = add_miter(self.body, side="Start", extension=0,
                          plane_normal=App.Vector(1, 0, 1))
        second = add_miter(self.body, extension=20)
        self.valid(first, 40000)
        self.valid(second, 48000)
        self.assertAlmostEqual(first.Shape.common(second.Shape).Volume, first.Shape.Volume)
        self.assertEqual(len(json.loads(second.ProcessData)["operations"]), 2)

    def test_repeated_miter_extends_connected_end_faces(self):
        first = add_miter(self.body, extension=10, plane_normal=App.Vector(1, 0, 1))
        second = add_miter(self.body, extension=5, plane_normal=App.Vector(1, 0, 1))
        self.valid(first, 44000)
        self.valid(second, 46000)
        self.complete_miter_cap(second, 400)
        self.assertAlmostEqual(second.Shape.common(first.Shape).Volume, first.Shape.Volume)

    def test_miter_fills_both_sides_with_zero_or_negative_extension(self):
        m = add_miter(self.body)
        for side in ("Start", "End"):
            for extension in (0, -5, -20, 10):
                for sign in (-1, 1):
                    with self.subTest(side=side, extension=extension, normal_sign=sign):
                        update_feature(m, Side=side, Extension=extension,
                                       PlaneNormal=App.Vector(1, 0, 1) * sign)
                        self.valid(m, 400 * (100 + extension))
                        self.complete_miter_cap(m, 400)
                        bb = m.Shape.BoundBox
                        if side == "End":
                            self.assertAlmostEqual(bb.ZMax, 110 + extension)
                        else:
                            self.assertAlmostEqual(bb.ZMin, -extension - 10)

    def test_miter_refills_a_previous_oblique_end(self):
        first = add_miter(self.body, plane_normal=App.Vector(1, 0, 1))
        second = add_miter(self.body, plane_normal=App.Vector(-1, 0.5, 1))
        self.valid(first, 40000)
        self.valid(second, 40000)
        self.complete_miter_cap(second, 400)
        # Both cut and added material are required when the slope reverses.
        self.assertGreater(second.Shape.cut(first.Shape).Volume, 1)
        self.assertGreater(first.Shape.cut(second.Shape).Volume, 1)

    def test_miter_fills_hollow_section_in_oblique_body_frame(self):
        self.line.Shape = Part.makeLine(App.Vector(20, 30, 40), App.Vector(80, 30, 120))
        p = rectangle_profil(self.doc, 20, 20, wall=2)
        b = create_body(self.line, p, offset=App.Vector(2, -3, 0), angle=23)
        b.MapMode = 'Deactivated'
        b.Placement = App.Placement(App.Vector(17, 2, -9), App.Rotation(App.Vector(1, 1, 0), 37)).multiply(b.Placement)
        m = add_miter(b, plane_normal=App.Vector(1, 0.5, 1))
        self.valid(m)
        self.complete_miter_cap(m, 144)
        caps = [face for face in m.Shape.Faces if len(face.Wires) == 2]
        self.assertEqual(len(caps), 2)  # Both ends keep the tube bore.

    def test_miter_fills_curved_rim_between_vertices(self):
        import math
        p = create_profil(self.doc, Part.Face(Part.Wire(Part.makeCircle(5))))
        b = create_body(self.line, p)
        m = add_miter(b, plane_normal=App.Vector(1, 2, 1))
        self.valid(m, math.pi * 25 * 100)
        self.complete_miter_cap(m, math.pi * 25)
        self.assertAlmostEqual(m.Shape.optimalBoundingBox(False).ZMax,
                               100 + 5 * math.sqrt(5), places=5)

    def test_expression_and_error_propagation_recovery(self):
        m = add_miter(self.body)
        tail = add_miter(self.body, side="Start")
        m.setExpression("Extension", "10 mm + 5 mm")
        self.doc.recompute()
        self.valid(tail, 46000)
        update_feature(m, PlaneNormal=App.Vector())
        self.assertTrue(m.ErrorMsg)
        self.assertTrue(tail.ErrorMsg)
        self.assertTrue(m.Shape.isNull() and tail.Shape.isNull())
        self.assertTrue(m.isValid() and tail.isValid())
        update_feature(m, PlaneNormal=App.Vector(0, 0, 1))
        self.valid(tail, 46000)

    def test_invalid_geometry_inputs(self):
        init = self.body.Tip
        invalid = self.doc.addObject("App::FeaturePython", "NoShape")
        self.body.AttachmentSupport = [(invalid, [])]
        self.doc.recompute()
        self.assertTrue(init.ErrorMsg)
        self.assertTrue(init.Shape.isNull())
        self.body.AttachmentSupport = [(self.body.BasePathReference, ["Edge1"])]
        self.doc.recompute()
        self.valid(init, 40000)
        update_feature(init, ReferenceDirection=App.Vector(0, 0, 1))
        self.assertIn("ReferenceDirection", init.ErrorMsg)
        update_feature(init, ReferenceDirection=App.Vector(1, 0, 0))
        self.line.Shape = Part.makeCircle(10)
        self.doc.recompute()
        self.assertIn("Line", init.ErrorMsg)
        self.line.Shape = Part.makeLine(App.Vector(), App.Vector(0, 0, 100))
        self.doc.recompute()
        m = add_miter(self.body, extension=-150)
        self.assertTrue(m.ErrorMsg)
        update_feature(m, Extension=0, PlaneNormal=App.Vector(1, 0, 0))
        self.assertTrue(m.ErrorMsg)

    def test_move_undo_redo_and_pin(self):
        first = add_miter(self.body, side="Start", extension=-5)
        second = add_miter(self.body, extension=10)
        names = [o.Name for o in steps(self.body)]
        self.assertEqual(self.body.Group[0], self.body.BasePathReference)
        self.assertEqual(self.body.Group[1], steps(self.body)[0])
        move_feature(second, 1)
        self.assertEqual([o.Name for o in steps(self.body)], [names[0], names[2], names[1]])
        self.assertEqual(self.body.Group[0], self.body.BasePathReference)
        self.assertEqual(self.body.Group[1], steps(self.body)[0])
        self.assertEqual(first.BaseFeature, second)
        self.valid(self.body.Tip, 42000)
        self.doc.undo()
        self.doc.recompute()
        self.assertEqual([o.Name for o in steps(self.body)], names)
        self.doc.redo()
        self.doc.recompute()
        self.assertEqual(first.BaseFeature, second)
        with self.assertRaises(ValueError):
            move_feature(steps(self.body)[0], 1)
        with self.assertRaises(ValueError):
            remove_feature(steps(self.body)[0])

    def test_native_cycle_detection_rolls_back_move(self):
        first = add_miter(self.body, extension=5)
        second = add_miter(self.body)
        second.setExpression("Extension", first.Name + ".Extension + 1 mm")
        self.doc.recompute()
        old = [o.Name for o in steps(self.body)]
        with self.assertRaises(IndexError):
            move_feature(second, 1)
        self.assertEqual([o.Name for o in steps(self.body)], old)
        self.assertEqual(second.BaseFeature, first)
        self.valid(second, 44400)

    def test_deletion_clears_links_and_undo_restores(self):
        first = add_miter(self.body, extension=5)
        second = add_miter(self.body)
        tail = add_miter(self.body)
        remove_feature(first)
        self.assertIsNone(second.BaseFeature)
        self.assertTrue(second.ErrorMsg and tail.ErrorMsg)
        self.assertTrue(tail.Shape.isNull())
        self.doc.undo()
        self.doc.recompute()
        self.valid(self.body.Tip, 42000)

    def test_save_restore_and_recompute(self):
        m = add_miter(self.body, extension=5)
        name, tip_name = self.body.Name, m.Name
        path = TEMP / "framelab_roundtrip.FCStd"
        self.doc.recompute()
        self.doc.saveAs(str(path))
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(str(path))
        b = self.doc.getObject(name)
        self.assertIsInstance(b.Tip.Proxy, PostFeature)
        self.doc.recompute()
        self.valid(b.Tip, 42000)
        b.BasePath.Shape = Part.makeLine(App.Vector(), App.Vector(0, 0, 120))
        self.doc.recompute()
        self.valid(self.doc.getObject(tip_name), 50000)

    def test_vendor_section_2020(self):
        profil = load_vendor_profil(self.doc, "apas_aluminum_profile", "P6-2020")
        b = create_body(self.line, profil)
        self.valid(b.Tip, profil.Shape.Area * 100)
        self.assertEqual(profil.Units, "mm")
        self.assertEqual(profil.MaterialCategory, "Aluminum")
        self.assertEqual(json.loads(profil.Slots)["count"], 4)
        m = add_miter(b, extension=5, plane_normal=App.Vector(1, 0, 1))
        self.valid(m)
        self.complete_miter_cap(m, profil.Shape.Area)


def run_tests():
    return unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(CoreTests))


if __name__ == "__main__":
    run_tests()
