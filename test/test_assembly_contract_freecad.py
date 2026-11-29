"""Native Assembly containers and the PostFeature path publication contract."""
from pathlib import Path
import unittest
from unittest.mock import patch

import FreeCAD as App
import FreeCADGui as Gui
import Part
import Sketcher

from freecad.framelab.core import (create_body, create_bodies, rectangle_profil,
                                  add_miter, add_auto_miter_joint, add_auto_trim)
from freecad.framelab.core import feature
from freecad.framelab.core.transaction import finish_transaction
from freecad.framelab.gui import commands


class AssemblyContractTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.selection = [(s.Object,list(s.SubElementNames)) for s in Gui.Selection.getSelectionEx()]
        self.doc = App.newDocument('AssemblyContractTest')
        self.doc.UndoMode = 1
        self.assembly = self.doc.addObject('Assembly::AssemblyObject','Assembly')
        self.profil = rectangle_profil(self.doc,10,10)

    def tearDown(self):
        finish_transaction(self.doc,abort=True)
        App.closeDocument(self.doc.Name)
        if self.previous:
            App.setActiveDocument(self.previous.Name)
        Gui.Selection.clearSelection()
        for obj,names in self.selection:
            for name in names or ['']:Gui.Selection.addSelection(obj,name)

    def path(self,start,end,parent=None):
        line = self.doc.addObject('Part::Feature','Path')
        line.Shape = Part.makeLine(App.Vector(*start),App.Vector(*end))
        (parent or self.assembly).addObject(line)
        return line

    def body(self,start,end):
        return create_body(self.path(start,end),self.profil)

    def world(self,body):
        shape = body.Tip.Shape.copy()
        shape.Placement = body.getGlobalPlacement().multiply(shape.Placement)
        return shape

    def test_private_path_is_hidden_persistent_and_published_through_features(self):
        first = self.body((10,20,30),(110,20,30))
        second = self.body((10,20,30),(10,120,30))
        miter = add_miter(first,side='End',extension=-5)
        self.assertEqual(miter.ErrorMsg,'')
        self.assertIn('ReadOnly',first.getEditorMode('BasePath'))
        self.assertIn('Hidden',first.BasePathReference.getEditorMode('BasePath'))
        before = miter.Proxy.path_endpoints(miter)
        self.assertEqual(before,[App.Vector(10,20,30),App.Vector(110,20,30)])
        ctrl = add_auto_miter_joint([first,second])
        self.assertEqual(ctrl.ErrorMsg,'')
        self.assertEqual(first.Tip.Proxy.path_endpoints(first.Tip),before)
        self.assertNotIn(first,ctrl.OutList)
        self.assertNotIn(second,ctrl.OutList)
        self.assertTrue(all(o.TypeId=='PartDesign::FeaturePython' for o in ctrl.Inputs))
        # Re-evaluate the controller while forbidding the internal Init key.
        # It must obtain endpoints from its linked feature outputs only.
        with patch.object(feature,'body_snapshot',side_effect=AssertionError('private path accessed')):
            ctrl.Proxy._snapshot = None
            ctrl.Proxy.execute(ctrl)
            self.assertEqual(ctrl.ErrorMsg,'')
        snapshot = ctrl.Proxy.snapshot(ctrl)
        source = first.BasePath
        source.Shape = Part.makeLine(App.Vector(10,20,30),App.Vector(130,20,30))
        self.assertEqual(ctrl.Proxy.snapshot(ctrl),snapshot)
        self.doc.recompute()
        self.assertNotEqual(ctrl.Proxy.snapshot(ctrl),snapshot)
        self.assertEqual(ctrl.ErrorMsg,'')
        self.assertEqual(first.Tip.Proxy.path_endpoints(first.Tip)[1],App.Vector(130,20,30))
        filename = Path(__file__).resolve().parents[1]/'freecad/framelab/dev/temp/assembly_contract.FCStd'
        name,ctrl_name = first.Name,ctrl.Name
        self.doc.saveAs(str(filename))
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(str(filename))
        self.doc.recompute()
        self.assertIn('ReadOnly',self.doc.getObject(name).getEditorMode('BasePath'))
        self.assertEqual(self.doc.getObject(ctrl_name).ErrorMsg,'')

    def test_transformed_assembly_batch_joint_trim_and_idle(self):
        self.assembly.Placement = App.Placement(App.Vector(20,30,40),App.Rotation(App.Vector(1,2,3),31))
        paths = [self.path((0,0,0),p) for p in ((100,0,0),(0,100,0),(0,0,100))]
        bodies = create_bodies(paths,self.profil)
        for body in bodies:
            self.assertEqual(body.getParentGeoFeatureGroup(),self.assembly)
            self.assertEqual(body.BasePathReference.getParentGeoFeatureGroup(),self.assembly)
            self.assertLess((body.getGlobalPlacement().Base-self.assembly.Placement.Base).Length,1e-6)
        ctrl = add_auto_miter_joint(bodies)
        self.assertEqual(ctrl.ErrorMsg,'')
        target = self.body((100,-30,0),(100,30,0))
        trim = add_auto_trim(bodies[0],target,clearance=1)
        self.assertEqual(trim.ErrorMsg,'')
        self.assertLess(self.world(bodies[0]).common(self.world(target)).Volume,1e-6)
        self.assertAlmostEqual(self.world(bodies[0]).distToShape(self.world(target))[0],1,places=5)
        stamps = [(b.Tip.Shape.hashCode(),b.Tip.ProcessData) for b in bodies]
        generation = ctrl.Generation
        self.doc.recompute()
        self.assertEqual(stamps,[(b.Tip.Shape.hashCode(),b.Tip.ProcessData) for b in bodies])
        self.assertEqual(ctrl.Generation,generation)
        for obj in self.doc.Objects:obj.OutListRecursive

    def test_line_tool_uses_active_native_assembly(self):
        self.assembly.Placement.Base = App.Vector(10,20,30)
        path = self.path((0,0,0),(0,0,100))
        body = create_body(path,self.profil)
        view = Gui.activeDocument().activeView()
        view.setActiveObject('assembly',self.assembly)
        view.setActiveObject('part',None)
        view.setActiveObject('pdbody',body)
        Gui.Selection.clearSelection()
        for name in ('Vertex1','Vertex2'):Gui.Selection.addSelection(path,name)
        commands.line_from_points()
        line = Gui.Selection.getSelection()[0]
        self.assertEqual(line.getParentGeoFeatureGroup(),self.assembly)
        self.assertNotIn(line,body.Group)
        self.assertEqual(line.ErrorMsg,'')
        self.assertAlmostEqual(line.Shape.Length,100)
        from freecad.framelab.gui.body_activation import activate_body
        view.setActiveObject('assembly',None)
        activate_body(body)
        self.assertEqual(view.getActiveObject('assembly'),self.assembly)
        self.assertEqual(view.getActiveObject('pdbody'),body)
        self.assembly.Placement.Base += App.Vector(10,0,0)
        self.doc.recompute()
        self.assertAlmostEqual(line.Shape.Length,100)

    def test_external_sketch_attachment_falls_back_without_cycle(self):
        sketch = self.doc.addObject('Sketcher::SketchObject','Sketch')
        sketch.addGeometry(Part.LineSegment(App.Vector(),App.Vector(0,100,0)),False)
        sketch.AttachmentSupport = [(self.assembly,[''])]
        sketch.MapMode = 'ObjectXY'
        self.doc.recompute()
        body = create_body((sketch,['Edge1']),self.profil,parent=self.assembly)
        self.assertIsNone(body.getParentGeoFeatureGroup())
        self.assertEqual(body.Tip.ErrorMsg,'')
        self.assertNotIn(body,self.assembly.Group)
        body.OutListRecursive

    def test_move_existing_body_from_part_to_assembly_and_root(self):
        part = self.doc.addObject('App::Part','OriginalPart')
        part.Placement = App.Placement(App.Vector(20,30,40),App.Rotation(App.Vector(1,2,3),25))
        self.assembly.Placement = App.Placement(App.Vector(-50,70,20),App.Rotation(App.Vector(2,1,0),37))
        body = create_body(self.path((10,20,30),(10,20,130),part),self.profil)
        before = self.world(body)
        for destination in (self.assembly,None):
            with self.subTest(destination=getattr(destination,'Name',None)):
                self.doc.openTransaction('Move Body')
                if destination:
                    destination.addObject(body)
                else:
                    self.assembly.removeObject(body)
                self.doc.recompute()
                finish_transaction(self.doc)
                self.assertEqual(body.Tip.ErrorMsg,'')
                self.assertEqual(body.BasePathReference.getParentGeoFeatureGroup(),destination)
                result = self.world(body)
                self.assertLess((result.CenterOfMass-before.CenterOfMass).Length,1e-6)
                self.assertLess(result.cut(before).Volume+before.cut(result).Volume,1e-6)
                body.OutListRecursive
        self.doc.undo()
        self.doc.recompute()
        self.assertEqual(body.getParentGeoFeatureGroup(),self.assembly)
        self.assertEqual(body.BasePathReference.getParentGeoFeatureGroup(),self.assembly)

    def test_native_solver_can_position_detached_frame_body(self):
        import JointObject
        joints = self.assembly.newObject('Assembly::JointGroup','Joints')
        first = self.body((0,0,0),(0,0,100))
        second = self.body((50,0,0),(50,0,100))
        # Explicitly hand pose ownership from BasePath attachment to Assembly.
        second.MapMode = 'Deactivated'
        ground = joints.newObject('App::FeaturePython','Ground')
        JointObject.GroundedJoint(ground,first)
        joint = joints.newObject('App::FeaturePython','Fixed')
        JointObject.Joint(joint,JointObject.JointTypes.index('Fixed'))
        joint.Reference1,joint.Reference2 = (first,['','']),(second,['',''])
        joint.Detach1 = True
        joint.Placement1 = App.Placement(App.Vector(70,0,0),App.Rotation())
        self.doc.recompute()
        self.assertEqual(self.assembly.solve(),0)
        self.doc.recompute()
        self.assertLess((second.Placement.Base-App.Vector(70,0,0)).Length,1e-6)
        self.assertEqual(second.Tip.ErrorMsg,'')
        self.assertTrue(second.Tip.Shape.isValid())
        for obj in self.doc.Objects:obj.OutListRecursive
