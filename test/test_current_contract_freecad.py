"""Current guide contracts: native links, curved endpoints and exact envelopes."""
import json
import math
from pathlib import Path
import unittest

import FreeCAD as App
import FreeCADGui as Gui
import Part
from PySide import QtCore

from freecad.framelab.core import (create_body, rectangle_profil, create_profil,
    add_miter, add_auto_trim, add_auto_miter_joint, move_feature, link_vendor_asset)
from freecad.framelab.core.hull import section_hull, convex_hull
from freecad.framelab.core.transaction import finish_transaction
from freecad.framelab.gui.panels import JointPanel
from freecad.framelab.post_feature.auto_miter_joint import MODES


class CurrentContractTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.doc = App.newDocument('CurrentContract')
        self.doc.UndoMode = 1
        self.profil = rectangle_profil(self.doc, 2, 3)

    def tearDown(self):
        if Gui.Control.activeDialog():
            Gui.Control.closeDialog()
        finish_transaction(self.doc, abort=True)
        App.closeDocument(self.doc.Name)
        if self.previous:
            App.setActiveDocument(self.previous.Name)

    def body(self, start, end, profil=None):
        path = self.doc.addObject('Part::Feature', 'Path')
        path.Shape = Part.makeLine(App.Vector(*start), App.Vector(*end))
        return create_body(path, profil or self.profil)

    def arc(self, profil=None):
        path = self.doc.addObject('Part::Feature', 'Arc')
        path.Shape = Part.makeCircle(50, App.Vector(), App.Vector(0,0,1), 0, 90)
        return create_body(path, profil or self.profil)

    def valid(self, feature):
        self.assertEqual(feature.ErrorMsg, '')
        self.assertTrue(feature.Shape.isValid())
        self.assertEqual(len(feature.Shape.Solids), 1)

    def world(self, body):
        return body.Tip.Shape.transformed(body.getGlobalPlacement().toMatrix(), True)

    def test_body_path_is_readonly_transient_attachment_output(self):
        body = self.body((20,30,40), (20,30,140))
        self.assertEqual(body.getTypeIdOfProperty('BasePath'), 'App::PropertyLinkGlobal')
        self.assertEqual(body.Tip.getTypeIdOfProperty('AlignID'), 'App::PropertyEnumeration')
        self.assertEqual(body.Tip.getTypeIdOfProperty('XYOffset'), 'App::PropertyVectorDistance')
        self.assertIn('ReadOnly', body.getEditorMode('BasePath'))
        self.assertIn(25, body.getPropertyStatus('BasePath'))  # Native Prop_Transient status.
        old_path = body.BasePath
        path = self.doc.addObject('Part::Feature', 'Retarget')
        path.Shape = Part.makeLine(App.Vector(1,2,3), App.Vector(1,2,33))
        body.AttachmentSupport = [(path, [''])]
        self.doc.recompute()
        self.valid(body.Tip)
        self.assertEqual(body.BasePath, path)
        self.assertLess((body.getGlobalPlacement().Base-App.Vector(1,2,3)).Length, 1e-6)
        self.assertAlmostEqual(body.Tip.Shape.Volume, 180)
        self.doc.removeObject(old_path.Name)
        self.doc.recompute()
        self.valid(body.Tip)
        self.assertEqual(body.BasePathReference.BasePath[0],path)

    def test_native_deletion_and_controller_deletion_publish_errors_and_undo(self):
        bodies = [self.body((0,0,0), end) for end in ((100,0,0),(0,100,0),(0,0,100))]
        ctrl = add_auto_miter_joint(bodies)
        outputs = [body.Tip for body in bodies]
        self.assertEqual(ctrl.getTypeIdOfProperty('DeleteListner'), 'App::PropertyLinkListHidden')
        self.assertTrue(all(f not in ctrl.OutList for f in outputs))
        self.doc.openTransaction('Native delete member')
        self.doc.removeObject(outputs[0].Name)
        self.doc.recompute()
        finish_transaction(self.doc)
        self.assertEqual(len(ctrl.DeleteListner), 2)
        self.assertEqual(ctrl.Inputs, [f.BaseFeature for f in outputs[1:]])
        self.assertEqual(ctrl.ErrorMsg, '')
        for f in outputs[1:]: self.valid(f)
        self.doc.undo(); self.doc.recompute()
        self.assertEqual(len(ctrl.DeleteListner), 3)
        self.doc.openTransaction('Native delete controller')
        self.doc.removeObject(ctrl.Name)
        self.doc.recompute()
        finish_transaction(self.doc)
        for body in bodies:
            self.assertIsNone(body.Tip.Controller)
            self.assertIn('Controller', body.Tip.ErrorMsg)
            self.assertTrue(body.Tip.Shape.isNull())
        self.doc.undo(); self.doc.recompute()
        for body in bodies: self.valid(body.Tip)

    def test_custom_alignment_and_cross_container_initial_reference(self):
        source=self.doc.addObject('App::Part','Source')
        destination=self.doc.addObject('App::Part','Destination')
        source.Placement=App.Placement(App.Vector(20,30,40),App.Rotation(App.Vector(0,1,0),90))
        path=self.doc.addObject('Part::Feature','Path')
        path.Shape=Part.makeLine(App.Vector(),App.Vector(0,0,100))
        source.addObject(path)
        profil=create_profil(self.doc,self.profil.Shape,alignment_points={'datum':[0,0,0]})
        body=create_body(path,profil,parent=destination)
        self.valid(body.Tip)
        self.assertEqual(body.Tip.AlignID,'datum')
        self.assertLess((self.world(body).CenterOfMass-App.Vector(70,30,40)).Length,1e-6)

    def test_member_deletion_by_whole_body_and_input_reorder(self):
        bodies = [self.body((0,0,0), end) for end in ((100,0,0),(0,100,0),(0,0,100))]
        miter = add_miter(bodies[0], side='End', extension=-2)
        ctrl = add_auto_miter_joint(bodies)
        joint = bodies[0].Tip
        move_feature(joint, 1)
        self.assertEqual(ctrl.Inputs[0], joint.BaseFeature)
        self.assertEqual(miter.BaseFeature, joint)
        self.valid(miter)
        bodies[2].removeObjectsFromDocument()
        self.doc.removeObject(bodies[2].Name)
        self.doc.recompute()
        self.assertEqual(len(ctrl.Inputs), 2)
        self.assertEqual(ctrl.ErrorMsg, '')
        for f in ctrl.DeleteListner: self.valid(f)

    def test_curved_miter_limits_expression_and_end_tangent(self):
        body = self.arc()
        init = body.Tip
        miter = add_miter(body, extension=3, plane_normal=App.Vector(1,0,1))
        self.valid(miter)
        record = json.loads(miter.ProcessData)['operations'][-1]
        world_origin = body.getGlobalPlacement().multVec(App.Vector(*record['plane_origin']))
        self.assertLess((world_origin-App.Vector(-3,50,0)).Length, 1e-5)
        miter.setExpression('Extension', '2 mm + 3 mm')
        self.doc.recompute()
        self.valid(miter)
        miter.PlaneNormal = App.Vector(1,0,0.01)
        self.doc.recompute()
        self.assertIn('80 degrees', miter.ErrorMsg)
        self.assertTrue(miter.Shape.isNull())
        miter.PlaneNormal = App.Vector(1,0,1)
        self.doc.recompute()
        self.valid(miter)
        self.assertGreater(miter.Shape.Volume, init.Shape.Volume)

    def test_curved_joint_all_modes_and_save_restore(self):
        first = self.arc()
        second = self.body((50,0,0),(150,0,0))
        ctrl = add_auto_miter_joint([first,second])
        for mode in MODES:
            ctrl.JointMode = mode
            self.doc.recompute()
            self.assertEqual(ctrl.ErrorMsg, '')
            self.valid(first.Tip); self.valid(second.Tip)
            self.assertLess(self.world(first).common(self.world(second)).Volume,1e-6)
        name = ctrl.Name
        ctrl.MemberOrder = list(reversed(ctrl.MemberOrder))
        self.doc.recompute()
        order = list(ctrl.MemberOrder)
        filename = Path(__file__).resolve().parents[1]/'freecad/framelab/dev/temp/current_curve_joint.FCStd'
        self.doc.saveAs(str(filename))
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(str(filename))
        self.doc.recompute()
        ctrl = self.doc.getObject(name)
        self.assertEqual(ctrl.MemberOrder, order)
        self.assertEqual(len(ctrl.Inputs),2)
        self.assertEqual(ctrl.ErrorMsg,'')
        for f in ctrl.DeleteListner: self.valid(f)

    def test_curved_planar_trim_uses_tangent_and_ignores_keepend_for_unique_end(self):
        stock = self.arc()
        target = self.body((-20,50,0),(20,50,0),rectangle_profil(self.doc,10,10))
        trim = add_auto_trim(stock,target,clearance=1)
        self.valid(trim)
        result = self.world(stock)
        self.assertLess(result.common(self.world(target)).Volume,1e-6)
        self.assertAlmostEqual(result.distToShape(self.world(target))[0],1,places=5)
        volume = trim.Shape.Volume
        trim.KeepEnd='Start';self.doc.recompute()
        self.valid(trim)
        self.assertAlmostEqual(trim.Shape.Volume,volume,places=5)

    def test_spatial_curved_joint_keeps_stock_beyond_local_bisector(self):
        curve = Part.BSplineCurve()
        curve.buildFromPolesMultsKnots([App.Vector(*p) for p in
            ((0,0,0),(0,100,10),(200,100,-10),(300,20,0))], [4,4], [0,1], False, 3)
        path = self.doc.addObject('Part::Feature','SpatialSpline')
        path.Shape = curve.toShape()
        first = create_body(path,self.profil)
        before = self.world(first)
        second = self.body((0,0,0),(100,0,0))
        ctrl = add_auto_miter_joint([first,second])
        remote = Part.makeBox(100,100,100,App.Vector(250,-20,-50))
        for mode in MODES:
            ctrl.JointMode = mode
            self.doc.recompute()
            self.assertEqual(ctrl.ErrorMsg,'')
            self.valid(first.Tip); self.valid(second.Tip)
            self.assertLess(self.world(first).common(self.world(second)).Volume,1e-6)
            expected, actual = before.common(remote), self.world(first).common(remote)
            self.assertAlmostEqual(actual.Volume,expected.Volume,places=4)
            self.assertLess(actual.cut(expected).Volume+expected.cut(actual).Volume,1e-5)

    def test_trim_both_endpoints_requires_choice_and_only_cuts_that_end(self):
        path = self.doc.addObject('Part::Feature','TargetCurve')
        path.Shape = Part.makeCircle(50,App.Vector(50,0,0),App.Vector(0,0,1),0,180)
        target = create_body(path,self.profil)
        stock = self.body((0,0,0),(100,0,0))
        trim = add_auto_trim(stock,target)
        self.assertIn('Both endpoints',trim.ErrorMsg)
        for side in ('Start','End'):
            trim.KeepEnd=side
            self.doc.recompute()
            self.valid(trim)
            bounds=self.world(stock).BoundBox
            if side=='Start':
                self.assertGreater(bounds.XMin,0)
                self.assertAlmostEqual(bounds.XMax,100,places=5)
            else:
                self.assertAlmostEqual(bounds.XMin,0,places=5)
                self.assertLess(bounds.XMax,100)
        covered = self.body((0,0,0),(100,0,0))
        covering = self.body((-10,0,0),(110,0,0),rectangle_profil(self.doc,10,10))
        failed = add_auto_trim(covered,covering,keep_end='End')
        self.assertIn('ambiguous',failed.ErrorMsg)
        self.assertTrue(failed.Shape.isNull())

    def test_hull_preserves_arcs_and_fills_bores_slots(self):
        for key, width in (('2020',20),('2040',40),('2060',60)):
            profil=link_vendor_asset('apas/ALU_P6_'+key,self.doc)
            hull=section_hull(profil.Shape)
            self.assertTrue(hull.isValid())
            self.assertEqual(len(hull.Wires),1)
            self.assertEqual(sum(isinstance(e.Curve,Part.Circle) for e in hull.Edges),4)
            self.assertAlmostEqual(hull.Area,width*20-(4-math.pi)*1.5**2,places=5)
            self.assertLess(profil.Shape.cut(hull).Area,1e-6)
        ring=Part.Face(Part.Wire([Part.makeCircle(5)])).cut(Part.Face(Part.Wire([Part.makeCircle(2)])))
        self.assertAlmostEqual(section_hull(ring).Area,25*math.pi,places=5)
        box=Part.makeBox(10,20,30)
        hull,_=convex_hull(box)
        self.assertAlmostEqual(hull.Volume,box.Volume,places=5)

    def test_empty_joint_panel_selects_members_and_cancel_rolls_back(self):
        from freecad.framelab.core import create_auto_miter_joint_controller
        bodies=[self.body((0,0,0),end) for end in ((100,0,0),(0,100,0))]
        ctrl=create_auto_miter_joint_controller(self.doc)
        panel=JointPanel(ctrl)
        for i in range(panel.members.count()): panel.members.item(i).setCheckState(QtCore.Qt.Checked)
        self.assertTrue(panel.preview(),panel.message.text())
        self.assertEqual(len(ctrl.Inputs),2)
        self.assertTrue(panel.reject())
        self.assertEqual(ctrl.Inputs,[])
        self.assertTrue(all(body.Tip.FeatureType=='Init' for body in bodies))
