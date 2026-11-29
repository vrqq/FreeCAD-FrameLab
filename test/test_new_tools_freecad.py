"""Focused AutoTrim, command and linked-Line tests inside the FreeCAD GUI."""

from pathlib import Path
import unittest

import FreeCAD as App
import FreeCADGui as Gui
import Part
from PySide import QtCore, QtGui as QtWidgets
try:
    from PySide6 import QtTest
except ImportError:
    from PySide2 import QtTest

from freecad.framelab.core import (create_body, rectangle_profil, add_auto_trim, create_line,
                                  create_auto_miter_joint_controller, link_vendor_asset)
from freecad.framelab.core.transaction import finish_transaction
from freecad.framelab.gui import commands
from freecad.framelab.post_feature.auto_trim import trim_shape


class NewToolsTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.selection = [(s.Object, list(s.SubElementNames)) for s in Gui.Selection.getSelectionEx()]
        self.doc = App.newDocument('FrameLabNewToolsTest')
        self.doc.UndoMode = 1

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

    def body(self, start, end, width=10, height=10, parent=None, profil=None):
        path = self.doc.addObject('Part::Feature', 'Path')
        path.Shape = Part.makeLine(App.Vector(*start), App.Vector(*end))
        if parent:
            parent.addObject(path)
        return create_body(path, profil or rectangle_profil(self.doc, width, height), parent=parent)

    def pair(self, parent=None):
        stock = self.body((0, 0, 0), (0, 0, 50), parent=parent)
        tool = self.body((-20, 0, 50), (20, 0, 50), 20, 20, parent=parent)
        return stock, tool

    def check(self, feature, volume, count=1):
        self.assertEqual(feature.ErrorMsg, '')
        self.assertTrue(feature.Shape.isValid())
        self.assertEqual(len(feature.Shape.Solids), count)
        self.assertAlmostEqual(feature.Shape.Volume, volume, places=4)

    def select(self, *objects):
        Gui.Selection.clearSelection()
        for obj in objects:
            Gui.Selection.addSelection(obj)

    def test_planar_both_ends_signed_clearance_and_target_motion(self):
        body, target = self.pair()
        trim = add_auto_trim(body, target)
        self.check(trim, 4000)
        for clearance, volume in ((2, 3800), (-2, 4200)):
            trim.Clearance = clearance
            self.doc.recompute()
            self.check(trim, volume)
            trim.KeepEnd = 'End'
            self.doc.recompute()
            self.check(trim, volume)
            trim.KeepEnd = 'Start'
        trim.Clearance = 0
        target.MapMode = 'Deactivated'
        target.Placement.Base.z += 10
        stock_path = stock.BasePath if 'stock' in locals() else body.BasePath
        stock_path.Shape = Part.makeLine(App.Vector(), App.Vector(0, 0, 60))
        self.doc.recompute()
        self.check(trim, 5000)
        target.Placement.Base.x += 100
        self.doc.recompute()
        self.assertIn('endpoint',trim.ErrorMsg)
        self.assertTrue(trim.Shape.isNull())

    def test_boolean_keeps_both_pieces_and_signed_clearance(self):
        body, target = self.pair()
        trim = add_auto_trim(body, target, planar_cut=False)
        for gap, volume in ((0, 4000), (2, 3800), (-2, 4200)):
            trim.Clearance = gap
            self.doc.recompute()
            self.check(trim, volume)
            self.assertEqual(len(body.Shape.Solids), 1)

    def test_independent_transformed_parts(self):
        first = self.doc.addObject('App::Part', 'First')
        second = self.doc.addObject('App::Part', 'Second')
        placement = App.Placement(App.Vector(30, -40, 80), App.Rotation(App.Vector(1, 2, 3), 37))
        first.Placement = second.Placement = placement
        stock = self.body((0, 0, 0), (0, 0, 50), parent=first)
        target = self.body((-20, 0, 50), (20, 0, 50), 20, 20, parent=second)
        trim = add_auto_trim(stock, target)
        self.check(trim, 4000)
        second.Placement.Base += placement.Rotation.multVec(App.Vector(0, 0, 10))
        stock_path = stock.BasePath if 'stock' in locals() else body.BasePath
        stock_path.Shape = Part.makeLine(App.Vector(), App.Vector(0, 0, 60))
        self.doc.recompute()
        self.check(trim, 5000)

    def test_no_overlap_after_offset_and_offset_failure(self):
        stock = Part.makeBox(10, 10, 100, App.Vector(-5, -5, 0))
        target = Part.makeBox(10, 10, 10, App.Vector(6, -5, 40))
        result, _ = trim_shape(stock, target, App.Vector(), App.Vector(0, 0, 100), planar_cut=False)
        self.assertAlmostEqual(result.Volume, stock.Volume)
        result, _ = trim_shape(stock, target, App.Vector(), App.Vector(0, 0, 100),
                               clearance=2, planar_cut=False)
        self.assertLess(result.Volume, stock.Volume)
        body, tool = self.pair()
        trim = add_auto_trim(body, tool, clearance=-100)
        self.assertTrue(trim.ErrorMsg)
        self.assertTrue(trim.Shape.isNull())
        trim.Clearance = 0
        self.doc.recompute()
        self.check(trim, 4000)

    def test_internal_cuts_are_rejected_in_both_modes(self):
        body = self.body((0, 0, 0), (0, 0, 100))
        tool = self.body((4, -20, 50), (4, 20, 50), 2, 20)
        trim = add_auto_trim(body, tool)
        for planar in (True, False):
            trim.PlanarCut = planar
            self.doc.recompute()
            self.assertIn('endpoint', trim.ErrorMsg)
            self.assertTrue(trim.Shape.isNull())
        with self.assertRaises(ValueError):
            add_auto_trim(body, body)

    def test_round_target_offset(self):
        stock = Part.makeBox(10, 10, 100, App.Vector(-5, -5, 0))
        target = Part.makeSphere(10, App.Vector(0, 0, 50))
        for gap, end in ((0, 40), (2, 38), (-2, 42)):
            result, point = trim_shape(stock, target, App.Vector(), App.Vector(0, 0, 100), clearance=gap)
            self.assertAlmostEqual(point.z, end, places=5)
            self.assertAlmostEqual(result.Volume, 100 * end, places=4)

    def test_oblique_target_planar_cut_has_no_edge_penetration(self):
        stock = Part.makeBox(10, 10, 100, App.Vector(-5, -5, 0))
        target = Part.makeBox(60, 60, 10, App.Vector(-30, -30, 0))
        target.Placement = App.Placement(App.Vector(0, 0, 50), App.Rotation(App.Vector(0, 1, 0), 35))
        for end in ('Start', 'End'):
            for gap in (0, 1):
                result, _ = trim_shape(stock, target, App.Vector(), App.Vector(0, 0, 100),
                                       clearance=gap, keep_end=end)
                self.assertTrue(result.isValid())
                self.assertLess(result.common(target).Volume, 1e-6)
                self.assertAlmostEqual(result.distToShape(target)[0], gap, places=5)

    def test_complex_apas_2040_target_with_one_mm_planar_gap(self):
        stock = self.body((0, 0, 0), (70, 0, 0),
                          profil=link_vendor_asset('apas/ALU_P6_2020', self.doc))
        target = self.body((70, -60, 0), (70, 60, 0),
                           profil=link_vendor_asset('apas/ALU_P6_2040', self.doc))
        trim = add_auto_trim(stock, target, clearance=1)
        self.assertEqual(trim.ErrorMsg, '')
        self.assertTrue(trim.Shape.isValid())
        self.assertLess(stock.Shape.common(target.Shape).Volume, 1e-6)
        self.assertAlmostEqual(stock.Shape.distToShape(target.Shape)[0], 1, places=5)

    def test_target_errors_clear_shape_and_recover(self):
        body, target = self.pair()
        trim = add_auto_trim(body, target)
        self.check(trim, 4000)
        original = target.Tip.Profil
        target.Tip.Profil = None
        self.doc.recompute()
        self.assertTrue(trim.ErrorMsg)
        self.assertTrue(trim.Shape.isNull())
        target.Tip.Profil = original
        self.doc.recompute()
        self.check(trim, 4000)
        trim.Target = None
        self.doc.recompute()
        self.assertTrue(trim.ErrorMsg)
        self.assertTrue(trim.Shape.isNull())
        trim.Target = target.Tip
        self.doc.recompute()
        self.check(trim, 4000)

    def test_planar_tangency_is_noop_and_covered_keep_end_is_error(self):
        stock = Part.makeBox(10, 10, 100, App.Vector(-5, -5, 0))
        target = Part.makeBox(10, 10, 10, App.Vector(5, -5, 40))
        result, point = trim_shape(stock, target, App.Vector(), App.Vector(0, 0, 100))
        self.assertIsNone(point)
        self.assertAlmostEqual(result.Volume, stock.Volume)
        target = Part.makeBox(20, 20, 20, App.Vector(-10, -10, -10))
        with self.assertRaisesRegex(ValueError, 'KeepEnd'):
            trim_shape(stock, target, App.Vector(), App.Vector(0, 0, 100))

    def test_auto_trim_command_and_fixed_predecessor(self):
        body, target = self.pair()
        original = target.Tip
        self.select(body, target)
        commands.auto_trim()
        self.assertEqual(body.Tip.Target, original)
        self.check(body.Tip, 4000)
        self.doc.undo()
        self.doc.recompute()
        self.assertEqual(body.Tip.FeatureType, 'Init')

    def test_joint_commands_empty_and_three_apas_bodies(self):
        self.select()
        commands.auto_miter_joint()
        empty = Gui.Selection.getSelection()[0]
        self.assertEqual(empty.Name, 'AutoMiterJointCtrl')
        self.assertEqual(empty.Inputs, [])
        self.assertEqual(empty.ErrorMsg, '')
        Gui.Control.closeDialog()
        finish_transaction(self.doc)
        bodies = [self.body((0, 0, 0), direction,
                            profil=link_vendor_asset('apas/ALU_P6_' + model, self.doc))
                  for direction, model in zip(((100, 0, 0), (0, 100, 0), (0, 0, 100)),
                                              ('2020', '2040', '2020'))]
        tips = [b.Tip for b in bodies]
        self.select(*bodies)
        commands.auto_miter_joint()
        ctrl = Gui.Selection.getSelection()[0]
        self.assertEqual(ctrl.Inputs, tips)
        self.assertEqual(ctrl.ErrorMsg, '')
        for body in bodies:
            self.assertEqual(body.Tip.FeatureType, 'AutoMiterJoint')
            self.assertEqual(body.Tip.ErrorMsg, '')
            self.assertEqual(body.Tip.Controller, ctrl)
            self.assertEqual(str(body.ViewObject.SelectionStyle), 'BoundBox')
            body.OutListRecursive

    def test_line_from_vertices_active_part_not_active_body(self):
        part = self.doc.addObject('App::Part', 'Scope')
        part.Placement = App.Placement(App.Vector(20, 30, 40), App.Rotation(App.Vector(1, 2, 3), 25))
        stock = self.body((0, 0, 0), (0, 0, 100), parent=part)
        path = stock.BasePath
        view = Gui.activeDocument().activeView()
        view.setActiveObject('part', part)
        view.setActiveObject('pdbody', stock)
        self.select()
        Gui.Selection.addSelection(path, 'Vertex1')
        Gui.Selection.addSelection(path, 'Vertex2')
        commands.line_from_points()
        line = Gui.Selection.getSelection()[0]
        self.assertEqual(line.getParentGeoFeatureGroup(), part)
        self.assertNotIn(line, stock.Group)
        self.assertAlmostEqual(line.Shape.Length, 100)
        self.assertLess((line.Shape.Vertexes[0].Point - path.Shape.Vertexes[0].Point).Length, 1e-6)
        path.Shape = Part.makeLine(App.Vector(0, 0, 10), App.Vector(0, 0, 130))
        self.doc.recompute()
        self.assertEqual(line.ErrorMsg, '')
        self.assertAlmostEqual(line.Shape.Length, 120)
        self.assertLess((line.Shape.Vertexes[0].Point - App.Vector(0, 0, 10)).Length, 1e-6)

    def test_line_point_objects_across_parts_and_invalid_endpoints(self):
        group = self.doc.addObject('App::Part', 'Source')
        group.Placement.Base = App.Vector(20, 30, 40)
        point = self.doc.addObject('Part::Feature', 'Point')
        point.Shape = Part.Vertex(App.Vector(1, 2, 3))
        group.addObject(point)
        other = self.doc.addObject('Part::Feature', 'OtherPoint')
        other.Shape = Part.Vertex(App.Vector(80, 0, 0))
        line = create_line(point, other)
        self.assertLess((line.Shape.Vertexes[0].Point - App.Vector(21, 32, 43)).Length, 1e-6)
        group.Placement.Base.x = 40
        self.doc.recompute()
        self.assertLess((line.Shape.Vertexes[0].Point - App.Vector(41, 32, 43)).Length, 1e-6)
        names = [o.Name for o in self.doc.Objects]
        with self.assertRaises(ValueError):
            create_line(point, point)
        self.assertEqual([o.Name for o in self.doc.Objects], names)

    def test_body_tree_double_click_only_activates(self):
        body = self.body((0, 0, 0), (0, 0, 100))
        self.select(body)
        Gui.activeDocument().activeView().setActiveObject('pdbody', None)
        workbench = Gui.activeWorkbench().name()
        Gui.updateGui()
        tree = next(t for t in Gui.getMainWindow().findChildren(QtWidgets.QTreeWidget)
                    if t.metaObject().className() == 'Gui::TreeWidget' and t.isVisible())
        items = tree.findItems(body.Name, QtCore.Qt.MatchExactly | QtCore.Qt.MatchRecursive, 2)
        items = [item for item in items if item.isSelected()]
        self.assertEqual(len(items), 1)
        tree.scrollToItem(items[0])
        point = tree.visualItemRect(items[0]).center()
        for _ in range(2):
            QtTest.QTest.mouseDClick(tree.viewport(), QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, point)
            self.assertEqual(Gui.activeDocument().activeView().getActiveObject('pdbody'), body)
            self.assertFalse(Gui.Control.activeDialog())
            self.assertEqual(Gui.activeWorkbench().name(), workbench)

    def test_save_restore_line_trim_and_empty_controller(self):
        body, target = self.pair()
        trim = add_auto_trim(body, target, planar_cut=False)
        path = body.BasePath
        line = create_line((path, ['Vertex1']), (path, ['Vertex2']))
        ctrl = create_auto_miter_joint_controller(self.doc)
        names = trim.Name, line.Name, ctrl.Name
        filename = Path(__file__).resolve().parents[1] / 'freecad/framelab/dev/temp/new_tools.FCStd'
        self.doc.saveAs(str(filename))
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(str(filename))
        self.doc.recompute()
        self.check(self.doc.getObject(names[0]), 4000)
        self.assertAlmostEqual(self.doc.getObject(names[1]).Shape.Length, 50)
        self.assertEqual(self.doc.getObject(names[2]).ErrorMsg, '')
