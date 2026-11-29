"""SpatialEdgeMaker geometry, independent Body references and continuous task UI."""

from pathlib import Path
import unittest
from unittest.mock import patch

import FreeCAD as App
import FreeCADGui as Gui
import Part
from PySide import QtCore, QtGui as QtWidgets
try:
    from PySide6 import QtTest, QtGui
except ImportError:
    from PySide2 import QtTest, QtGui

from freecad.framelab.core import spatial_edge as spatial
from freecad.framelab.core.subelements import tracked_link
from freecad.framelab.core.transaction import finish_transaction
from freecad.framelab.dev.spike_SpatialEdgeMaker import create_fixture
from freecad.framelab.gui import spatial_edge_panel as ui


class SpatialEdgeTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.workbench = Gui.activeWorkbench().name()
        self.selection = [(s.Object, name) for s in Gui.Selection.getCompleteSelection()
                          for name in s.SubElementNames or ['']]
        Gui.activateWorkbench('FrameLabWorkbench')
        self.doc, self.parent, self.a, self.b = create_fixture('SpatialEdgeTest')
        Gui.activeDocument().activeView().setActiveObject('part', self.parent)
        Gui.Selection.clearSelection()

    def tearDown(self):
        if Gui.Control.activeDialog():
            Gui.Control.closeDialog()
        finish_transaction(self.doc, abort=True)
        App.closeDocument(self.doc.Name)
        if self.previous and self.previous.Name in App.listDocuments():
            App.setActiveDocument(self.previous.Name)
        Gui.Selection.clearSelection()
        for obj, name in self.selection:
            Gui.Selection.addSelection(obj, name)
        Gui.activateWorkbench(self.workbench)

    def pairs(self):
        return [(self.a, 'Vertex1'), (self.b, 'Vertex1'),
                (self.a, 'Vertex2'), (self.b, 'Vertex2')]

    def tracked(self, links):
        result = []
        for source, name in links:
            _, names = tracked_link(source, [name], single=True)
            result.append((source, names[0]))
        return result

    def create(self, mode='NewProjectedLine', inputs=None):
        return spatial.create_spatial_edge(self.pairs() if inputs is None else inputs, mode, parent=self.parent)

    def check(self, obj, start, end, index=None):
        self.assertEqual(obj.ErrorMsg, '')
        self.assertTrue(obj.Shape.isValid())
        if index is None:
            self.assertEqual(len(obj.Shape.Edges), 1)
        pose = obj.getGlobalPlacement().multiply(obj.Placement.inverse())
        points = [pose.multVec(point) for point in spatial.endpoints(obj.Shape.Edges[index or 0])]
        self.assertLess((points[0]-App.Vector(*start)).Length, 1e-5)
        self.assertLess((points[1]-App.Vector(*end)).Length, 1e-5)
        obj.OutListRecursive

    def source(self, shape, parent=None):
        obj = self.doc.addObject('Part::Feature', 'Source')
        obj.Shape = shape
        (parent or self.parent).addObject(obj)
        return obj

    def spline(self):
        curve = Part.BSplineCurve()
        curve.interpolate([App.Vector(x, y, 0) for x, y in ((0, 0), (10, 15), (25, -5), (40, 0))])
        sketch = self.doc.addObject('Sketcher::SketchObject', 'Spline')
        self.parent.addObject(sketch)
        sketch.addGeometry(curve, False)
        self.doc.recompute()
        return sketch

    def panel(self, edge=None):
        panel = ui.SpatialEdgePanel(edge)
        Gui.Control.showDialog(panel)
        return panel

    def select(self, links):
        Gui.Selection.clearSelection()
        for obj, name in links:
            Gui.Selection.addSelection(obj, name)

    def drag_input(self, panel, source, target):
        viewport = panel.inputs.viewport()
        first = panel.inputs.visualItemRect(panel.inputs.item(source)).center()
        last = panel.inputs.visualItemRect(panel.inputs.item(target)).center()
        QtTest.QTest.mousePress(viewport, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, first)
        QtTest.QTest.mouseMove(viewport, last, 10)
        QtTest.QTest.mouseRelease(viewport, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, last)

    def test_new_projected_line_pairs_and_input_property(self):
        edge = self.create()
        self.check(edge, (10, 20, 50), (30, 40, 70))
        self.assertEqual(edge.TypeId, 'Part::FeaturePython')
        self.assertEqual(edge.getTypeIdOfProperty('Input'), 'App::PropertyLinkSubListGlobal')
        self.assertEqual(spatial.input_links(edge), self.tracked(self.pairs()))
        self.assertEqual(edge.InputCount, 4)

    def test_new_line_connects_two_sketch_or_spatial_vertices_directly(self):
        direct = self.create('NewLine', [(self.a, 'Vertex1'), (self.b, 'Vertex1')])
        self.check(direct, (10, 20, 0), (10, 0, 50))
        point = self.source(Part.Vertex(App.Vector(40, 50, 60)))
        self.check(self.create('NewLine', [(self.a, 'Vertex2'), (point, '')]),
                   (30, 40, 0), (40, 50, 60))
        errors = spatial.mode_errors([(self.a, 'Vertex1'), (point, '')], parent=self.parent)
        self.assertEqual(errors['NewLine'], '')
        self.assertTrue(errors['NewProjectedLine'])
        with self.assertRaisesRegex(ValueError, 'distinct'):
            self.create('NewLine', [(self.a, 'Vertex1'), (self.a, 'Vertex1')])
        other = self.doc.addObject('App::Part', 'Other')
        other.addObject(point)
        with self.assertRaisesRegex(ValueError, 'Group'):
            self.create('NewLine', [(self.a, 'Vertex1'), (point, '')])

    def test_offset_targets_share_one_feature_and_preserve_independent_curve_geometry(self):
        source = self.spline()
        third = self.doc.addObject('Sketcher::SketchObject', 'ThirdSketch')
        self.parent.addObject(third)
        third.addGeometry(Part.Point(App.Vector(0, 15, 0)), False)
        third.Placement = self.b.Placement
        self.doc.recompute()
        links = [(self.b, 'Vertex1'), (source, 'Edge1'), (third, 'Vertex1')]
        results = spatial.apply_spatial_edges(links, 'OffsetEdge', parent=self.parent)
        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertEqual(spatial.input_links(result), self.tracked(links))
        self.assertEqual(len(result.Shape.Edges), 2)
        original = source.Shape.Edges[0]
        for edge, height in zip(result.Shape.Edges, (50, 15)):
            self.assertIsInstance(edge.Curve, Part.BSplineCurve)
            for fraction in (0, 0.25, 0.5, 0.75, 1):
                parameter = original.FirstParameter+fraction*(original.LastParameter-original.FirstParameter)
                expected = original.valueAt(parameter)+App.Vector(0, 0, height)
                self.assertLess((edge.valueAt(parameter)-expected).Length, 1e-6)
        third.Placement.Base.z += 5
        self.doc.recompute()
        self.assertAlmostEqual(result.Shape.Edges[0].BoundBox.ZMin, 50)
        self.assertAlmostEqual(result.Shape.Edges[1].BoundBox.ZMin, 20)

    def test_offset_multiple_edges_to_one_plane_and_restore(self):
        spline = self.spline()
        links = [(self.b, 'Vertex1'), (self.a, 'Edge1'), (spline, 'Edge1')]
        count = len(self.doc.Objects)
        result = self.create('OffsetEdge', links)
        self.assertEqual(len(self.doc.Objects), count+1)
        self.assertEqual(spatial.input_links(result), self.tracked(links))
        self.assertEqual(len(result.Shape.Edges), 2)
        self.check(result, (10, 20, 50), (30, 40, 50), index=0)
        self.assertIsInstance(result.Shape.Edges[1].Curve, Part.BSplineCurve)
        self.assertAlmostEqual(result.Shape.Edges[1].BoundBox.ZMin, 50)
        name = result.Name
        filename = Path(__file__).resolve().parents[1]/'freecad/framelab/dev/temp/spatial_multi_edge.FCStd'
        self.doc.saveAs(str(filename))
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(str(filename))
        self.doc.recompute()
        result = self.doc.getObject(name)
        self.assertEqual(result.ErrorMsg, '')
        self.assertEqual(len(result.Shape.Edges), 2)
        self.assertIsInstance(result.Shape.Edges[1].Curve, Part.BSplineCurve)

    def test_translation_batch_moves_start_or_end_to_every_vertex(self):
        source = self.spline()
        original = source.Shape.Edges[0]
        for mode in ('EdgeTranslateB', 'EdgeTranslateE'):
            results = spatial.apply_spatial_edges([(source, 'Edge1'), (self.b, 'Vertex1'), (self.b, 'Vertex2')],
                                                  mode, parent=self.parent)
            self.assertEqual(len(results), 1)
            self.assertEqual(len(results[0].Shape.Edges), 2)
            for edge, point in zip(results[0].Shape.Edges, (App.Vector(10, 0, 50), App.Vector(30, 0, 70))):
                actual = spatial.endpoints(edge)[int(mode == 'EdgeTranslateE')]
                self.assertLess((actual-point).Length, 1e-6)
                self.assertIsInstance(edge.Curve, Part.BSplineCurve)
                self.assertAlmostEqual(edge.Length, original.Length, delta=1e-5)

    def test_invalid_last_batch_target_leaves_model_and_edit_target_unchanged(self):
        edge = self.create()
        names = [obj.Name for obj in self.doc.Objects]
        count = self.doc.UndoCount
        links = [(self.a, 'Edge1'), (self.b, 'Vertex1'), (self.a, 'Vertex1')]
        self.assertTrue(spatial.mode_errors(links, parent=self.parent)['OffsetEdge'])
        with self.assertRaisesRegex(ValueError, 'perpendicular'):
            spatial.apply_spatial_edges(links, 'OffsetEdge', parent=self.parent, edge=edge)
        self.assertEqual([obj.Name for obj in self.doc.Objects], names)
        self.assertEqual(self.doc.UndoCount, count)
        self.assertEqual(str(edge.Mode), 'NewProjectedLine')
        self.check(edge, (10, 20, 50), (30, 40, 70))

    def test_batch_creation_is_one_undo_step_and_redo_restores_all_outputs(self):
        count = self.doc.UndoCount
        results = spatial.apply_spatial_edges([(self.a, 'Edge1'), (self.b, 'Vertex1'), (self.b, 'Vertex2')],
                                              'OffsetEdge', parent=self.parent)
        names = [obj.Name for obj in results]
        self.assertEqual(len(names), 1)
        self.assertEqual(self.doc.UndoCount, count+1)
        self.doc.undo()
        self.assertTrue(all(self.doc.getObject(name) is None for name in names))
        self.doc.redo()
        self.doc.recompute()
        for index, height in enumerate((50, 70)):
            self.check(self.doc.getObject(names[0]), (10, 20, height), (30, 40, height), index=index)

    def test_legacy_projection_mode_and_new_direct_mode_restore_unambiguously(self):
        edge = self.create()
        edge.Mode = ['OffsetEdge', 'NewLine', 'TrimEdgeB', 'EdgeTranslateB', 'EdgeTranslateE']
        edge.Mode = 'NewLine'
        edge.Proxy.onDocumentRestored(edge)
        self.doc.recompute()
        self.assertEqual(str(edge.Mode), 'NewProjectedLine')
        self.check(edge, (10, 20, 50), (30, 40, 70))
        direct = self.create('NewLine', [(self.a, 'Vertex1'), (self.b, 'Vertex1')])
        names = edge.Name, direct.Name
        filename = Path(__file__).resolve().parents[1]/'freecad/framelab/dev/temp/spatial_mode_names.FCStd'
        self.doc.saveAs(str(filename))
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(str(filename))
        self.doc.recompute()
        edge, direct = [self.doc.getObject(name) for name in names]
        self.assertEqual(str(edge.Mode), 'NewProjectedLine')
        self.assertEqual(str(direct.Mode), 'NewLine')
        self.check(edge, (10, 20, 50), (30, 40, 70))
        self.check(direct, (10, 20, 0), (10, 0, 50))

    def test_projection_pairs_can_reverse_their_sketch_order(self):
        self.check(self.create(inputs=[(self.b, 'Vertex1'), (self.a, 'Vertex1'),
                                       (self.a, 'Vertex2'), (self.b, 'Vertex2')]),
                   (10, 20, 50), (30, 40, 70))

    def test_offset_line_and_bspline_keep_the_curve(self):
        edge = self.create('OffsetEdge', [(self.a, 'Edge1'), (self.b, 'Vertex1')])
        self.check(edge, (10, 20, 50), (30, 40, 50))
        source = self.spline()
        curved = self.create('OffsetEdge', [(source, 'Edge1'), (self.b, 'Vertex1')])
        self.assertIsInstance(curved.Shape.Edges[0].Curve, Part.BSplineCurve)
        self.assertAlmostEqual(curved.Shape.Length, source.Shape.Length, delta=1e-5)
        original, shifted = source.Shape.Edges[0], curved.Shape.Edges[0]
        for fraction in (0, 0.25, 0.5, 0.75, 1):
            parameter = original.FirstParameter+fraction*(original.LastParameter-original.FirstParameter)
            expected = original.valueAt(parameter)+App.Vector(0, 0, 50)
            self.assertLess((shifted.valueAt(parameter)-expected).Length, 1e-6)
        self.assertAlmostEqual(curved.Shape.BoundBox.ZMin, 50)
        self.assertAlmostEqual(curved.Shape.BoundBox.ZMax, 50)

    def test_trim_bspline_between_independent_vertices(self):
        source = self.spline()
        original = source.Shape.Edges[0]
        first = original.FirstParameter+0.25*(original.LastParameter-original.FirstParameter)
        last = original.FirstParameter+0.75*(original.LastParameter-original.FirstParameter)
        a = self.source(Part.Vertex(original.valueAt(first)))
        b = self.source(Part.Vertex(original.valueAt(last)))
        edge = self.create('TrimEdgeB', [(source, 'Edge1'), (b, ''), (a, '')])
        self.assertIsInstance(edge.Shape.Edges[0].Curve, Part.BSplineCurve)
        self.assertAlmostEqual(edge.Shape.Length, original.Curve.toShape(first, last).Length, places=5)
        self.check(edge, tuple(original.valueAt(first)), tuple(original.valueAt(last)))

    def test_translate_start_and_end_preserve_shape(self):
        for mode, start, end in (('EdgeTranslateB', (10, 0, 50), (30, 20, 50)),
                                 ('EdgeTranslateE', (-10, -20, 50), (10, 0, 50))):
            edge = self.create(mode, [(self.a, 'Edge1'), (self.b, 'Vertex1')])
            self.check(edge, start, end)
            self.assertAlmostEqual(edge.Shape.Length, self.a.Shape.Length)

    def test_translate_respects_reversed_edge_orientation(self):
        source_shape = Part.makeLine(App.Vector(), App.Vector(10, 0, 0))
        source_shape.reverse()
        source = self.source(source_shape)
        vertex = self.source(Part.Vertex(App.Vector(20, 30, 40)))
        edge = self.create('EdgeTranslateB', [(source, ''), (vertex, '')])
        self.check(edge, (20, 30, 40), (10, 30, 40))

    def test_nested_rigid_transforms_and_manual_output_placement(self):
        outer = self.doc.addObject('App::Part', 'Outer')
        outer.addObject(self.parent)
        outer.Placement = App.Placement(App.Vector(30, -20, 50), App.Rotation(App.Vector(1, 2, 3), 37))
        self.parent.Placement = App.Placement(App.Vector(5, 6, 7), App.Rotation(App.Vector(1, 0, 0), 20))
        edge = self.create()
        for _ in range(2):
            self.doc.recompute()
            pose = self.parent.getGlobalPlacement()
            self.check(edge, tuple(pose.multVec(App.Vector(10, 20, 50))),
                       tuple(pose.multVec(App.Vector(30, 40, 70))))
            outer.Placement.Base.x += 25
            edge.Placement = App.Placement(App.Vector(4, 5, 6), App.Rotation(App.Vector(0, 1, 0), 29))
        compound = self.create('OffsetEdge', [(self.a, 'Edge1'), (self.b, 'Vertex1'), (self.b, 'Vertex2')])
        compound.Placement = edge.Placement
        self.doc.recompute()
        pose = self.parent.getGlobalPlacement()
        for index, height in enumerate((50, 70)):
            self.check(compound, tuple(pose.multVec(App.Vector(10, 20, height))),
                       tuple(pose.multVec(App.Vector(30, 40, height))), index=index)

    def test_source_changes_errors_and_recovery(self):
        edge = self.create()
        self.b.Placement.Base.z = 10
        self.doc.recompute()
        self.check(edge, (10, 20, 60), (30, 40, 80))
        self.b.Placement.Base.x = 1
        self.doc.recompute()
        self.assertTrue(edge.ErrorMsg)
        self.assertTrue(edge.Shape.isNull())
        self.b.Placement.Base.x = 0
        self.doc.recompute()
        self.check(edge, (10, 20, 60), (30, 40, 80))

    def test_native_references_follow_sketch_edge_renumbering(self):
        self.a.addGeometry(Part.LineSegment(App.Vector(100, 5, 0), App.Vector(120, 25, 0)), False)
        self.doc.recompute()
        edge = self.create('OffsetEdge', [(self.a, 'Edge2'), (self.b, 'Vertex1')])
        self.check(edge, (100, 5, 50), (120, 25, 50))
        self.a.delGeometry(0)
        self.doc.recompute()
        self.check(edge, (100, 5, 50), (120, 25, 50))

    def test_bad_inputs_leave_no_partial_objects(self):
        off_edge = self.source(Part.Vertex(App.Vector(10, 20, 1)))
        names = [obj.Name for obj in self.doc.Objects]
        cases = [('NewProjectedLine', []), ('NewProjectedLine', self.pairs()[:3]),
                 ('NewProjectedLine', [(self.a, 'Vertex1'), (self.a, 'Vertex2'), (self.b, 'Vertex1'), (self.b, 'Vertex2')]),
                 ('OffsetEdge', [(self.a, 'Edge1'), (self.a, 'Vertex1')]),
                 ('TrimEdgeB', [(self.a, 'Edge1'), (self.a, 'Vertex1'), (off_edge, '')]),
                 ('TrimEdgeB', [(self.a, 'Edge1'), (self.a, 'Vertex1'), (self.a, 'Vertex1')])]
        for mode, links in cases:
            with self.subTest(mode=mode, links=links):
                with self.assertRaises(ValueError):
                    self.create(mode, links)
                self.assertEqual([obj.Name for obj in self.doc.Objects], names)

    def test_nonperpendicular_sketches_are_rejected(self):
        for angle in (0, 45):
            self.b.Placement.Rotation = App.Rotation(App.Vector(1, 0, 0), angle)
            self.doc.recompute()
            with self.assertRaisesRegex(ValueError, 'perpendicular'):
                self.create('OffsetEdge', [(self.a, 'Edge1'), (self.b, 'Vertex1')])

    def test_translation_membership_and_cycles(self):
        other = self.doc.addObject('App::Part', 'Other')
        vertex = self.source(Part.Vertex(App.Vector(20, 30, 40)), other)
        with self.assertRaisesRegex(ValueError, 'Group'):
            self.create('EdgeTranslateB', [(self.a, 'Edge1'), (vertex, '')])
        edge = self.create()
        original_mode = str(edge.Mode)
        with self.assertRaisesRegex(ValueError, 'itself'):
            spatial.update_spatial_edge(edge, mode='EdgeTranslateB', inputs=[(edge, 'Edge1'), (self.a, 'Vertex1')])
        self.assertEqual(str(edge.Mode), original_mode)
        self.check(edge, (10, 20, 50), (30, 40, 70))

    def test_cross_document_inputs_are_rejected(self):
        other_doc, other_part, a, b = create_fixture('OtherSpatialDocument')
        try:
            App.setActiveDocument(self.doc.Name)
            with self.assertRaisesRegex(ValueError, 'same document'):
                self.create('OffsetEdge', [(a, 'Edge1'), (self.b, 'Vertex1')])
        finally:
            App.closeDocument(other_doc.Name)
            App.setActiveDocument(self.doc.Name)

    def test_cached_idle_recompute_and_invalid_edit_is_atomic(self):
        edge = self.create()
        with patch.object(spatial, 'spatial_edge_shape', wraps=spatial.spatial_edge_shape) as compute:
            edge.touch()
            self.doc.recompute()
            self.doc.recompute()
            compute.assert_not_called()
        with self.assertRaises(ValueError):
            spatial.update_spatial_edge(edge, mode='TrimEdgeB', inputs=self.pairs())
        self.check(edge, (10, 20, 50), (30, 40, 70))
        spatial.update_spatial_edge(edge, mode='OffsetEdge', inputs=[(self.a, 'Edge1'), (self.b, 'Vertex1')])
        self.check(edge, (10, 20, 50), (30, 40, 50))

    def test_undo_redo_save_restore_and_source_deletion(self):
        edge = self.create()
        name = edge.Name
        self.doc.undo()
        self.assertIsNone(self.doc.getObject(name))
        self.doc.redo()
        self.doc.recompute()
        self.check(self.doc.getObject(name), (10, 20, 50), (30, 40, 70))
        filename = Path(__file__).resolve().parents[1]/'freecad/framelab/dev/temp/spatial_edge.FCStd'
        a_name = self.a.Name
        self.doc.saveAs(str(filename))
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(str(filename))
        self.doc.recompute()
        edge = self.doc.getObject(name)
        self.check(edge, (10, 20, 50), (30, 40, 70))
        self.doc.removeObject(a_name)
        self.doc.recompute()
        self.assertTrue(edge.ErrorMsg)
        self.assertTrue(edge.Shape.isNull())

    def test_panel_live_selection_order_button_states_and_continuous_commit(self):
        panel = self.panel()
        count = self.doc.UndoCount
        self.select(self.pairs())
        self.assertEqual(panel.links, self.pairs())
        self.assertTrue(panel.buttons['NewProjectedLine'].isEnabled())
        self.assertFalse(panel.buttons['OffsetEdge'].isEnabled())
        self.assertTrue(panel.apply('NewProjectedLine'), panel.message.text())
        self.assertTrue(Gui.Control.activeDialog())
        self.assertEqual(panel.links, [])
        self.assertIsNone(panel.edge)
        first = [obj for obj in self.doc.Objects if isinstance(getattr(obj, 'Proxy', None), spatial.SpatialEdge)]
        self.assertEqual(len(first), 1)
        self.assertEqual(self.doc.UndoCount, count+1)
        self.select([(self.a, 'Edge1'), (self.b, 'Vertex1')])
        self.assertTrue(panel.buttons['OffsetEdge'].isEnabled())
        self.assertTrue(panel.buttons['EdgeTranslateB'].isEnabled())
        self.assertTrue(panel.buttons['EdgeTranslateE'].isEnabled())
        self.assertTrue(panel.apply('OffsetEdge'), panel.message.text())
        self.assertEqual(self.doc.UndoCount, count+2)
        panel.reject()
        self.assertFalse(panel._observing)
        self.doc.undo()
        self.doc.recompute()
        self.check(first[0], (10, 20, 50), (30, 40, 70))

    def test_panel_edit_updates_same_edge_then_returns_to_creation(self):
        edge = self.create()
        panel = self.panel(edge)
        self.assertEqual(panel.links, self.tracked(self.pairs()))
        self.assertEqual(panel.edge, edge)
        count = len(self.doc.Objects)
        self.select([(self.a, 'Edge1'), (self.b, 'Vertex1')])
        self.assertTrue(panel.apply('OffsetEdge'), panel.message.text())
        self.assertEqual(len(self.doc.Objects), count)
        self.assertIsNone(panel.edge)
        self.check(edge, (10, 20, 50), (30, 40, 50))
        self.select(self.pairs())
        self.assertTrue(panel.apply('NewProjectedLine'), panel.message.text())
        self.assertEqual(len(self.doc.Objects), count+1)
        panel.reject()

    def test_panel_multi_target_edit_updates_one_active_feature(self):
        edge = self.create()
        panel = self.panel(edge)
        count, undo = len(self.doc.Objects), self.doc.UndoCount
        self.select([(self.a, 'Edge1'), (self.b, 'Vertex1'), (self.b, 'Vertex2')])
        self.assertTrue(panel.buttons['OffsetEdge'].isEnabled())
        self.assertTrue(panel.buttons['EdgeTranslateB'].isEnabled())
        self.assertTrue(panel.apply('OffsetEdge'), panel.message.text())
        self.assertEqual(len(self.doc.Objects), count)
        self.assertEqual(self.doc.UndoCount, undo+1)
        self.assertEqual(len(edge.Shape.Edges), 2)
        self.check(edge, (10, 20, 50), (30, 40, 50), index=0)
        self.check(edge, (10, 20, 70), (30, 40, 70), index=1)
        self.assertIsNone(panel.edge)
        self.assertEqual(panel.links, [])
        self.assertTrue(Gui.Control.activeDialog())
        panel.reject()
        self.doc.undo()
        self.doc.recompute()
        self.assertEqual(len(self.doc.Objects), count)
        self.check(edge, (10, 20, 50), (30, 40, 70))

    def test_panel_can_repeat_a_shared_projection_and_reorder_pairs(self):
        self.b.delGeometry(0)
        self.b.addGeometry(Part.LineSegment(App.Vector(10, 50, 0), App.Vector(10, 70, 0)), False)
        self.doc.recompute()
        panel = self.panel()
        self.select([(self.a, 'Vertex1'), (self.b, 'Vertex1'), (self.b, 'Vertex2')])
        self.assertTrue(panel._append_hit(dict(Document=self.doc.Name, Object=self.a.Name, Component='Vertex1')))
        Gui.updateGui()
        self.drag_input(panel, 3, 2)
        expected = [(self.a, 'Vertex1'), (self.b, 'Vertex1'), (self.a, 'Vertex1'), (self.b, 'Vertex2')]
        self.assertEqual(panel.links, expected)
        self.assertTrue(panel.buttons['NewProjectedLine'].isEnabled())
        self.assertTrue(panel.apply('NewProjectedLine'), panel.message.text())
        edge = next(obj for obj in self.doc.Objects if isinstance(getattr(obj, 'Proxy', None), spatial.SpatialEdge))
        self.assertEqual(spatial.input_links(edge), self.tracked(expected))
        self.check(edge, (10, 20, 50), (10, 20, 70))
        panel.reject()

    def test_viewport_reclick_appends_duplicates_and_mouse_drag_preserves_them(self):
        self.a.Visibility = self.b.Visibility = False
        points = [self.source(Part.Vertex(App.Vector(x, 0, 0))) for x in (0, 30, 60)]
        for point in points:
            point.ViewObject.PointSize = 12
            point.Visibility = True
        self.parent.Visibility = True
        self.doc.recompute()
        panel = self.panel()
        view = Gui.activeDocument().activeView()
        view.viewAxonometric()
        view.fitAll()
        Gui.updateGui()
        QtTest.QTest.qWait(100)
        window = Gui.getMainWindow().findChild(QtWidgets.QMdiArea).activeSubWindow()
        viewport = next(widget for widget in window.findChildren(QtWidgets.QWidget)
                        if widget.inherits('QOpenGLWidget'))
        undo = self.doc.UndoCount
        for point in (points[0], points[1], points[0]):
            x, y = view.getPointOnScreen(point.Shape.Vertexes[0].Point)
            self.assertIsNotNone(view.getObjectInfo((x, y)))
            QtTest.QTest.mouseClick(viewport, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
                                    QtCore.QPoint(x, viewport.height()-y-1))
            QtTest.QTest.qWait(30)
        self.assertEqual(panel.links, [(points[0], 'Vertex1'), (points[1], 'Vertex1'), (points[0], 'Vertex1')])
        self.drag_input(panel, 2, 0)
        self.assertEqual(panel.links, [(points[0], 'Vertex1'), (points[0], 'Vertex1'), (points[1], 'Vertex1')])
        panel.inputs.setCurrentRow(0)
        panel.remove_input()
        self.assertEqual(panel.links, [(points[0], 'Vertex1'), (points[1], 'Vertex1')])
        self.assertTrue(panel.buttons['NewLine'].isEnabled())
        self.assertEqual(self.doc.UndoCount, undo)
        panel.reject()

    def test_viewport_edge_vertices_match_normal_selection_with_task_open(self):
        self.b.Visibility = False
        line = self.source(Part.makeLine(App.Vector(-30, -20, 0), App.Vector(-10, 10, 0)))
        spline = self.spline()
        for obj in (line, spline, self.a):
            obj.Visibility = True
            obj.ViewObject.PointSize = 8
        self.parent.Visibility = True
        self.doc.recompute()
        view = Gui.activeDocument().activeView()
        view.viewTop()
        view.fitAll()
        Gui.updateGui()
        QtTest.QTest.qWait(100)
        window = Gui.getMainWindow().findChild(QtWidgets.QMdiArea).activeSubWindow()
        viewport = next(widget for widget in window.findChildren(QtWidgets.QWidget)
                        if widget.inherits('QOpenGLWidget'))
        picks = []
        for obj in (line, spline, self.a):
            edge = obj.Shape.Edges[0]
            picks.extend([(obj, 'Vertex1', obj.Shape.Vertexes[0].Point),
                          (obj, 'Vertex2', obj.Shape.Vertexes[-1].Point),
                          (obj, 'Edge1', edge.valueAt((edge.FirstParameter+edge.LastParameter)/2))])

        def click(point):
            x, y = view.getPointOnScreen(point)
            QtTest.QTest.mouseClick(viewport, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
                                    QtCore.QPoint(x, viewport.height()-y-1))
            QtTest.QTest.qWait(30)

        for vertices_only in (False, True):
            if vertices_only:
                Gui.Selection.addSelectionGate('SELECT Part::Feature SUBELEMENT Vertex SELECT App::Link SUBELEMENT Vertex')
            try:
                choices = [pick for pick in picks if not vertices_only or pick[1].startswith('Vertex')]
                for obj, name, point in choices:
                    Gui.Selection.clearSelection()
                    click(point)
                    self.assertEqual(ui.selected_inputs(), [(obj, name)], 'Normal selection: '+obj.Name+'.'+name)
                Gui.Selection.clearSelection()
                panel = self.panel()
                expected = []
                for obj, name, point in choices+choices[:1]:
                    click(point)
                    expected.append((obj, name))
                    self.assertEqual(self.tracked(panel.links), self.tracked(expected),
                                     'Task selection: '+obj.Name+'.'+name)
                panel.reject()
            finally:
                if vertices_only:
                    Gui.Selection.removeSelectionGate()

    def test_preview_switches_modes_updates_sources_and_never_edits_document(self):
        panel = self.panel()
        objects, undo = len(self.doc.Objects), self.doc.UndoCount
        self.select([(self.a, 'Edge1'), (self.b, 'Vertex1'), (self.b, 'Vertex2')])
        self.assertTrue(panel.preview.isChecked())
        self.assertEqual(panel.preview_label.text(), 'OffsetEdge')
        self.assertEqual(len(panel.preview_shape.shape.Edges), 2)
        self.assertAlmostEqual(panel.preview_shape.shape.Edges[0].BoundBox.ZMin, 50)
        scene, node = panel.preview_shape.scene, panel.preview_shape.root
        self.assertGreaterEqual(scene.findChild(node), 0)
        from pivy import coin
        lines = coin.SoSearchAction()
        lines.setType(coin.SoLineSet.getClassTypeId())
        lines.setInterest(coin.SoSearchAction.ALL)
        lines.apply(node)
        self.assertEqual(lines.getPaths().getLength(), 2)
        bounds = coin.SoGetBoundingBoxAction(coin.SbViewportRegion(1000, 700))
        bounds.apply(node)
        box = bounds.getBoundingBox()
        self.assertAlmostEqual(box.getMin().getValue()[2], 50)
        self.assertAlmostEqual(box.getMax().getValue()[2], 70)
        panel.refresh()
        self.assertEqual(panel.preview_shape.root, node)
        hover = QtGui.QEnterEvent(QtCore.QPointF(), QtCore.QPointF(), QtCore.QPointF())
        QtWidgets.QApplication.sendEvent(panel.buttons['EdgeTranslateB'], hover)
        self.assertEqual(panel.preview_label.text(), 'EdgeTranslateB')
        actual = spatial.endpoints(panel.preview_shape.shape.Edges[0])[0]
        self.assertLess((actual-App.Vector(10, 0, 50)).Length, 1e-6)
        self.b.Placement.Base.z += 5
        self.doc.recompute()
        panel.refresh()
        actual = spatial.endpoints(panel.preview_shape.shape.Edges[0])[0]
        self.assertLess((actual-App.Vector(10, 0, 55)).Length, 1e-6)
        panel.preview.setChecked(False)
        self.assertIsNone(panel.preview_shape.root)
        self.assertEqual(scene.findChild(node), -1)
        panel.preview.setChecked(True)
        self.assertIsNotNone(panel.preview_shape.root)
        self.assertEqual(len(self.doc.Objects), objects)
        self.assertEqual(self.doc.UndoCount, undo)
        panel.clear_inputs()
        self.assertIsNone(panel.preview_shape.root)
        self.select(self.pairs())
        scene, node = panel.preview_shape.scene, panel.preview_shape.root
        panel.reject()
        self.assertIsNone(panel.preview_shape.root)
        self.assertEqual(scene.findChild(node), -1)

    def test_no_container_disables_actions_and_external_close_detaches_observers(self):
        view = Gui.activeDocument().activeView()
        for role in ('pdbody', 'part', 'assembly'):
            view.setActiveObject(role, None)
        self.select(self.pairs())
        panel = self.panel()
        self.assertFalse(any(button.isEnabled() for button in panel.buttons.values()))
        view.setActiveObject('part', self.parent)
        panel.refresh()
        self.assertTrue(panel.buttons['NewProjectedLine'].isEnabled())
        Gui.Control.closeDialog()
        Gui.updateGui()
        QtWidgets.QApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self.assertFalse(panel._observing)


