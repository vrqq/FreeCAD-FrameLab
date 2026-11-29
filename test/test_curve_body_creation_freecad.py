"""Focused curved BasePath regressions; run inside FreeCAD."""
import json
import math
import unittest
from pathlib import Path
from unittest.mock import patch

import FreeCAD as App
import FreeCADGui as Gui
import Part
import Sketcher

from freecad.framelab.core import (create_body, create_bodies, create_profil, rectangle_profil,
                                  link_vendor_asset, add_miter, add_auto_trim)
from freecad.framelab.core.transaction import finish_transaction
from freecad.framelab.post_feature.auto_trim import _init_prism


def spline():
    # Sketch002.Edge6: inflected cubic, represented in Sketch coordinates.
    curve = Part.BSplineCurve()
    curve.buildFromPolesMultsKnots(
        [App.Vector(x, y, 0) for x, y in ((21.19061,63.7702), (15.4648,131.895),
                                         (124.57,86.1007), (109.19201,160.424))],
        [4,4], [0,1], False, 3)
    return curve


def world(body):
    shape = body.Tip.Shape.copy()
    shape.Placement = body.getGlobalPlacement().multiply(shape.Placement)
    return shape


class CurveBodyTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.doc = App.newDocument('CurveBodyTest')
        self.doc.UndoMode = 1

    def tearDown(self):
        finish_transaction(self.doc, abort=True)
        App.closeDocument(self.doc.Name)
        if self.previous:
            App.setActiveDocument(self.previous.Name)

    def path(self, edge):
        obj = self.doc.addObject('Part::Feature', 'Path')
        obj.Shape = edge
        return obj

    def test_edge6_vendor_sweep_caps_and_attachment(self):
        part = self.doc.addObject('App::Part', 'Frame')
        part.Placement = App.Placement(App.Vector(10,20,30), App.Rotation(App.Vector(0,0,1),27))
        sketch = self.doc.addObject('Sketcher::SketchObject', 'Sketch')
        part.addObject(sketch)
        sketch.Placement = App.Placement(App.Vector(), App.Rotation(App.Vector(1,0,0),90))
        sketch.addGeometry(spline(), False)
        self.doc.recompute()
        profil = link_vendor_asset('apas/ALU_P6_2020', doc=self.doc)
        body = create_bodies([(sketch,['Edge1'])], profil)[0]
        self.assertEqual(body.Tip.ErrorMsg, '')
        self.assertEqual(body.getParentGeoFeatureGroup(), part)
        self.assertTrue(world(body).isValid())
        edge = sketch.Shape.Edges[0]
        start = part.getGlobalPlacement().multVec(edge.valueAt(edge.FirstParameter))
        tangent = part.getGlobalPlacement().Rotation.multVec(edge.tangentAt(edge.FirstParameter))
        self.assertLess((body.getGlobalPlacement().Base-start).Length, 1e-6)
        self.assertLess((body.getGlobalPlacement().Rotation.multVec(App.Vector(0,0,1))-tangent).Length, 1e-6)
        end = part.getGlobalPlacement().multVec(edge.valueAt(edge.LastParameter))
        end_tangent = part.getGlobalPlacement().Rotation.multVec(edge.tangentAt(edge.LastParameter))
        caps = [f for f in world(body).Faces if isinstance(f.Surface,Part.Plane)
                and any(abs(abs(f.normalAt(0,0).dot(axis))-1)<1e-6
                        and abs((f.CenterOfMass-point).dot(axis))<1e-6
                        for point,axis in ((start,tangent),(end,end_tangent)))]
        self.assertEqual(len(caps),2)
        for cap in caps:
            self.assertAlmostEqual(cap.Area, profil.Shape.Area, places=4)
            self.assertEqual(len(cap.Wires),len(profil.Shape.Wires))
        body.OutListRecursive

    def test_arc_hole_cross_container_and_attachment_offset(self):
        source = self.doc.addObject('App::Part','Source')
        destination = self.doc.addObject('App::Part','Destination')
        source.Placement.Base = App.Vector(10,20,30)
        destination.Placement = App.Placement(App.Vector(-30,20,10),App.Rotation(App.Vector(1,2,3),37))
        edge = Part.makeCircle(50,App.Vector(),App.Vector(0,0,1),0,90)
        edge.reverse()
        path = self.path(edge)
        source.addObject(path)
        profil = create_profil(self.doc,Part.Face(Part.Wire([Part.makeCircle(2)])).cut(
            Part.Face(Part.Wire([Part.makeCircle(1)]))))
        body = create_body(path,profil,parent=destination)
        self.assertEqual(body.Tip.ErrorMsg,'')
        self.assertAlmostEqual(world(body).Volume,3*math.pi*25*math.pi,places=3)
        middle = source.Placement.multVec(App.Vector(50/math.sqrt(2),50/math.sqrt(2),0))
        self.assertFalse(world(body).isInside(middle,1e-6,False))
        self.assertTrue(world(body).isInside(middle+App.Vector(0,0,1.5),1e-6,False))
        old = world(body).CenterOfMass
        rotation = body.getGlobalPlacement().Rotation
        body.AttachmentOffset.Base.z = 5
        self.doc.recompute()
        self.assertLess((world(body).CenterOfMass-old-rotation.multVec(App.Vector(0,0,5))).Length,1e-5)

    def test_curve_cache_tracks_interior_poles_and_skips_other_sketch_edges(self):
        sketch = self.doc.addObject('Sketcher::SketchObject','Sketch')
        sketch.addGeometry(spline(),False)
        self.doc.recompute()
        body = create_body((sketch,['Edge1']),rectangle_profil(self.doc,2,3))
        init = body.Tip
        old = init.Shape.hashCode()
        with patch.object(init.Proxy,'compute',wraps=init.Proxy.compute) as compute:
            sketch.addGeometry(Part.LineSegment(App.Vector(300,300,0),App.Vector(310,300,0)),False)
            self.doc.recompute()
            init.touch()
            self.doc.recompute()
            compute.assert_not_called()
        self.assertEqual(old,init.Shape.hashCode())
        length = json.loads(init.ProcessData)['end']
        # Editing the existing geometry retains Sketcher's persistent ID.
        # A fresh spline assigned to Geometry is a replacement, not a pole edit.
        curve = sketch.Geometry[0]
        curve.setPole(2,App.Vector(30,145,0))
        sketch.Geometry = [curve,sketch.Geometry[1]]
        self.doc.recompute()
        self.assertEqual(init.ErrorMsg,'')
        self.assertNotEqual(init.Shape.hashCode(),old)
        self.assertGreater(abs(json.loads(init.ProcessData)['end']-length),0.1)
        self.assertAlmostEqual(json.loads(init.ProcessData)['end'],curve.toShape().Length,places=5)

    def test_mixed_batch_and_curved_miter(self):
        curve = self.path(spline().toShape())
        line = self.path(Part.makeLine(App.Vector(300,0,0),App.Vector(300,100,0)))
        arc = self.path(Part.makeCircle(50,App.Vector(),App.Vector(0,0,1),0,90))
        profil = rectangle_profil(self.doc,2,3)
        bodies = create_bodies([curve,line,arc],profil)
        self.assertTrue(all(not b.Tip.ErrorMsg for b in bodies))
        self.assertIsNone(_init_prism(bodies[0].Tip,App.Placement()))
        miter = add_miter(bodies[0])
        self.assertEqual(miter.ErrorMsg,'')
        self.assertTrue(miter.Shape.isValid())
        trim = add_auto_trim(bodies[2],bodies[1])
        self.assertIn('endpoint',trim.ErrorMsg)
        trim.PlanarCut = False
        self.doc.recompute()
        self.assertIn('endpoint',trim.ErrorMsg)
        closed = self.path(Part.makeCircle(20))
        names = [o.Name for o in self.doc.Objects]
        with self.assertRaisesRegex(ValueError,'open edge'):
            create_bodies([line,closed],profil)
        self.assertEqual(names,[o.Name for o in self.doc.Objects])

    def test_spatial_spline_save_restore(self):
        curve = spline()
        curve.setPole(2,App.Vector(15,130,20))
        curve.setPole(3,App.Vector(120,85,-20))
        body = create_body(self.path(curve.toShape()),rectangle_profil(self.doc,2,3))
        self.assertEqual(body.Tip.ErrorMsg,'')
        name, volume, centre = body.Name,world(body).Volume,world(body).CenterOfMass
        filename = Path(__file__).resolve().parents[1]/'freecad/framelab/dev/temp/curve_body.FCStd'
        self.doc.saveAs(str(filename))
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(str(filename))
        self.doc.recompute()
        body = self.doc.getObject(name)
        self.assertEqual(body.Tip.ErrorMsg,'')
        self.assertAlmostEqual(world(body).Volume,volume,places=4)
        self.assertLess((world(body).CenterOfMass-centre).Length,1e-6)


if __name__ == '__main__':
    unittest.main()
