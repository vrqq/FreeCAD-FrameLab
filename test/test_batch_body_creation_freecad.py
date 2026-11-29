"""Targeted shared Init panel, multi-path selection and atomic batch tests."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import FreeCAD as App
import FreeCADGui as Gui
import Part
import Sketcher

from freecad.framelab.core import create_body, create_bodies, rectangle_profil
from freecad.framelab.core.api import default_reference_direction
from freecad.framelab.core.transaction import finish_transaction
from freecad.framelab.gui import commands, panels


class BatchBodyTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.selection = [(s.Object, list(s.SubElementNames)) for s in Gui.Selection.getSelectionEx()]
        self.doc = App.newDocument('FrameLabBatchTest')
        self.doc.UndoMode = 1
        self.part = self.doc.addObject('App::Part', 'Frame')
        self.sketch = self.doc.addObject('Sketcher::SketchObject', 'Paths')
        self.part.addObject(self.sketch)
        for end in ((100, 0, 0), (0, 100, 0), (0, 0, 100)):
            # Sketch is planar, so use two Sketch edges and a separate 3D Line.
            if end[2] == 0:
                self.sketch.addGeometry(Part.LineSegment(App.Vector(), App.Vector(*end)), False)
        self.line = self.doc.addObject('Part::Feature', 'Line')
        self.line.Shape = Part.makeLine(App.Vector(), App.Vector(0, 0, 100))
        self.doc.recompute()
        self.paths = [(self.sketch, ['Edge1']), (self.sketch, ['Edge2']), (self.line, [''])]
        self.profil = rectangle_profil(self.doc, 10, 12)

    def tearDown(self):
        Gui.Control.closeDialog()
        finish_transaction(self.doc, abort=True)
        App.closeDocument(self.doc.Name)
        if self.previous:
            App.setActiveDocument(self.previous.Name)
        Gui.Selection.clearSelection()
        for obj, names in self.selection:
            for name in names or ['']:
                Gui.Selection.addSelection(obj, name)

    def panel(self):
        panel = panels.CreateBodyPanel(self.paths)
        Gui.Control.showDialog(panel)
        panel.profil_selector.path.setText(self.profil.Name)
        return panel

    def test_batch_shared_parameters_preview_commit_and_one_undo(self):
        original = [o.Name for o in self.doc.Objects]
        count = self.doc.UndoCount
        panel = self.panel()
        panel.profil_selector.resolve()
        panel.alignment.setCurrentText('bottom_left')
        panel.offset[0].setValue(2)
        panel.offset[1].setValue(-3)
        panel.angle.setValue(27)
        with patch.object(panels, 'create_bodies', wraps=create_bodies) as create:
            self.assertTrue(panel.preview(), panel.message.text())
            names = [b.Name for b in panel.bodies]
            panel.angle.setValue(35)
            self.assertTrue(panel.accept())
            self.assertEqual(create.call_count, 1)
        self.assertEqual(len(panel.bodies), 3)
        self.assertEqual(Gui.Selection.getSelection(), panel.bodies)
        self.assertEqual([b.Name for b in panel.bodies], names)
        for body in panel.bodies:
            init = body.Tip
            self.assertEqual(init.Profil, self.profil)
            self.assertEqual(init.AlignID, 'bottom_left')
            self.assertEqual(init.XYOffset, App.Vector(2, -3, 0))
            self.assertEqual(init.Angle.Value, 35)
            self.assertEqual(init.ReferenceDirection, default_reference_direction(body))
            self.assertEqual(init.ErrorMsg, '')
            self.assertTrue(body.Shape.isValid())
            self.assertAlmostEqual(body.Shape.Volume, 12000, places=4)
            body.OutListRecursive
        self.assertEqual(panel.bodies[0].getParentGeoFeatureGroup(), self.part)
        self.assertEqual(panel.bodies[1].getParentGeoFeatureGroup(), self.part)
        self.assertIsNone(panel.bodies[2].getParentGeoFeatureGroup())
        self.assertEqual(self.doc.UndoCount, count + 1)
        self.doc.undo()
        self.doc.recompute()
        self.assertEqual([o.Name for o in self.doc.Objects], original)
        self.doc.redo()
        self.doc.recompute()
        self.assertTrue(all(self.doc.getObject(n).Shape.isValid() for n in names))

    def test_cancel_and_failure_roll_back_assets_and_all_bodies(self):
        original = [o.Name for o in self.doc.Objects]
        panel = self.panel()
        panel.profil_selector.path.setText('apas/ALU_P6_2020')
        panel.auto_reference.setChecked(False)
        panel.reference[0].setValue(1)
        panel.reference[1].setValue(0)
        panel.reference[2].setValue(0)  # Invalid for one member of the batch.
        self.assertFalse(panel.preview())
        self.assertEqual([o.Name for o in self.doc.Objects], original)
        panel.reference[1].setValue(1)
        self.assertTrue(panel.preview(), panel.message.text())
        self.assertEqual(len(panel.bodies), 3)
        panel.reject()
        self.assertEqual([o.Name for o in self.doc.Objects], original)
        self.assertIsNone(App.getActiveTransaction())

    def test_batch_default_reference_and_section_orientation_match_individual_creation(self):
        self.part.Placement = App.Placement(App.Vector(20, 30, 40),
                                             App.Rotation(App.Vector(1, 2, 3), 37))
        self.doc.recompute()
        individual = [create_body(path, self.profil) for path in self.paths]
        batch = create_bodies(self.paths, self.profil)
        self.assertEqual({tuple(b.Tip.ReferenceDirection) for b in batch}, {(1, 0, 0), (0, 1, 0)})
        for one, many in zip(individual, batch):
            self.assertEqual(many.Tip.ReferenceDirection, one.Tip.ReferenceDirection)
            a = one.Tip.Shape.transformed(one.getGlobalPlacement().toMatrix(), True)
            b = many.Tip.Shape.transformed(many.getGlobalPlacement().toMatrix(), True)
            self.assertAlmostEqual(a.common(b).Volume, a.Volume, places=5)

    def test_panel_manual_override_and_return_to_defaults_preserve_preview_bodies(self):
        panel = self.panel()
        self.assertTrue(panel.auto_reference.isChecked())
        self.assertTrue(all(not field.isEnabled() for field in panel.reference))
        self.assertTrue(panel.preview(), panel.message.text())
        names = [body.Name for body in panel.bodies]
        panel.auto_reference.setChecked(False)
        for field, value in zip(panel.reference, (1, 2, 3)):
            field.setValue(value)
        self.assertTrue(panel.preview(), panel.message.text())
        self.assertTrue(all(body.Tip.ReferenceDirection == App.Vector(1, 2, 3) for body in panel.bodies))
        panel.auto_reference.setChecked(True)
        self.assertTrue(panel.accept())
        self.assertEqual([body.Name for body in panel.bodies], names)
        for body in panel.bodies:
            self.assertEqual(body.Tip.ReferenceDirection, default_reference_direction(body))
            self.assertEqual(body.Tip.ErrorMsg, '')

    def test_explicit_batch_reference_is_still_shared(self):
        reference = App.Vector(1, 2, 3)
        bodies = create_bodies(self.paths, self.profil, reference_direction=reference)
        self.assertTrue(all(b.Tip.ReferenceDirection == reference and not b.Tip.ErrorMsg for b in bodies))

    def test_selection_expands_sketch_edges_and_multiple_objects(self):
        Gui.Selection.clearSelection()
        for obj, names in self.paths:
            Gui.Selection.addSelection(obj, names[0])
        control = SimpleNamespace(showDialog=Mock())
        with patch.object(Gui, 'Control', control), patch.object(panels, 'CreateBodyPanel') as panel:
            commands.create()
        panel.assert_called_once_with(self.paths)
        control.showDialog.assert_called_once_with(panel.return_value)

    def test_invalid_path_and_duplicate_paths_are_atomic(self):
        bad = self.doc.addObject('Part::Feature', 'Circle')
        bad.Shape = Part.makeCircle(10)
        original = [o.Name for o in self.doc.Objects]
        with self.assertRaises(ValueError):
            create_bodies(self.paths + [(bad, [''])], self.profil)
        self.assertEqual([o.Name for o in self.doc.Objects], original)
        bodies = create_bodies(self.paths + [self.paths[0], (self.line, ['Edge1'])], self.profil)
        self.assertEqual(len(bodies), 3)
        self.assertTrue(all(not b.Tip.ErrorMsg for b in bodies))

    def test_transformed_batch_recomputes_once(self):
        import _lsprof
        self.part.Placement = App.Placement(App.Vector(20, 30, 40),
                                             App.Rotation(App.Vector(1, 2, 3), 37))
        self.doc.recompute()
        profiler = _lsprof.Profiler()
        profiler.enable()
        try:
            bodies = create_bodies(self.paths, self.profil)
        finally:
            profiler.disable()
        recomputes = sum(s.callcount for s in profiler.getstats()
                         if isinstance(s.code, str) and "'recompute' of 'App.Document'" in s.code)
        self.assertEqual(recomputes, 1)
        for body, (source, names) in zip(bodies, self.paths):
            edge = source.Shape.getElement(names[0]) if names[0] else source.Shape
            expected = edge.CenterOfMass
            scope = source.getParentGeoFeatureGroup()
            if scope:
                expected = scope.getGlobalPlacement().multVec(expected)
            actual = body.getGlobalPlacement().multVec(body.Tip.Shape.CenterOfMass)
            self.assertLess((actual - expected).Length, 1e-6)

    def test_create_and_edit_share_init_controls_and_preserve_label(self):
        panel = self.panel()
        title = panel.form.windowTitle()
        self.assertTrue(panel.accept())
        body = panel.bodies[0]
        label = body.Label
        edit = panels.EditPanel(body.Tip)
        Gui.Control.showDialog(edit)
        self.assertEqual(title, edit.form.windowTitle())
        self.assertIs(panel.init_fields.__func__, edit.init_fields.__func__)
        self.assertIs(panel.init_properties.__func__, edit.init_properties.__func__)
        edit.profil_selector.path.setText('apas/ALU_P6_2020')
        self.assertTrue(edit.accept())
        self.assertEqual(body.Label, label)
