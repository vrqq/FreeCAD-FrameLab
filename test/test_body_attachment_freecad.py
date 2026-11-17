"""Focused native BasePath attachment and coordinate-system regressions."""
import unittest
from pathlib import Path

import FreeCAD as App
import FreeCADGui as Gui
import Part

from freecad.framelab.core import (create_body, rectangle_profil, add_miter, add_auto_trim,
                                  add_auto_miter_joint, attach_bodies)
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

    def body(self, start, end, *, source_parent=None, parent=None, attach=True):
        path = self.doc.addObject('Part::Feature', 'Path')
        path.Shape = Part.makeLine(App.Vector(*start), App.Vector(*end))
        if source_parent:
            source_parent.addObject(path)
        return create_body(path, self.profil, parent=parent, attach=attach)

    def same(self, first, second):
        self.assertTrue(first.isValid() and second.isValid())
        self.assertAlmostEqual(first.Volume, second.Volume, places=4)
        self.assertLess((first.CenterOfMass-second.CenterOfMass).Length, 1e-6)
        self.assertLess(first.cut(second).Volume + second.cut(first).Volume, 1e-5)

    def test_placement_local_geometry_path_changes_offset_and_idle(self):
        body = self.body((20,30,40),(20,30,140))
        self.assertEqual(body.Placement.Base, App.Vector(20,30,40))
        self.assertLess((body.Placement.Rotation.multVec(App.Vector(0,0,1))-App.Vector(0,0,1)).Length,1e-6)
        self.assertAlmostEqual(body.Tip.Shape.BoundBox.ZMin,0)
        self.assertAlmostEqual(body.Tip.Shape.BoundBox.ZMax,100)
        self.assertLess((world(body).CenterOfMass-App.Vector(20,30,90)).Length,1e-6)
        body.BasePath[0].Shape=Part.makeLine(App.Vector(40,50,60),App.Vector(40,170,60))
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
        body.BasePath=(path,[''])
        self.doc.recompute()
        self.assertLess((world(body).CenterOfMass-App.Vector(80,90,115)).Length,1e-6)
        for obj in (first,second,body,body.Tip,body.BasePathReference):obj.OutListRecursive

    def test_legacy_migration_keeps_miter_world_shape_and_undo(self):
        body=self.body((20,30,40),(20,30,140),attach=False)
        body.Placement=App.Placement(App.Vector(7,8,9),App.Rotation(App.Vector(1,2,3),15))
        add_miter(body,extension=5,plane_normal=App.Vector(1,0,1))
        before=world(body)
        count=self.doc.UndoCount
        attach_bodies([body])
        self.same(world(body),before)
        self.assertEqual(self.doc.UndoCount,count+1)
        self.doc.undo();self.doc.recompute()
        self.same(world(body),before)
        self.assertNotIn('BasePathReference',body.PropertiesList)
        self.doc.redo();self.doc.recompute()
        self.same(world(body),before)
        self.assertIn('BasePathReference',body.PropertiesList)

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
        target=self.body((90,0,40),(90,90,40))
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
        self.same(world(body),before)
        body.AttachmentOffset.Base.z=10
        self.doc.recompute()
        self.assertLess((world(body).CenterOfMass-before.CenterOfMass-App.Vector(0,0,10)).Length,1e-6)

    def test_chained_joints_preserve_planar_caps_and_migrate(self):
        for attached in (False, True):
            with self.subTest(attached=attached):
                first=self.body((20,30,40),(120,30,40),attach=attached)
                second=self.body((20,30,40),(20,130,40),attach=attached)
                third=self.body((120,30,40),(120,130,40),attach=attached)
                start=add_auto_miter_joint([first,second])
                self.assertEqual(start.ErrorMsg,'')
                self.assertTrue(any(isinstance(f.Surface,Part.Plane) for f in first.Tip.Shape.Faces))
                end=add_auto_miter_joint([first,third])
                self.assertEqual(end.ErrorMsg,'')
                bodies=[first,second,third]
                for body in bodies:
                    self.assertEqual(body.Tip.ErrorMsg,'')
                    self.assertTrue(world(body).isValid())
                before=[world(body) for body in bodies]
                if not attached:
                    attach_bodies(bodies)
                    self.assertEqual(start.ErrorMsg,'')
                    self.assertEqual(end.ErrorMsg,'')
                    for body,shape in zip(bodies,before):self.same(world(body),shape)
                self.assertLess(world(first).common(world(second)).Volume,1e-5)
                self.assertLess(world(first).common(world(third)).Volume,1e-5)

    def test_migration_preserves_native_link_instances(self):
        body=self.body((20,30,40),(20,30,140),attach=False)
        body.Placement=App.Placement(App.Vector(7,8,9),App.Rotation(App.Vector(1,2,3),15))
        copies=[]
        for transform in (False,True):
            link=self.doc.addObject('App::Link','Instance')
            link.setLink(body)
            link.LinkTransform=transform
            link.LinkPlacement=App.Placement(App.Vector(200,100,50),App.Rotation(App.Vector(0,1,0),30))
            copies.append(link)
        self.doc.recompute()
        before=[link.Shape.copy() for link in copies]
        attach_bodies([body])
        for link,shape in zip(copies,before):self.same(link.Shape,shape)

    def test_migration_joint_and_trim_preserves_entire_chain(self):
        first=self.body((20,30,40),(120,30,40),attach=False)
        second=self.body((20,30,40),(20,130,40),attach=False)
        ctrl=add_auto_miter_joint([first,second])
        target=self.body((90,0,40),(90,90,40),attach=False)
        add_auto_trim(first,target,clearance=1)
        bodies=[first,second,target]
        before=[world(b) for b in bodies]
        attach_bodies(bodies)
        self.assertEqual(ctrl.ErrorMsg,'')
        for body,shape in zip(bodies,before):self.same(world(body),shape)

    def test_stale_path_is_rejected_without_mutating_document(self):
        body=self.body((20,30,40),(20,30,140),attach=False)
        old=world(body)
        body.BasePath[0].Shape=Part.makeLine(App.Vector(50,60,70),App.Vector(50,60,170))
        names=[o.Name for o in self.doc.Objects]
        with self.assertRaisesRegex(ValueError,'BasePath changed'):
            attach_bodies([body])
        self.assertEqual([o.Name for o in self.doc.Objects],names)
        self.same(world(body),old)
