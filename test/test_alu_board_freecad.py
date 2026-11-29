"""ALUBoard geometry, persistent dependencies and transactional task editing."""

import json
from pathlib import Path
import unittest
from unittest.mock import patch

import FreeCAD as App
import FreeCADGui as Gui
import Part

from freecad.framelab.core import create_body, create_profil, add_miter, rectangle_profil
from freecad.framelab.core.api import steps, remove_feature, move_feature
from freecad.framelab.core.board_geometry import board_plans, board_shape
from freecad.framelab.core.context import scope_of
from freecad.framelab.core.transaction import finish_transaction
from freecad.framelab.dev.spike_ALUBoard import create_fixture
from freecad.framelab.post_feature import alu_board as ab
from freecad.framelab.gui import commands
from freecad.framelab.gui.board_panel import BoardPanel


class ALUBoardTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.workbench = Gui.activeWorkbench().name()
        Gui.activateWorkbench('FrameLabWorkbench')
        self.selection = [(s.Object, list(s.SubElementNames)) for s in Gui.Selection.getSelectionEx()]
        self.doc, self.part, self.bodies = create_fixture('ALUBoardTest')

    def tearDown(self):
        if Gui.Control.activeDialog():
            Gui.Control.closeDialog()
        finish_transaction(self.doc, abort=True)
        App.closeDocument(self.doc.Name)
        if self.previous and self.previous.Name in App.listDocuments():
            App.setActiveDocument(self.previous.Name)
        Gui.Selection.clearSelection()
        for obj, names in self.selection:
            for name in names or ['']:
                Gui.Selection.addSelection(obj, name)
        Gui.activateWorkbench(self.workbench)

    def board(self, **parameters):
        return ab.create_alu_board(self.bodies, **parameters)

    def check(self, board, volume=None):
        self.assertEqual(board.Tip.ErrorMsg, '')
        self.assertTrue(board.Shape.isValid())
        self.assertEqual(len(board.Shape.Solids), 1)
        if volume is not None:
            self.assertAlmostEqual(board.Shape.Volume, volume, places=4)
        for obj in (board, *steps(board)):
            obj.OutListRecursive

    def key(self, mode):
        return next(key for key, plan in board_plans(self.bodies).items() if plan['mode'] == mode)

    def test_default_inset_and_native_body_history(self):
        board = self.board()
        self.check(board, 180*100*6.2)
        init = board.Group[0]
        self.assertTrue(board.FrameLabBoard)
        self.assertEqual(type(init.Proxy), ab.ALUBoardInit)
        self.assertEqual(init.FeatureType, 'Init')
        self.assertIsNone(init.BaseFeature)
        self.assertEqual(steps(board), [init])
        self.assertEqual(init.Inputs, [b.Tip for b in self.bodies])
        self.assertEqual(init.getTypeIdOfProperty('Inputs'), 'App::PropertyLinkListGlobal')
        self.assertEqual(len(init.getEnumerationsOfProperty('Slots')), 3)
        self.assertEqual(board.getParentGeoFeatureGroup(), self.part)
        self.assertEqual(json.loads(init.ProcessData)['material_category'], 'Board')
        with self.assertRaisesRegex(ValueError, 'Init'):
            remove_feature(init)
        with self.assertRaisesRegex(ValueError, 'Init'):
            move_feature(init, 1)

    def test_side_boards_start_at_slot_centres_and_extend_outward(self):
        for mode, low, high in (('Side+', 10, 16.2), ('Side-', -16.2, -10)):
            board = self.board(slots=self.key(mode))
            self.check(board, 200*120*6.2)
            self.assertAlmostEqual(board.Shape.BoundBox.ZMin, low)
            self.assertAlmostEqual(board.Shape.BoundBox.ZMax, high)

    def test_signed_extension_thickness_and_atomic_invalid_edit(self):
        board = self.board()
        for extension in (2, -2):
            ab.update_alu_board(board, extension=extension, thickness=4)
            self.check(board, (180+2*extension)*(100+2*extension)*4)
        old = board.Shape.Volume
        with self.assertRaises(ValueError):
            ab.update_alu_board(board, extension=-60)
        self.check(board, old)
        with self.assertRaises(ValueError):
            ab.update_alu_board(board, thickness=0)
        self.check(board, old)

    def test_source_order_does_not_change_combinations(self):
        forward = board_plans(self.bodies)
        reverse = board_plans(self.bodies[::-1])
        self.assertEqual(list(forward), list(reverse))
        for key in forward:
            self.assertAlmostEqual(forward[key]['face'].Area, reverse[key]['face'].Area)

    def test_offset_slot_geometry_and_narrowest_mouth_default(self):
        for body in self.bodies:
            body.Group[0].XYOffset.x = 2
        self.doc.recompute()
        profil = self.bodies[0].Group[0].Profil
        slots = json.loads(profil.Slots)
        for slot in slots['items']:
            slot['mouth_width_mm'] = 4
        narrow = create_profil(self.doc, profil.Shape, material_category='Aluminum',
                               slots=slots, alignment_points=json.loads(profil.AlignmentPoints))
        self.bodies[0].Group[0].Profil = narrow
        self.doc.recompute()
        board = self.board()
        self.check(board, 180*100*4)
        self.assertAlmostEqual(board.Shape.CenterOfMass.x, 102)
        self.assertAlmostEqual(board.Shape.CenterOfMass.y, 62)

    def test_dependency_cycles_are_rejected_before_edit(self):
        board = self.board()
        feature = self.doc.addObject('Part::Feature', 'Dependent')
        feature.addProperty('App::PropertyLinkGlobal', 'Source')
        feature.Source = board
        feature.Shape = Part.makeBox(1, 1, 1)
        with self.assertRaisesRegex(ValueError, 'depends'):
            ab.update_alu_board(board, obstacles=[feature])
        self.check(board, 180*100*6.2)

    def test_source_dimension_changes_recompute_and_frozen_postfeatures(self):
        tips = [b.Tip for b in self.bodies]
        board = self.board()
        # Edit the closed loop atomically by moving three affected paths.
        self.bodies[0].BasePath.Shape = Part.makeLine(App.Vector(), App.Vector(240, 0, 0))
        self.bodies[1].BasePath.Shape = Part.makeLine(App.Vector(240, 0, 0), App.Vector(240, 120, 0))
        self.bodies[2].BasePath.Shape = Part.makeLine(App.Vector(240, 120, 0), App.Vector(0, 120, 0))
        self.doc.recompute()
        self.check(board, 220*100*6.2)
        add_miter(self.bodies[0], extension=-2)
        self.assertEqual(board.Tip.Inputs, tips)
        self.check(board, 220*100*6.2)

    def test_machined_clearance_does_not_open_the_board_boundary(self):
        for body in self.bodies:
            add_miter(body, side='Start', extension=-2)
            add_miter(body, side='End', extension=-2)
        board = self.board()
        self.check(board, 180*100*6.2)
        self.assertEqual(board.Tip.Inputs, [body.Tip for body in self.bodies])

    def test_invalid_slot_alignment_clears_and_recovers(self):
        board = self.board()
        init = self.bodies[0].Group[0]
        init.XYOffset.y = 1
        self.doc.recompute()
        self.assertTrue(board.Tip.ErrorMsg)
        self.assertTrue(board.Tip.Shape.isNull())
        init.XYOffset.y = 0
        self.doc.recompute()
        self.check(board, 180*100*6.2)
        profil = init.Profil
        init.Profil = None
        self.doc.recompute()
        self.assertTrue(board.Tip.ErrorMsg)
        self.assertTrue(board.Tip.Shape.isNull())
        init.Profil = profil
        self.doc.recompute()
        self.check(board, 180*100*6.2)

    def test_invalidated_selection_does_not_silently_change_mode(self):
        board = self.board(slots=self.key('Side+'))
        selected = str(board.Tip.Slots)
        # Moving all top mouths together keeps the opposite side and inner
        # slots continuous, but removes precisely the selected combination.
        profil = self.bodies[0].Group[0].Profil
        original = profil.Slots
        data = json.loads(original)
        data['items'] = [s for s in data['items'] if s['id'] != 'slot_pos_y']
        profil.Slots = json.dumps(data)
        self.doc.recompute()
        self.assertTrue(board.Tip.ErrorMsg)
        self.assertEqual(str(board.Tip.Slots), selected)
        self.assertTrue(board.Tip.Shape.isNull())
        profil.Slots = original
        self.doc.recompute()
        self.check(board, 200*120*6.2)

    def test_corner_post_cut_and_dependency(self):
        path = self.doc.addObject('Part::Feature', 'PostPath')
        path.Shape = Part.makeLine(App.Vector(10, 10, -40), App.Vector(10, 10, 40))
        self.part.addObject(path)
        post = create_body(path, self.bodies[0].Group[0].Profil, parent=self.part)
        board = self.board()
        self.check(board)
        self.assertIn(post.Tip, board.Tip.Obstacles)
        tool = post.Tip.Shape.transformed(scope_of(post.Tip).toMatrix(), True)
        self.assertLess(board.Shape.common(tool).Volume, 1e-6)
        self.assertLess(board.Shape.Volume, 180*100*6.2)
        path.Shape = Part.makeLine(App.Vector(-30, -30, -40), App.Vector(-30, -30, 40))
        self.doc.recompute()
        self.check(board, 180*100*6.2)

    def test_transformed_source_and_output_containers(self):
        self.part.Placement = App.Placement(App.Vector(30, 50, -20), App.Rotation(App.Vector(1, 2, 3), 37))
        output = self.doc.addObject('App::Part', 'Output')
        output.Placement = App.Placement(App.Vector(-60, 20, 90), App.Rotation(App.Vector(1, 0, 1), 25))
        board = self.board(parent=output)
        for _ in range(2):
            self.doc.recompute()
            self.check(board, 180*100*6.2)
            world = board.Shape.transformed(output.getGlobalPlacement().toMatrix(), True)
            expected = self.part.getGlobalPlacement().multVec(App.Vector(100, 60, 0))
            self.assertLess((world.CenterOfMass-expected).Length, 1e-5)
            output.Placement.Base.x += 25
            self.part.Placement.Base.z += 10

    def test_invalid_sources_and_open_paths_leave_no_board(self):
        names = [obj.Name for obj in self.doc.Objects]
        for sources in ([], self.bodies[:1], self.bodies[:3], self.bodies+[self.bodies[0]]):
            with self.assertRaises(ValueError):
                ab.create_alu_board(sources)
            self.assertEqual([obj.Name for obj in self.doc.Objects], names)
        custom = rectangle_profil(self.doc)
        self.bodies[0].Group[0].Profil = custom
        self.doc.recompute()
        with self.assertRaisesRegex(ValueError, 'aluminium'):
            self.board()

    def test_idle_and_forced_recompute_use_cached_geometry(self):
        board = self.board()
        shape_key = board.Tip.Shape.hashCode()
        with patch.object(ab, 'board_plans', wraps=ab.board_plans) as plan:
            with patch.object(ab, 'board_shape', wraps=ab.board_shape) as build:
                board.Tip.touch()
                self.doc.recompute()
                self.doc.recompute()
                plan.assert_not_called()
                build.assert_not_called()
        self.assertEqual(board.Tip.Shape.hashCode(), shape_key)

    def test_undo_redo_and_save_restore(self):
        board = self.board()
        name, init_name = board.Name, board.Tip.Name
        self.doc.undo()
        self.assertIsNone(self.doc.getObject(name))
        self.doc.redo()
        self.doc.recompute()
        board = self.doc.getObject(name)
        self.check(board, 180*100*6.2)
        filename = Path(__file__).resolve().parents[1]/'freecad/framelab/dev/temp/alu_board.FCStd'
        self.doc.saveAs(str(filename))
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(str(filename))
        self.doc.recompute()
        board = self.doc.getObject(name)
        self.check(board, 180*100*6.2)
        self.assertEqual(type(self.doc.getObject(init_name).Proxy), ab.ALUBoardInit)
        ab.update_alu_board(board, thickness=4)
        self.check(board, 180*100*4)

    def test_panel_preview_cancel_and_edit_same_init(self):
        panel = BoardPanel(inputs=self.bodies)
        self.assertTrue(panel.preview(), panel.message.text())
        name = panel.body.Name
        panel.reject()
        self.assertIsNone(self.doc.getObject(name))
        board = self.board()
        panel = BoardPanel(board.Tip)
        panel.thickness.setValue(4)
        self.assertTrue(panel.preview(), panel.message.text())
        self.check(board, 180*100*4)
        panel.reject()
        self.check(board, 180*100*6.2)
        panel = BoardPanel(board.Tip)
        panel.thickness.setValue(5)
        self.assertTrue(panel.accept(), panel.message.text())
        self.check(board, 180*100*5)
        self.doc.undo()
        self.doc.recompute()
        self.check(board, 180*100*6.2)

    def test_command_and_init_double_click_share_panel(self):
        Gui.Selection.clearSelection()
        for body in self.bodies:
            Gui.Selection.addSelection(body)
        commands.alu_board()
        self.assertTrue(Gui.Control.activeDialog())
        Gui.Control.closeDialog()
        finish_transaction(self.doc, abort=True)
        board = self.board()
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(board.Tip)
        self.assertTrue(board.Tip.ViewObject.Proxy.doubleClicked(board.Tip.ViewObject))
        self.assertTrue(Gui.Control.activeDialog())


