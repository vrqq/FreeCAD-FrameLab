"""Focused clearance-offset and prepared-geometry regressions inside FreeCAD."""
import math
import unittest

import FreeCAD as App
import Part

from test_new_tools_freecad import NewToolsTests
from freecad.framelab.core import add_auto_trim, link_vendor_asset, rectangle_profil
from freecad.framelab.core.profil import create_profil
from freecad.framelab.post_feature.auto_trim import PreparedTrim, _offset_section


class ClearanceTests(unittest.TestCase):
    setUp = NewToolsTests.setUp
    tearDown = NewToolsTests.tearDown
    body = NewToolsTests.body
    pair = NewToolsTests.pair
    check = NewToolsTests.check

    def test_apas_boolean_clearance_and_mode_switch(self):
        stock = self.body((0, 0, 0), (70, 0, 0),
                          profil=link_vendor_asset('apas/ALU_P6_2020', self.doc))
        target = self.body((70, 0, -60), (70, 0, 60),
                           profil=link_vendor_asset('apas/ALU_P6_2040', self.doc))
        trim = add_auto_trim(stock, target, clearance=1, planar_cut=False)
        prepared = trim.Proxy._prepared
        for gap, planar in ((1, False), (5, False), (5, True), (1, True), (0, False)):
            trim.Clearance, trim.PlanarCut = gap, planar
            self.doc.recompute()
            self.assertEqual(trim.ErrorMsg, '')
            self.assertIs(trim.Proxy._prepared, prepared)
            self.assertTrue(trim.Shape.isValid())
            self.assertLess(stock.Shape.common(target.Shape).Volume, 1e-6)
            self.assertAlmostEqual(stock.Shape.distToShape(target.Shape)[0], gap, places=5)
        self.assertIsNotNone(trim.Proxy._hull.offset_cache)

    def test_round_holes_shrink_close_and_expand(self):
        ring = Part.makeFace([Part.Wire(Part.makeCircle(10)), Part.Wire(Part.makeCircle(4))],
                             'Part::FaceMakerBullseye')
        for gap in (1, 4, 5, -.5):
            offset = _offset_section(ring, gap)
            expected = math.pi * ((10 + gap) ** 2 - max(4 - gap, 0) ** 2)
            self.assertTrue(offset.isValid())
            self.assertAlmostEqual(offset.Area, expected, places=5)
        profil = create_profil(self.doc, ring, name='Ring', material_category='Custom',
                               alignment_points={'center': [0, 0, 0]})
        target = self.body((0, 0, -50), (0, 0, 50), profil=profil)
        stock = self.body((-20, 0, 0), (0, 0, 0), width=1, height=1)
        trim = add_auto_trim(stock, target, clearance=1, planar_cut=False)
        self.assertEqual(trim.ErrorMsg, '')
        self.assertEqual(len(trim.Shape.Solids), 1)  # Convex hull fills the bore.
        self.assertFalse(stock.Shape.isInside(App.Vector(), 1e-7, True))
        trim.Clearance = 5
        self.doc.recompute()
        self.assertEqual(trim.ErrorMsg, '')
        self.assertEqual(len(trim.Shape.Solids), 1)
        self.assertFalse(stock.Shape.isInside(App.Vector(), 1e-7, True))

    def test_end_cap_guard_keeps_round_clearance(self):
        target = Part.makeBox(10, 10, 10)
        cap = next(f for f in target.Faces if f.BoundBox.ZLength < 1e-7 and abs(f.CenterOfMass.z) < 1e-7)
        # Beyond both the X side and the Z end: distance is sqrt(2), so a 1.2 mm
        # round offset must leave this piece untouched (a box extension would cut).
        stock = Part.makeBox(.2, .2, .2, App.Vector(11, 4, 11))
        prepared = PreparedTrim(stock, target, App.Vector(11, 4, 11), App.Vector(11, 4, 11.2),
                                (cap, App.Vector(0, 0, 1), 10))
        self.assertIsNone(prepared.prism_offset(1.2))
        result, _ = prepared.trim(1.2, False)
        self.assertAlmostEqual(result.Volume, stock.Volume, places=7)
        result, _ = prepared.trim(1.6, False)
        self.assertLess(result.Volume, stock.Volume)

    def test_prepared_cache_invalidates_on_geometry_and_placement(self):
        stock, target = self.pair()
        trim = add_auto_trim(stock, target, clearance=1, planar_cut=False)
        first = trim.Proxy._prepared
        trim.Clearance = 2
        self.doc.recompute()
        self.assertIs(trim.Proxy._prepared, first)
        self.check(trim, 3800)
        target.MapMode = 'Deactivated'
        target.Placement = App.Placement(App.Vector(0, 0, 5), App.Rotation(App.Vector(0, 0, 1), 13)).multiply(target.Placement)
        stock.BasePath.Shape = Part.makeLine(App.Vector(),App.Vector(0,0,55))
        self.doc.recompute()
        self.assertIsNot(trim.Proxy._prepared, first)
        self.assertEqual(trim.ErrorMsg, '')
        world_target = target.Tip.Shape.copy()
        world_target.Placement = target.Placement.multiply(world_target.Placement)
        self.assertLess(trim.Shape.common(world_target).Volume, 1e-6)
        self.assertAlmostEqual(trim.Shape.distToShape(world_target)[0], 2, places=5)
        second = trim.Proxy._prepared
        target.Tip.Profil = rectangle_profil(self.doc, 16, 16)
        self.doc.recompute()
        self.assertIsNot(trim.Proxy._prepared, second)
        self.assertEqual(trim.ErrorMsg, '')
