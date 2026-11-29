"""Automatic joint locations must follow their input paths across recomputes."""
from pathlib import Path
import json
import unittest
from unittest.mock import patch

import FreeCAD as App
import FreeCADGui as Gui
import Part
import Sketcher
from PySide import QtWidgets

from freecad.framelab.core import create_body, rectangle_profil, add_auto_miter_joint
from freecad.framelab.core.transaction import finish_transaction
from freecad.framelab.post_feature import auto_miter_joint

TEMP = Path(__file__).resolve().parents[1] / 'freecad/framelab/dev/temp'


class JointTrackingTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.doc = App.newDocument('JointTracking')
        self.doc.UndoMode = 1
        self.sketch = self.doc.addObject('Sketcher::SketchObject', 'Paths')
        for a, b in (((0, 0, 0), (0, 100, 0)), ((0, 0, 0), (100, 0, 0)),
                     ((0, 100, 0), (-100, 100, 0)), ((0, 100, 0), (-70, 40, 0))):
            self.sketch.addGeometry(Part.LineSegment(App.Vector(*a), App.Vector(*b)), False)
        self.sketch.addConstraint([
            Sketcher.Constraint('Vertical', 0), Sketcher.Constraint('Horizontal', 1),
            Sketcher.Constraint('Horizontal', 2),
            Sketcher.Constraint('Coincident', 0, 1, 1, 1),
            Sketcher.Constraint('Coincident', 0, 2, 2, 1),
            Sketcher.Constraint('Coincident', 0, 2, 3, 1),
        ])
        self.doc.recompute()
        profil = rectangle_profil(self.doc, 10, 10)
        self.bodies = []
        for point in ((0, 100, 0), (100, 0, 0), (-100, 100, 0), (-70, 40, 0)):
            for index, edge in enumerate(self.sketch.Shape.Edges):
                if (edge.Vertexes[-1].Point - App.Vector(*point)).Length < 1e-6:
                    self.bodies.append(create_body((self.sketch, ['Edge' + str(index + 1)]), profil))
                    break
            else:
                self.fail('Missing fixture edge')
        self.lower = add_auto_miter_joint(self.bodies[:2])

    def tearDown(self):
        if self.doc.Name in App.listDocuments():
            finish_transaction(self.doc, abort=True)
            App.closeDocument(self.doc.Name)
        if self.previous and self.previous.Name in App.listDocuments():
            App.setActiveDocument(self.previous.Name)

    def upper_joint(self, **kwargs):
        return add_auto_miter_joint([self.bodies[i] for i in (0, 2, 3)], **kwargs)

    def move_junction(self, y):
        self.sketch.moveGeometry(0, 2, App.Vector(0, y, 0), False)
        self.doc.recompute()

    def assert_valid(self, ctrl):
        self.assertEqual(ctrl.ErrorMsg, '')
        for feature in ctrl.Inputs:
            output = feature.getParentGeoFeatureGroup().Tip
            self.assertEqual(output.ErrorMsg, '')
            self.assertTrue(output.Shape.isValid())
            self.assertEqual(len(output.Shape.Solids), 1)
            self.assertNotIn('Invalid', output.getParentGeoFeatureGroup().State)

    def test_chained_joint_follows_shared_sketch_endpoint(self):
        ctrl = self.upper_joint()
        self.move_junction(120)
        self.assert_valid(ctrl)
        self.assertLess((ctrl.JointPoint - App.Vector(0, 120, 0)).Length, 1e-6)
        self.assertLess(self.lower.JointPoint.Length, 1e-6)
        generation = ctrl.Generation
        with patch.object(auto_miter_joint, 'solve_joint', wraps=auto_miter_joint.solve_joint) as solver:
            ctrl.touch()
            self.doc.recompute()
            solver.assert_not_called()
        self.assertEqual(ctrl.Generation, generation)

    def test_property_edits_recompute_once_after_gui_event(self):
        ctrl = self.lower
        QtWidgets.QApplication.processEvents()
        generation = ctrl.Generation
        before = [f.getParentGeoFeatureGroup().Tip.Shape.Volume for f in ctrl.Inputs]
        ctrl.JointMode = 'FirstPriority'
        ctrl.Clearance = 0.5
        self.assertEqual(ctrl.Generation, generation)
        QtWidgets.QApplication.processEvents()
        self.assertEqual(ctrl.Generation, generation + 1)
        self.assert_valid(ctrl)
        after = [f.getParentGeoFeatureGroup().Tip.Shape.Volume for f in ctrl.Inputs]
        self.assertNotEqual(before, after)
        for feature in ctrl.Inputs:
            output = feature.getParentGeoFeatureGroup().Tip
            operation = json.loads(output.ProcessData)['operations'][-1]
            self.assertEqual(operation['joint_mode'], 'FirstPriority')
            self.assertEqual(operation['clearance'], 0.5)
        QtWidgets.QApplication.processEvents()
        self.assertEqual(ctrl.Generation, generation + 1)

    def test_property_edits_respect_frozen_recomputes(self):
        ctrl = self.lower
        QtWidgets.QApplication.processEvents()
        generation = ctrl.Generation
        self.doc.RecomputesFrozen = True
        try:
            ctrl.JointMode = 'FirstPriority'
            QtWidgets.QApplication.processEvents()
            self.assertEqual(ctrl.Generation, generation)
        finally:
            self.doc.RecomputesFrozen = False
        self.doc.recompute()
        self.assertGreater(ctrl.Generation, generation)
        self.assert_valid(ctrl)

    def test_property_edit_rollback_before_gui_event_keeps_geometry(self):
        ctrl = self.lower
        QtWidgets.QApplication.processEvents()
        before = [f.getParentGeoFeatureGroup().Tip.Shape.Volume for f in ctrl.Inputs]
        generation = ctrl.Generation
        self.doc.openTransaction('Change joint mode')
        ctrl.JointMode = 'FirstPriority'
        finish_transaction(self.doc, abort=True)
        QtWidgets.QApplication.processEvents()
        self.assertEqual(str(ctrl.JointMode), 'Equal')
        self.assertEqual(ctrl.Generation, generation)
        self.assertEqual(before, [f.getParentGeoFeatureGroup().Tip.Shape.Volume for f in ctrl.Inputs])

    def test_explicit_world_point_remains_fixed(self):
        ctrl = self.upper_joint(joint_point=App.Vector(0, 100, 0))
        self.move_junction(120)
        self.assertTrue(ctrl.ErrorMsg)
        self.assertLess((ctrl.JointPoint - App.Vector(0, 100, 0)).Length, 1e-6)
        self.move_junction(100)
        self.assert_valid(ctrl)

    def test_disconnected_input_reports_error_then_recovers(self):
        ctrl = self.upper_joint()
        body = self.bodies[2]
        body.MapMode = 'Deactivated'
        pose = App.Placement(body.Placement)
        body.Placement.Base.x += 10
        self.doc.recompute()
        self.assertTrue(ctrl.ErrorMsg)
        self.assertTrue(all(f.getParentGeoFeatureGroup().Tip.Shape.isNull() for f in ctrl.Inputs))
        body.Placement = pose
        self.doc.recompute()
        self.assert_valid(ctrl)

    def test_fixed_mode_survives_restore_and_can_switch_to_automatic(self):
        ctrl = self.upper_joint(joint_point=App.Vector(0, 100, 0))
        name = ctrl.Name
        path = TEMP / 'auto_miter_fixed_point.FCStd'
        self.doc.saveAs(str(path))
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(str(path))
        self.sketch = self.doc.Paths
        self.doc.recompute()
        ctrl = self.doc.getObject(name)
        self.assertFalse(ctrl.AutoJointPoint)
        self.assertNotIn('ReadOnly', ctrl.getEditorMode('JointPoint'))
        self.move_junction(120)
        self.assertTrue(ctrl.ErrorMsg)
        ctrl.AutoJointPoint = True
        self.doc.recompute()
        self.assert_valid(ctrl)
        self.assertIn('ReadOnly', ctrl.getEditorMode('JointPoint'))
        self.assertAlmostEqual(ctrl.JointPoint.y, 120)

    def test_tracking_survives_undo_redo_and_restore(self):
        ctrl = self.upper_joint()
        name = ctrl.Name
        self.doc.openTransaction('Move common junction')
        self.move_junction(120)
        finish_transaction(self.doc)
        self.assert_valid(ctrl)
        self.doc.undo(); self.doc.recompute()
        self.assert_valid(ctrl)
        self.assertAlmostEqual(ctrl.JointPoint.y, 100)
        self.doc.redo(); self.doc.recompute()
        self.assert_valid(ctrl)
        self.assertAlmostEqual(ctrl.JointPoint.y, 120)
        path = TEMP / 'auto_miter_tracking.FCStd'
        self.doc.saveAs(str(path))
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(str(path))
        self.sketch = self.doc.Paths
        self.doc.recompute()
        ctrl = self.doc.getObject(name)
        self.move_junction(130)
        self.assert_valid(ctrl)
        self.assertAlmostEqual(ctrl.JointPoint.y, 130)

