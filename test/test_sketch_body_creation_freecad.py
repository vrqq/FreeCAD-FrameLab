"""Focused regressions for source siblings, dependency safety and initial labels."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import FreeCAD as App
import Part
import Sketcher

from freecad.framelab.core.api import create_body
from freecad.framelab.core.profil import rectangle_profil, create_profil
from freecad.framelab.core.transaction import finish_transaction
from freecad.framelab.core.subelements import subelement_shape


class SketchBodyCreationTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.doc = App.newDocument('SketchBodyCreationTest')
        self.doc.UndoMode = 1
        self.frame = self.doc.addObject('App::Part', 'Frame')
        self.frame.Placement = App.Placement(App.Vector(15, 23, 31), App.Rotation(App.Vector(1, 2, 3), 27))
        self.sketch = self.doc.addObject('Sketcher::SketchObject', 'Sketch')
        for a, b in (((0, 0), (80, 0)), ((80, 0), (80, 60)),
                     ((80, 60), (0, 60)), ((0, 60), (0, 0))):
            self.sketch.addGeometry(Part.LineSegment(App.Vector(*a, 0), App.Vector(*b, 0)), False)
        self.sketch.AttachmentSupport = [(self.frame, ('',))]
        self.sketch.MapMode = 'ObjectXY'
        self.doc.recompute()
        self.profil = rectangle_profil(self.doc, 10, 10)

    def tearDown(self):
        finish_transaction(self.doc, abort=True)
        App.closeDocument(self.doc.Name)
        if self.previous and self.previous.Name in App.listDocuments():
            App.setActiveDocument(self.previous.Name)

    def check_body(self, body):
        self.assertEqual(body.Tip.ErrorMsg, '')
        self.assertTrue(body.Shape.isValid())
        self.assertEqual(len(body.Shape.Solids), 1)
        edge = self.sketch.Shape.getElement('Edge4')
        self.assertAlmostEqual(body.Shape.Volume, 100 * edge.Length, places=4)
        parent = self.sketch.getParentGeoFeatureGroup()
        middle = edge.CenterOfMass
        if parent:
            middle = parent.getGlobalPlacement().multVec(middle)
        actual = body.getGlobalPlacement().multVec(body.Tip.Shape.CenterOfMass)
        self.assertLess((middle - actual).Length, 1e-5)
        for obj in (self.frame, self.sketch, body, body.Tip):
            obj.OutListRecursive
        self.assertEqual(body.BasePath, self.sketch)
        source, names = body.BasePathReference.BasePath
        self.assertLess((subelement_shape(source, names[0]).CenterOfMass-edge.CenterOfMass).Length, 1e-7)

    def test_reproduce_native_cycle_then_create_at_root_and_follow_attachment(self):
        # Demonstrate the original failure without changing the source Sketch.
        probe = self.doc.addObject('PartDesign::Body', 'CycleProbe')
        probe.addProperty('App::PropertyLinkSubGlobal', 'BasePath')
        probe.BasePath = (self.sketch, ['Edge4'])
        self.frame.addObject(probe)
        try:
            with self.assertRaisesRegex(Exception, 'cyclic dependency'):
                probe.OutListRecursive
        finally:
            self.frame.removeObject(probe)
            self.doc.removeObject(probe.Name)
        body = create_body((self.sketch, ['Edge4']), self.profil, parent=self.frame)
        self.assertIsNone(body.getParentGeoFeatureGroup())
        self.check_body(body)
        self.frame.Placement = App.Placement(App.Vector(-45, 10, 70), App.Rotation(App.Vector(1, 1, 0), 48))
        self.doc.recompute()
        self.check_body(body)
        self.assertEqual(self.sketch.AttachmentSupport[0][0], self.frame)
        self.assertEqual(str(self.sketch.MapMode), 'ObjectXY')

    def test_unsafe_parent_falls_directly_to_root_and_undo(self):
        outer = self.doc.addObject('App::Part', 'Assembly')
        outer.Placement.Base = App.Vector(100, -20, 30)
        outer.addObject(self.frame)
        self.doc.recompute()
        names = [o.Name for o in self.doc.Objects]
        body = create_body((self.sketch, ['Edge4']), self.profil, parent=self.frame)
        self.assertIsNone(body.getParentGeoFeatureGroup())
        self.check_body(body)
        self.doc.undo()
        self.doc.recompute()
        self.assertEqual([o.Name for o in self.doc.Objects], names)
        self.assertEqual(outer.Group, [self.frame])
        self.assertEqual(self.sketch.AttachmentSupport[0][0], self.frame)

    def test_default_parent_keeps_contained_sketch(self):
        self.sketch.MapMode = 'Deactivated'
        self.sketch.AttachmentSupport = []
        self.frame.addObject(self.sketch)
        self.doc.recompute()
        body = create_body((self.sketch, ['Edge4']), self.profil)
        self.assertEqual(body.getParentGeoFeatureGroup(), self.frame)
        self.check_body(body)

    def test_default_root_ignores_active_part(self):
        import FreeCADGui as Gui
        Gui.activeDocument().activeView().setActiveObject('part', self.frame)
        body = create_body((self.sketch, ['Edge4']), self.profil)
        self.assertIsNone(body.getParentGroup())
        self.check_body(body)

    def test_gui_command_does_not_pass_active_part(self):
        import FreeCADGui as Gui
        from freecad.framelab.gui import commands, panels
        Gui.activeDocument().activeView().setActiveObject('part', self.frame)
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(self.sketch, 'Edge4')
        control = SimpleNamespace(showDialog=Mock())
        with patch.object(Gui, 'Control', control), patch.object(panels, 'CreateBodyPanel') as panel:
            commands.create()
        panel.assert_called_once_with((self.sketch, ['Edge4']))
        control.showDialog.assert_called_once_with(panel.return_value)

    def test_failed_insertion_removes_partial_membership(self):
        from freecad.framelab.core import api
        group = self.doc.addObject('App::DocumentObjectGroup', 'RejectingFolder')

        def reject(body):
            group.addObject(body)
            raise RuntimeError('Container rejected insertion')

        parent = SimpleNamespace(addObject=reject, removeObject=group.removeObject)
        # Read actual membership after the partially successful native insertion.
        type_with_group = type('RejectingParent', (), {
            'Group': property(lambda obj: group.Group),
            'addObject': staticmethod(parent.addObject),
            'removeObject': staticmethod(parent.removeObject),
        })
        with patch.object(api, '_creation_parent', return_value=type_with_group()):
            body = create_body((self.sketch, ['Edge4']), self.profil)
        self.assertEqual(group.Group, [])
        self.assertIsNone(body.getParentGeoFeatureGroup())
        self.assertIsNone(body.getParentGroup())
        self.check_body(body)

    def test_plain_group_inside_transformed_part(self):
        self.sketch.MapMode = 'Deactivated'
        self.sketch.AttachmentSupport = []
        group = self.doc.addObject('App::DocumentObjectGroup', 'Folder')
        self.frame.addObject(group)
        group.addObject(self.sketch)
        self.doc.recompute()
        body = create_body((self.sketch, ['Edge4']), self.profil)
        self.assertEqual(body.getParentGroup(), group)
        self.assertEqual(body.getParentGeoFeatureGroup(), self.frame)
        self.check_body(body)

    def test_sketch_inside_body_falls_to_document_root(self):
        self.sketch.MapMode = 'Deactivated'
        self.sketch.AttachmentSupport = []
        source_body = self.doc.addObject('PartDesign::Body', 'SourceBody')
        self.frame.addObject(source_body)
        source_body.addObject(self.sketch)
        self.doc.recompute()
        body = create_body((self.sketch, ['Edge4']), self.profil)
        self.assertIsNone(body.getParentGroup())
        self.check_body(body)

    def test_material_label_is_initialized_only_once(self):
        self.profil.MaterialCategory = 'Aluminum'
        body = create_body((self.sketch, ['Edge4']), self.profil)
        self.assertEqual(body.Label, 'ALU')
        self.assertEqual(body.Name, 'ProfileBody')
        steel = rectangle_profil(self.doc, 10, 10, material_category='Steel')
        body.Tip.Profil = steel
        self.doc.recompute()
        self.assertEqual(body.Label, 'ALU')
        self.check_body(body)
        body.Label = 'My beam'
        body.Tip.Profil = self.profil
        self.profil.MaterialCategory = 'Wood'
        self.doc.recompute()
        self.assertEqual(body.Label, 'My beam')
        self.check_body(body)
        other = create_body((self.sketch, ['Edge4']), steel)
        self.assertEqual(other.Label, 'Steel')

    def test_live_profile_dependency_also_avoids_container_cycle(self):
        # The path is independent; here the SECTION's source depends on Frame.
        section = self.doc.addObject('Sketcher::SketchObject', 'Section')
        section.addGeometry(Part.Circle(App.Vector(), App.Vector(0, 0, 1), 5), False)
        section.AttachmentSupport = [(self.frame, ('',))]
        section.MapMode = 'ObjectXY'
        self.doc.recompute()
        profil = create_profil(self.doc, section)
        line = self.doc.addObject('Part::Feature', 'Line')
        line.Shape = Part.makeLine(App.Vector(), App.Vector(0, 0, 80))
        body = create_body(line, profil, parent=self.frame)
        self.assertIsNone(body.getParentGeoFeatureGroup())
        self.assertEqual(body.Tip.ErrorMsg, '')
        self.assertTrue(body.Shape.isValid())
        body.OutListRecursive
        self.assertEqual(profil.Source, section)