class CurvedBoardTests(unittest.TestCase):
    def test_bspline_board_has_one_solid_and_no_profile_overlap(self):
        previous = App.ActiveDocument
        doc, part, bodies = create_fixture('SplineALUBoardTest', curved='bspline')
        try:
            for slots in board_plans(bodies):
                board = ab.create_alu_board(bodies, slots=slots)
                self.assertEqual(board.Tip.ErrorMsg, '')
                self.assertTrue(board.Shape.isValid())
                self.assertEqual(len(board.Shape.Solids), 1)
                for body in bodies:
                    tool = body.Tip.Shape.transformed(scope_of(body.Tip).toMatrix(), True)
                    self.assertLess(board.Shape.common(tool, 1e-5).Volume, 1e-5)
                original = board.Shape.Volume
                ab.update_alu_board(board, extension=2)
                self.assertTrue(board.Shape.isValid())
                self.assertGreater(board.Shape.Volume, original)
                ab.update_alu_board(board, extension=-2)
                self.assertTrue(board.Shape.isValid())
                self.assertLess(board.Shape.Volume, original)
        finally:
            App.closeDocument(doc.Name)
            if previous:
                App.setActiveDocument(previous.Name)

    def test_cylindrical_board_and_signed_extension(self):
        previous = App.ActiveDocument
        doc, part, bodies = create_fixture('CurvedALUBoardTest', curved=True)
        try:
            board = ab.create_alu_board(bodies, extension=2)
            self.assertEqual(board.Tip.ErrorMsg, '')
            self.assertTrue(board.Shape.isValid())
            self.assertEqual(len(board.Shape.Solids), 1)
            self.assertEqual(len(board_plans(bodies)), 2)
            outer_volume = board.Shape.Volume
            ab.update_alu_board(board, extension=-2)
            self.assertLess(board.Shape.Volume, outer_volume)
            self.assertTrue(board.Shape.isValid())
            for body in bodies:
                tool = body.Tip.Shape.transformed(scope_of(body.Tip).toMatrix(), True)
                self.assertLess(board.Shape.common(tool).Volume, 1e-5)
        finally:
            App.closeDocument(doc.Name)
            if previous:
                App.setActiveDocument(previous.Name)
