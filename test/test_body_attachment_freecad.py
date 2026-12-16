"""Focused native BasePath attachment and coordinate-system regressions."""
import unittest
from pathlib import Path

import FreeCAD as App
import Part

from freecad.framelab.core import (create_body, rectangle_profil, add_auto_trim,
                                  add_auto_miter_joint, add_miter)
from freecad.framelab.core.transaction import finish_transaction


def world(body):
    shape = body.Tip.Shape.copy()
    shape.Placement = body.getGlobalPlacement().multiply(shape.Placement)
    return shape


class AttachmentTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.doc = App.newDocument('BodyAttachmentTest')
        self.doc.UndoMode = 1
        self.profil = rectangle_profil(self.doc, 10, 20)

    def tearDown(self):
        finish_transaction(self.doc, abort=True)
        App.closeDocument(self.doc.Name)
        if self.previous:
            App.setActiveDocument(self.previous.Name)

    def body(self, start, end, *, source_parent=None, parent=None):
        path = self.doc.addObject('Part::Feature', 'Path')
        path.Shape = Part.makeLine(App.Vector(*start), App.Vector(*end))
        if source_parent:
            source_parent.addObject(path)
        return create_body(path, self.profil, parent=parent)

    def same(self, first, second):
        self.assertTrue(first.isValid() and second.isValid())
        self.assertAlmostEqual(first.Volume, second.Volume, places=4)
        self.assertLess((first.CenterOfMass-second.CenterOfMass).Length, 1e-6)
        self.assertLess(first.cut(second).Volume + second.cut(first).Volume, 1e-5)

    def test_placement_local_geometry_path_changes_offset_and_idle(self):
        body = self.body((20,30,40),(20,30,140))
        self.assertEqual(body.BasePathReference.getParentGeoFeatureGroup(), body)
        self.assertEqual(body.getTypeIdOfProperty('BasePathReference'), 'App::PropertyLinkChild')
        self.assertIn(body.BasePathReference, body.Group)
        self.assertNotIn('BaseFeature', body.BasePathReference.PropertiesList)
        self.assertEqual(body.Placement.Base, App.Vector(20,30,40))
        self.assertLess((body.Placement.Rotation.multVec(App.Vector(0,0,1))-App.Vector(0,0,1)).Length,1e-6)
        self.assertAlmostEqual(body.Tip.Shape.BoundBox.ZMin,0)
        self.assertAlmostEqual(body.Tip.Shape.BoundBox.ZMax,100)
        self.assertLess((world(body).CenterOfMass-App.Vector(20,30,90)).Length,1e-6)
        body.BasePath.Shape=Part.makeLine(App.Vector(40,50,60),App.Vector(40,170,60))
        self.doc.recompute()
        self.assertLess((body.Placement.Base-App.Vector(40,50,60)).Length,1e-6)
        self.assertLess((world(body).CenterOfMass-App.Vector(40,110,60)).Length,1e-6)
        before=world(body).CenterOfMass
        body.AttachmentOffset.Base=App.Vector(0,0,5)
        self.doc.recompute()
        self.assertLess((world(body).CenterOfMass-before-App.Vector(0,5,0)).Length,1e-6)
        stamp=body.Tip.Shape.hashCode()
        self.doc.recompute()
        self.assertEqual(body.Tip.Shape.hashCode(),stamp)
        self.assertFalse(body.Tip.ErrorMsg)
        body.OutListRecursive
        body.MapMode='Deactivated'
        body.Placement.Base+=App.Vector(1,2,3)
        pose=App.Placement(body.Placement)
        self.doc.recompute()
        self.assertEqual(body.Placement,pose)

    def test_grouped_body_owns_reference_and_whole_body_deletion_leaves_no_helper(self):
        part = self.doc.addObject('App::Part', 'Frame')
        group = self.doc.addObject('App::DocumentObjectGroup', 'Profiles')
        part.addObject(group)
        path = self.doc.addObject('Part::Feature', 'Path')
        path.Shape = Part.makeLine(App.Vector(), App.Vector(0, 0, 100))
        group.addObject(path)
        body = create_body(path, self.profil)
        reference_name = body.BasePathReference.Name
        self.assertEqual(body.BasePathReference.getParentGeoFeatureGroup(), body)
        self.assertNotIn(body.BasePathReference, group.Group)
        self.assertNotIn(body.BasePathReference, part.Group)
        self.assertEqual(body.Tip.ErrorMsg, '')
        miter = add_miter(body, extension=-5)
        self.assertNotIn('BaseFeature', body.BasePathReference.PropertiesList)
        self.assertEqual(miter.BaseFeature.FeatureType, 'Init')
        body.removeObjectsFromDocument()
        self.doc.removeObject(body.Name)
        self.assertIsNone(self.doc.getObject(reference_name))

    def test_different_parent_parts_and_source_retarget(self):
        first=self.doc.addObject('App::Part','First')
        second=self.doc.addObject('App::Part','Second')
        first.Placement=App.Placement(App.Vector(100,20,30),App.Rotation(App.Vector(1,2,3),35))
        second.Placement=App.Placement(App.Vector(-20,50,10),App.Rotation(App.Vector(1,0,0),20))
        body=self.body((20,30,40),(20,30,140),source_parent=first,parent=second)
        def check():
            expected=first.getGlobalPlacement().multVec(App.Vector(20,30,90))
            self.assertLess((world(body).CenterOfMass-expected).Length,1e-6)
            start=first.getGlobalPlacement().multVec(App.Vector(20,30,40))
            self.assertLess((body.getGlobalPlacement().Base-start).Length,1e-6)
        check()
        first.Placement.Base+=App.Vector(20,0,0)
        second.Placement.Base+=App.Vector(0,15,0)
        self.doc.recompute()
        check()
        path=self.doc.addObject('Part::Feature','NewPath')
        path.Shape=Part.makeLine(App.Vector(80,90,100),App.Vector(80,90,130))
        body.AttachmentSupport=[(path,[''])]
        self.doc.recompute()
        self.assertLess((world(body).CenterOfMass-App.Vector(80,90,115)).Length,1e-6)
        for obj in (first,second,body,body.Tip,body.BasePathReference):obj.OutListRecursive


    def test_joint_and_trim_use_attached_body_coordinates(self):
        members=[self.body((20,30,40),end) for end in ((120,30,40),(20,130,40),(20,30,140))]
        ctrl=add_auto_miter_joint(members)
        self.assertEqual(ctrl.ErrorMsg,'')
        for body in members:self.assertEqual(body.Tip.ErrorMsg,'')
        shapes=[world(b) for b in members]
        for i in range(3):
            for j in range(i):self.assertLess(shapes[i].common(shapes[j]).Volume,1e-5)
        generation=ctrl.Generation
        self.doc.recompute()
        self.assertEqual(ctrl.Generation,generation)
        target=self.body((120,0,40),(120,90,40))
        trim=add_auto_trim(members[0],target,clearance=1)
        self.assertEqual(trim.ErrorMsg,'')
        result=world(members[0]); tool=world(target)
        self.assertLess(result.common(tool).Volume,1e-5)
        self.assertAlmostEqual(result.distToShape(tool)[0],1,places=5)

    def test_save_restore_and_offset_edits(self):
        body=self.body((20,30,40),(20,30,140))
        name=body.Name
        before=world(body)
        filename=Path('/Users/vrqq/workingdir/FreeCAD-FrameLab/freecad/framelab/dev/temp/body_attachment.FCStd')
        self.doc.saveAs(str(filename))
        App.closeDocument(self.doc.Name)
        self.doc=App.openDocument(str(filename))
        self.doc.recompute()
        body=self.doc.getObject(name)
        self.assertEqual(body.getTypeIdOfProperty('BasePathReference'), 'App::PropertyLinkChild')
        self.assertEqual(body.BasePathReference.getParentGeoFeatureGroup(), body)
        self.assertEqual(body.Group[:2], [body.BasePathReference, body.Tip])
        self.same(world(body),before)
        body.AttachmentOffset.Base.z=10
        self.doc.recompute()
        self.assertLess((world(body).CenterOfMass-before.CenterOfMass-App.Vector(0,0,10)).Length,1e-6)

    def test_chained_joints_preserve_planar_caps(self):
        first=self.body((20,30,40),(120,30,40))
        second=self.body((20,30,40),(20,130,40))
        third=self.body((120,30,40),(120,130,40))
        start=add_auto_miter_joint([first,second])
        end=add_auto_miter_joint([first,third])
        self.assertEqual(start.ErrorMsg,'')
        self.assertEqual(end.ErrorMsg,'')
        for body in (first,second,third):
            self.assertEqual(body.Tip.ErrorMsg,'')
            self.assertTrue(world(body).isValid())
            self.assertTrue(any(isinstance(f.Surface,Part.Plane) for f in body.Tip.Shape.Faces))
        self.assertLess(world(first).common(world(second)).Volume,1e-5)
        self.assertLess(world(first).common(world(third)).Volume,1e-5)
