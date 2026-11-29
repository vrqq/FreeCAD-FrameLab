"""Targeted recompute-cache correctness; run inside FreeCAD, not the full suite."""
from pathlib import Path
import unittest
from unittest.mock import patch

import FreeCAD as App
import FreeCADGui as Gui
import Part
import Sketcher

from freecad.framelab.core import create_body, rectangle_profil, add_auto_trim, add_miter, add_auto_miter_joint
from freecad.framelab.core.transaction import finish_transaction
from freecad.framelab.post_feature import auto_miter_joint


class RecomputeTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.previous_edit = Gui.getDocument(self.previous.Name).getInEdit() if self.previous else None
        self.doc = App.newDocument('RecomputeRegression')
        self.doc.UndoMode = 1
        self.sketch = self.doc.addObject('Sketcher::SketchObject', 'Paths')
        for a, b in (((0, 0, 0), (0, 50, 0)), ((-20, 50, 0), (20, 50, 0)),
                     ((0, 0, 0), (100, 0, 0))):
            self.sketch.addGeometry(Part.LineSegment(App.Vector(*a), App.Vector(*b)), False)
        self.doc.recompute()
        self.profil = rectangle_profil(self.doc, 10, 10)
        self.stock = create_body(self.path_to((0, 50, 0)), self.profil)
        self.target = create_body(self.path_to((20, 50, 0)), rectangle_profil(self.doc, 20, 20))

    def path_to(self, end):
        for index, edge in enumerate(self.sketch.Shape.Edges):
            if (edge.Vertexes[-1].Point - App.Vector(*end)).Length < 1e-7:
                return self.sketch, ['Edge' + str(index + 1)]
        self.fail('Missing test edge')

    def tearDown(self):
        finish_transaction(self.doc, abort=True)
        App.closeDocument(self.doc.Name)
        if self.previous:
            App.setActiveDocument(self.previous.Name)
            self.assertEqual(Gui.getDocument(self.previous.Name).getInEdit(), self.previous_edit)

    def unrelated_line(self):
        self.sketch.addGeometry(Part.LineSegment(App.Vector(200, 200, 0), App.Vector(230, 200, 0)), False)
        self.doc.recompute()

    def test_unrelated_sketch_edge_and_forced_touch_skip_all_geometry(self):
        third = create_body(self.path_to((100, 0, 0)), self.profil)
        ctrl = add_auto_miter_joint([self.stock, third])
        trim = add_auto_trim(self.stock, self.target, clearance=1)
        features = [o for o in self.doc.Objects if getattr(o, 'FeatureType', '')]
        stamps = [(o.Shape.hashCode(), o.ProcessData) for o in features]
        with patch.object(auto_miter_joint, 'solve_joint', wraps=auto_miter_joint.solve_joint) as solver:
            with patch.object(trim.Proxy, 'compute', wraps=trim.Proxy.compute) as compute:
                self.unrelated_line()
                for obj in features + [ctrl]:
                    obj.touch()
                self.doc.recompute()
                compute.assert_not_called()
            solver.assert_not_called()
        self.assertEqual(stamps, [(o.Shape.hashCode(), o.ProcessData) for o in features])

    def test_real_edge_parameter_and_profile_changes_invalidate(self):
        init = self.stock.Tip
        self.sketch.addConstraint(Sketcher.Constraint('Distance', 0, 120.0))
        self.doc.recompute()
        self.assertAlmostEqual(init.Shape.Volume, 12000, places=4)
        miter = add_miter(self.stock, extension=5)
        self.assertAlmostEqual(miter.Shape.Volume, 12500, places=4)
        miter.Extension = 8
        self.doc.recompute()
        self.assertAlmostEqual(miter.Shape.Volume, 12800, places=4)
        init.Profil = rectangle_profil(self.doc, 20, 10)
        self.doc.recompute()
        self.assertAlmostEqual(miter.Shape.Volume, 25600, places=4)
        self.assertEqual(miter.ErrorMsg, '')

    def test_target_pose_clearance_error_and_recovery(self):
        trim = add_auto_trim(self.stock, self.target, clearance=1)
        self.assertAlmostEqual(trim.Shape.Volume, 3900, places=3)
        self.target.MapMode = 'Deactivated'
        self.target.Placement.Base.y += 10
        self.sketch.moveGeometry(0, 2, App.Vector(0,60,0), False)
        self.doc.recompute()
        self.assertAlmostEqual(trim.Shape.Volume, 4900, places=3)
        trim.Clearance = 2
        self.doc.recompute()
        self.assertAlmostEqual(trim.Shape.Volume, 4800, places=3)
        trim.Clearance = 1000
        self.doc.recompute()
        self.assertTrue(trim.ErrorMsg)
        self.assertTrue(trim.Shape.isNull())
        with patch.object(trim.Proxy, 'compute', wraps=trim.Proxy.compute) as compute:
            self.unrelated_line()
            trim.touch()
            self.doc.recompute()
            compute.assert_not_called()
        trim.Clearance = 0
        self.doc.recompute()
        self.assertEqual(trim.ErrorMsg, '')
        self.assertAlmostEqual(trim.Shape.Volume, 5000, places=3)

    def test_joint_setting_and_member_motion_invalidate(self):
        third = create_body(self.path_to((100, 0, 0)), self.profil)
        ctrl = add_auto_miter_joint([self.stock, third])
        generation = ctrl.Generation
        ctrl.Clearance = 1
        self.doc.recompute()
        self.assertGreater(ctrl.Generation, generation)
        self.assertEqual(ctrl.ErrorMsg, '')
        generation = ctrl.Generation
        third.MapMode = 'Deactivated'
        third.Placement.Base.x = 10
        self.doc.recompute()
        self.assertGreater(ctrl.Generation, generation)
        self.assertTrue(ctrl.ErrorMsg)
        third.Placement.Base.x = 0
        self.doc.recompute()
        self.assertEqual(ctrl.ErrorMsg, '')
        self.assertEqual(self.stock.Tip.ErrorMsg, '')

    def test_undo_redo_and_restore_do_not_reuse_wrong_geometry(self):
        trim = add_auto_trim(self.stock, self.target)
        name = trim.Name
        self.doc.openTransaction('Change clearance')
        trim.Clearance = 2
        self.doc.recompute()
        finish_transaction(self.doc)
        self.assertAlmostEqual(trim.Shape.Volume, 3800, places=3)
        self.doc.undo(); self.doc.recompute()
        self.assertAlmostEqual(trim.Shape.Volume, 4000, places=3)
        self.doc.redo(); self.doc.recompute()
        self.assertAlmostEqual(trim.Shape.Volume, 3800, places=3)
        path = Path(__file__).resolve().parents[1] / 'freecad/framelab/dev/temp/recompute_cache.FCStd'
        self.doc.saveAs(str(path))
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(str(path))
        self.doc.recompute()
        trim = self.doc.getObject(name)
        self.assertEqual(trim.ErrorMsg, '')
        self.assertAlmostEqual(trim.Shape.Volume, 3800, places=3)

    def test_new_body_and_feature_render_defaults(self):
        from freecad.framelab.gui.rendering import enable_acceleration
        enable_acceleration()
        self.assertTrue(App.ParamGet('User parameter:BaseApp/Preferences/View').GetBool('UseVBO'))
        self.assertEqual(str(self.stock.ViewObject.DisplayMode), 'Shaded')
        self.assertEqual(str(self.stock.Tip.ViewObject.DisplayMode), 'Shaded')
        self.assertEqual(self.stock.Tip.ViewObject.Deviation, 1.0)
        # Meshing defaults change display only; no BRep dimensions are altered.
        self.assertAlmostEqual(self.stock.Shape.Volume, 5000, places=4)