class SpatialBodyTests(unittest.TestCase):
    def test_body_batch_preserves_history_visibility_and_undo(self):
        previous = App.ActiveDocument
        doc, body, a, b = create_fixture('SpatialBodyBatchTest', body=True)
        try:
            stock = body.newObject('PartDesign::Feature', 'Stock')
            stock.Shape = Part.makeBox(2, 3, 4)
            finish = body.newObject('PartDesign::Feature', 'Finish')
            finish.Shape = Part.makeBox(2, 3, 3)
            doc.recompute()
            a.Visibility, b.Visibility = True, False
            stock.Visibility, finish.Visibility = False, True
            members, tip = list(body.Group), body.Tip
            bases = [(obj, obj.BaseFeature) for obj in members if 'BaseFeature' in obj.PropertiesList]
            visible = [(obj, obj.Visibility) for obj in members]
            volume, undo = body.Shape.Volume, doc.UndoCount
            outputs = spatial.apply_spatial_edges([(a, 'Edge1'), (b, 'Vertex1'), (b, 'Vertex2')],
                                                  'OffsetEdge', parent=body)
            self.assertEqual(len(outputs), 1)
            self.assertEqual(len(outputs[0].Shape.Edges), 2)
            self.assertEqual(body.Group, members+outputs)
            self.assertEqual(body.Tip, tip)
            self.assertAlmostEqual(body.Shape.Volume, volume)
            self.assertTrue(all(obj.BaseFeature == base for obj, base in bases))
            self.assertTrue(all(obj.Visibility == state for obj, state in visible))
            self.assertTrue(all(obj.BaseFeature is None and obj.Visibility for obj in outputs))
            self.assertEqual(doc.UndoCount, undo+1)
            names = [obj.Name for obj in outputs]
            doc.undo()
            doc.recompute()
            self.assertTrue(all(doc.getObject(name) is None for name in names))
            self.assertEqual(body.Group, members)
            self.assertEqual(body.Tip, tip)
            self.assertTrue(all(obj.BaseFeature == base for obj, base in bases))
            self.assertTrue(all(obj.Visibility == state for obj, state in visible))
        finally:
            finish_transaction(doc, abort=True)
            App.closeDocument(doc.Name)
            if previous:
                App.setActiveDocument(previous.Name)

    def test_body_edges_are_independent_visible_and_restore_the_native_history(self):
        previous = App.ActiveDocument
        workbench = Gui.activeWorkbench().name()
        Gui.activateWorkbench('FrameLabWorkbench')
        doc, body, a, b = create_fixture('SpatialBodyTest', body=True)
        try:
            stock = body.newObject('PartDesign::Feature', 'Stock')
            stock.Shape = Part.makeBox(2, 3, 4)
            doc.recompute()
            one = spatial.create_spatial_edge([(a, 'Edge1'), (b, 'Vertex1')], 'OffsetEdge', parent=body)
            one.Label = 'SpatialBodyTest_IndependentEdge'
            two = spatial.create_spatial_edge([(one, 'Edge1'), (a, 'Vertex2')], 'EdgeTranslateE', parent=body)
            self.assertEqual(one.TypeId, 'PartDesign::FeaturePython')
            self.assertIsNone(one.BaseFeature)
            self.assertIsNone(two.BaseFeature)
            self.assertEqual(body.Tip, stock)
            self.assertIsNone(stock.BaseFeature)
            self.assertAlmostEqual(body.Shape.Volume, 24)
            self.assertTrue(stock.Visibility and one.Visibility and two.Visibility)
            self.assertEqual(one.ViewObject.TypeId, 'PartGui::ViewProviderPartExt')
            name = one.Name
            filename = Path(__file__).resolve().parents[1]/'freecad/framelab/dev/temp/spatial_body.FCStd'
            doc.saveAs(str(filename))
            App.closeDocument(doc.Name)
            doc = App.openDocument(str(filename))
            doc.recompute()
            one = doc.getObject(name)
            self.assertIsNone(one.BaseFeature)
            self.assertEqual(one.ViewObject.TypeId, 'PartGui::ViewProviderPartExt')
            Gui.updateGui()
            self.assertTrue(one.Visibility)
            Gui.Selection.clearSelection()
            Gui.Selection.addSelection(one)
            Gui.updateGui()
            tree = next(t for t in Gui.getMainWindow().findChildren(QtWidgets.QTreeWidget)
                        if t.metaObject().className() == 'Gui::TreeWidget' and t.isVisible())
            # Expanding a restored document lazily rebuilds its tree items.
            # Reacquire the row after each expansion instead of retaining Qt
            # item pointers across that rebuild.
            for _ in range(8):
                QtWidgets.QApplication.processEvents()
                # Other open documents may also contain an object named Edge.
                items = tree.findItems(one.Label, QtCore.Qt.MatchExactly | QtCore.Qt.MatchRecursive, 0)
                self.assertTrue(items)
                item = items[0]
                index = QtCore.QPersistentModelIndex(tree.indexFromItem(item))
                collapsed = None
                ancestor = QtCore.QModelIndex(index).parent()
                while ancestor.isValid():
                    if not tree.isExpanded(ancestor):
                        collapsed = QtCore.QPersistentModelIndex(ancestor)
                    ancestor = ancestor.parent()
                if collapsed is not None:
                    tree.expand(QtCore.QModelIndex(collapsed))
                    continue
                tree.scrollTo(QtCore.QModelIndex(index))
                if not index.isValid():
                    continue
                point = tree.visualRect(QtCore.QModelIndex(index)).center()
                break
            else:
                self.fail('Could not expose the restored spatial edge tree row')
            QtTest.QTest.mouseClick(tree.viewport(), QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, point)
            QtTest.QTest.mouseDClick(tree.viewport(), QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
                                    point)
            self.assertTrue(Gui.Control.activeDialog())
            self.assertEqual(ui._panel.edge, one)
            self.assertEqual(ui._panel.links, spatial.input_links(one))
            ui._panel.reject()
        finally:
            if Gui.Control.activeDialog():
                Gui.Control.closeDialog()
            finish_transaction(doc, abort=True)
            App.closeDocument(doc.Name)
            if previous:
                App.setActiveDocument(previous.Name)
            Gui.activateWorkbench(workbench)
