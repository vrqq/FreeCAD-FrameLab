"""Native sketch subelement tracking through topology changes and persistence."""

from pathlib import Path
import unittest
from unittest.mock import patch

import FreeCAD as App
import Part
import Sketcher

from freecad.framelab.core import create_body, create_face, create_line, rectangle_profil
from freecad.framelab.core import spatial_edge as spatial
from freecad.framelab.core.geometry import path_edge
from freecad.framelab.core.subelements import display_name, subelement_shape
from freecad.framelab.core.transaction import finish_transaction


class SubelementTrackingTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.doc = App.newDocument('SubelementTrackingTest')
        self.doc.UndoMode = 1
        self.parent = self.doc.addObject('App::Part', 'Frame')
        self.sketch = self.doc.addObject('Sketcher::SketchObject', 'Sketch')
        self.parent.addObject(self.sketch)
        self.sketch.addGeometry([
            Part.LineSegment(App.Vector(), App.Vector(10, 0, 0)),
            Part.LineSegment(App.Vector(10, 0, 0), App.Vector(10, 20, 0)),
        ], False)
        self.anchor = self.doc.addObject('Part::Feature', 'Anchor')
        self.anchor.Shape = Part.Vertex(App.Vector(30, 40, 50))
        self.parent.addObject(self.anchor)
        self.doc.recompute()
        self.vertex = next('Vertex'+str(i+1) for i, v in enumerate(self.sketch.Shape.Vertexes)
                           if (v.Point-App.Vector(10, 20, 0)).Length < 1e-7)
        self.line = create_line((self.sketch, [self.vertex]), self.anchor, parent=self.parent)
        self.spatial = spatial.create_spatial_edge(
            [(self.sketch, self.vertex), (self.anchor, 'Vertex1')], 'NewLine', parent=self.parent)
        self.copy = spatial.create_spatial_edge(
            [(self.sketch, 'Edge2'), (self.anchor, 'Vertex1')], 'EdgeTranslateB', parent=self.parent)
        self.body = create_body((self.sketch, ['Edge2']), rectangle_profil(self.doc, 2, 3))

    def tearDown(self):
        finish_transaction(self.doc, abort=True)
        App.closeDocument(self.doc.Name)
        if self.previous and self.previous.Name in App.listDocuments():
            App.setActiveDocument(self.previous.Name)

    def check(self, end=(10, 20, 0)):
        end = App.Vector(*end)
        for obj in (self.line, self.spatial, self.copy, self.body.Tip, self.body.BasePathReference):
            self.assertEqual(obj.ErrorMsg, '', obj.Name)
            self.assertTrue(obj.Shape.isValid(), obj.Name)
            obj.OutListRecursive
        for obj in (self.line, self.spatial):
            self.assertLess((obj.Shape.Vertexes[0].Point-end).Length, 1e-7)
            self.assertLess((obj.Shape.Vertexes[-1].Point-App.Vector(30, 40, 50)).Length, 1e-7)
        start = App.Vector(10, 0, 0)
        self.assertLess((self.copy.Shape.Vertexes[-1].Point-(App.Vector(30, 40, 50)+end-start)).Length, 1e-7)
        edge = path_edge(self.body)
        self.assertLess((edge.valueAt(edge.FirstParameter)-start).Length, 1e-7)
        self.assertLess((edge.valueAt(edge.LastParameter)-end).Length, 1e-7)
        self.assertAlmostEqual(self.body.Tip.Shape.Volume, 6*(end-start).Length, places=5)

    def add_preceding_edge(self):
        self.sketch.addGeometry(Part.LineSegment(App.Vector(-10, 0, 0), App.Vector()), False)
        self.doc.recompute()

    def restore_file(self):
        names = [o.Name for o in (self.parent, self.sketch, self.anchor, self.line,
                                 self.spatial, self.copy, self.body)]
        path = Path(__file__).resolve().parents[1]/'freecad/framelab/dev/temp/subelement_tracking.FCStd'
        self.doc.saveAs(str(path))
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(str(path))
        (self.parent, self.sketch, self.anchor, self.line,
         self.spatial, self.copy, self.body) = [self.doc.getObject(name) for name in names]
        self.doc.recompute()

    def test_added_line_renumbers_vertex_without_retargeting(self):
        self.add_preceding_edge()
        self.assertGreater((self.sketch.getSubObject(self.vertex).Point-App.Vector(10, 20, 0)).Length, 1e-7)
        self.check()
        # Tracking is based on geometry identity, not saved point coordinates.
        self.sketch.moveGeometry(1, 2, App.Vector(15, 25, 0), 0)
        self.doc.recompute()
        self.check((15, 25, 0))

    def test_decorated_public_names_create_lines_and_keep_stable_references(self):
        # Real native ElementMap aliases matching the user's ;SKT;:H,V history.
        shape = self.sketch.Shape.copy()
        shape.ElementMap = {alias+';:H,V;:H,V': index
                            for alias, index in shape.ElementMap.items()}
        self.sketch.Shape = shape
        self.assertIn(';SKT;:H,V;:H,V.', self.sketch.resolveSubElement(self.vertex)[1])
        line = create_line((self.sketch, [self.vertex]), self.anchor)
        edge = spatial.create_spatial_edge([(self.sketch, 'Edge2'), (self.anchor, 'Vertex1')],
                                           'EdgeTranslateB', parent=self.parent)
        self.assertEqual(line.ErrorMsg, '')
        self.assertLess((line.Shape.Vertexes[0].Point-App.Vector(10, 20, 0)).Length, 1e-7)
        self.assertEqual(display_name(*spatial.input_links(edge)[0]), 'Edge2')
        self.assertEqual(display_name(line.StartPoint[0], line.StartPoint[1][0]), self.vertex)
        with patch.object(spatial, 'spatial_edge_shape', wraps=spatial.spatial_edge_shape) as compute:
            edge.touch()
            self.doc.recompute()
            compute.assert_not_called()
        self.add_preceding_edge()
        self.assertEqual(line.ErrorMsg, '')
        self.assertLess((line.Shape.Vertexes[0].Point-App.Vector(10, 20, 0)).Length, 1e-7)

    def test_line_to_defining_external_sketch_vertex(self):
        sketch = self.doc.addObject('Sketcher::SketchObject', 'ExternalSketch')
        self.parent.addObject(sketch)
        sketch.Placement.Base.z = 40
        sketch.addExternal(self.sketch.Name, 'Edge2', True)
        self.doc.recompute()
        name = next('Vertex'+str(i+1) for i, vertex in enumerate(sketch.Shape.Vertexes)
                    if (vertex.Point-App.Vector(10, 20, 40)).Length < 1e-7)
        self.assertTrue(sketch.resolveSubElement(name)[1].startswith(';e'))
        line = create_line((self.sketch, [self.vertex]), (sketch, [name]))
        self.assertEqual(line.ErrorMsg, '')
        self.assertAlmostEqual(line.Shape.Length, 40)
        self.add_preceding_edge()
        self.assertEqual(line.ErrorMsg, '')
        self.assertAlmostEqual(line.Shape.Length, 40)

    def test_native_property_editor_retarget_captures_internal_identity(self):
        # Direct LinkSub assignment is the path used by the native GUI editor.
        self.line.StartPoint = (self.sketch, ['Vertex1'])
        self.doc.recompute()
        self.assertNotIn(';SKT', self.sketch.resolveSubElement(self.line.StartPoint[1][0])[1])
        self.add_preceding_edge()
        self.assertEqual(self.line.ErrorMsg, '')
        self.assertLess(self.line.Shape.Vertexes[0].Point.Length, 1e-7)
        self.sketch.setConstruction(0, True)
        self.doc.recompute()
        self.assertTrue(self.line.ErrorMsg)
        self.sketch.setConstruction(0, False)
        self.doc.recompute()
        self.assertEqual(self.line.ErrorMsg, '')
        self.assertLess(self.line.Shape.Vertexes[0].Point.Length, 1e-7)

    def test_property_retarget_undo_redo_and_restore(self):
        self.doc.openTransaction('Retarget Line endpoint')
        self.line.StartPoint = (self.sketch, ['Vertex1'])
        self.doc.recompute()
        self.doc.commitTransaction()
        self.assertLess(self.line.Shape.Vertexes[0].Point.Length, 1e-7)
        self.doc.undo()
        self.doc.recompute()
        self.check()
        self.doc.redo()
        self.doc.recompute()
        self.restore_file()
        self.add_preceding_edge()
        self.assertEqual(self.line.ErrorMsg, '')
        self.assertLess(self.line.Shape.Vertexes[0].Point.Length, 1e-7)

    def test_native_edge_property_edits_are_captured(self):
        self.body.Tip.ReferenceDirection = App.Vector(0, 0, 1)
        self.body.BasePathReference.BasePath = (self.sketch, ['Edge1'])
        self.copy.Input = [(self.sketch, ['Edge1']), (self.anchor, ['Vertex1'])]
        self.add_preceding_edge()
        self.assertEqual(self.body.Tip.ErrorMsg, '')
        self.assertAlmostEqual(self.body.Tip.Shape.Volume, 60)
        self.assertEqual(self.copy.ErrorMsg, '')
        self.assertAlmostEqual(self.copy.Shape.Length, 10)

    def test_spatial_vertex_modes_follow_external_anchor_after_local_edge_deletion(self):
        sketch = self.doc.addObject('Sketcher::SketchObject', 'SharedExternalVertices')
        self.parent.addObject(sketch)
        sketch.Placement.Base.z = 40
        sketch.addExternal(self.sketch.Name, 'Edge2', True)
        sketch.addGeometry([
            Part.LineSegment(App.Vector(10, 0, 0), App.Vector(30, 10, 0)),
            Part.LineSegment(App.Vector(30, 10, 0), App.Vector(10, 20, 0)),
        ], False)
        sketch.addConstraint([
            Sketcher.Constraint('Coincident', 0, 1, -3, 1),
            Sketcher.Constraint('Coincident', 1, 1, 0, 2),
            Sketcher.Constraint('Coincident', 1, 2, -3, 2),
        ])
        self.doc.recompute()
        vertex = next('Vertex'+str(i+1) for i, v in enumerate(sketch.Shape.Vertexes)
                      if (v.Point-App.Vector(10, 0, 40)).Length < 1e-7)
        direct = spatial.create_spatial_edge([(sketch, vertex), (self.anchor, 'Vertex1')],
                                            'NewLine', parent=self.parent)
        copy = spatial.create_spatial_edge([(self.sketch, 'Edge2'), (sketch, vertex)],
                                          'EdgeTranslateB', parent=self.parent)
        with patch.object(spatial, 'spatial_edge_shape', wraps=spatial.spatial_edge_shape) as compute:
            direct.touch()
            copy.touch()
            self.doc.recompute()
            compute.assert_not_called()
        sketch.delGeometry(1)
        sketch.delGeometry(0)
        self.doc.recompute()
        for obj in (direct, copy):
            self.assertEqual(obj.ErrorMsg, '')
            self.assertTrue(obj.Shape.isValid())
            self.assertLess((obj.Shape.Vertexes[0].Point-App.Vector(10, 0, 40)).Length, 1e-7)
        self.assertLess((copy.Shape.Vertexes[-1].Point-App.Vector(10, 20, 40)).Length, 1e-7)
        self.assertTrue(sketch.resolveSubElement(spatial.input_links(direct)[0][1])[1].startswith(';e'))

    def test_face_and_body_paths_follow_external_edge_identity_and_cache(self):
        source = self.doc.addObject('Sketcher::SketchObject', 'ExternalRectangleSource')
        self.parent.addObject(source)
        points = [App.Vector(x, y, 0) for x, y in ((0, 0), (20, 0), (20, 10), (0, 10))]
        source.addGeometry([Part.LineSegment(a, b) for a, b in zip(points, points[1:]+points[:1])], False)
        self.doc.recompute()
        sketch = self.doc.addObject('Sketcher::SketchObject', 'ExternalRectangle')
        self.parent.addObject(sketch)
        sketch.Placement.Base.z = 60
        for i in range(1, 5):
            sketch.addExternal(source.Name, 'Edge'+str(i), True)
        self.doc.recompute()
        face = create_face([(sketch, ['Edge1', 'Edge2', 'Edge3', 'Edge4'])])
        body = create_body((sketch, ['Edge1']), self.body.Tip.Profil)
        original_length = path_edge(body).Length
        from freecad.framelab.core import face as face_module
        with patch.object(face_module, 'face_from_edges', wraps=face_module.face_from_edges) as compute:
            face.touch()
            self.doc.recompute()
            compute.assert_not_called()
        sketch.addGeometry(Part.LineSegment(App.Vector(-10, 0, 0), App.Vector()), False)
        self.doc.recompute()
        self.assertEqual(face.ErrorMsg, '')
        self.assertAlmostEqual(face.Shape.Area, 200)
        self.assertEqual(body.Tip.ErrorMsg, '')
        self.assertAlmostEqual(body.Tip.Shape.Volume, 6*original_length)
        sketch.delGeometry(0)
        self.doc.recompute()
        self.assertEqual(face.ErrorMsg, '')
        self.assertAlmostEqual(face.Shape.Area, 200)
        self.assertEqual(body.Tip.ErrorMsg, '')
        self.assertAlmostEqual(body.Tip.Shape.Volume, 6*original_length)

    def test_construction_sequence_marks_missing_and_recovers(self):
        self.sketch.setConstruction(0, True)
        self.doc.recompute()
        self.check()
        self.sketch.setConstruction(1, True)
        self.doc.recompute()
        self.assert_missing()
        self.sketch.setConstruction(0, False)
        self.doc.recompute()
        self.assert_missing()
        self.sketch.setConstruction(1, False)
        self.doc.recompute()
        self.check()

    def assert_missing(self):
        for obj in (self.line, self.spatial, self.copy, self.body.Tip, self.body.BasePathReference):
            self.assertTrue(obj.ErrorMsg, obj.Name)
            self.assertTrue(obj.Shape.isNull(), obj.Name)
        with self.assertRaises(ValueError):
            subelement_shape(*spatial.input_links(self.spatial)[0])

    def test_delete_other_line_and_then_target_line(self):
        self.sketch.delGeometry(0)
        self.doc.recompute()
        self.check()
        self.sketch.delGeometry(0)
        self.doc.recompute()
        self.assert_missing()

    def test_save_reopen_then_edit_and_construction_recovery(self):
        self.add_preceding_edge()
        self.restore_file()
        self.check()
        self.sketch.delGeometry(0)
        self.doc.recompute()
        self.check()
        self.sketch.setConstruction(0, True)
        self.doc.recompute()
        self.assert_missing()
        # Persist the missing reference as well as the ordinary valid case.
        self.restore_file()
        self.assert_missing()
        self.sketch.setConstruction(0, False)
        self.doc.recompute()
        self.check()

    def test_undo_redo_topology_change(self):
        self.doc.openTransaction('Add sketch edge')
        self.add_preceding_edge()
        self.doc.commitTransaction()
        self.check()
        self.doc.undo()
        self.doc.recompute()
        self.check()
        self.doc.redo()
        self.doc.recompute()
        self.check()
        self.doc.openTransaction('Delete referenced line')
        self.sketch.delGeometry(1)
        self.doc.recompute()
        self.doc.commitTransaction()
        self.assert_missing()
        self.doc.undo()
        self.doc.recompute()
        self.check()

    def test_interleaved_and_duplicate_inputs_survive_topology_and_restore(self):
        other = self.doc.addObject('Sketcher::SketchObject', 'OtherSketch')
        self.parent.addObject(other)
        other.addGeometry(Part.LineSegment(App.Vector(10, 50, 0), App.Vector(10, 70, 0)), False)
        other.Placement.Rotation = App.Rotation(App.Vector(1, 0, 0), 90)
        self.doc.recompute()
        links = [(self.sketch, self.vertex), (other, 'Vertex1'),
                 (self.sketch, self.vertex), (other, 'Vertex2')]
        obj = spatial.create_spatial_edge(links, 'NewProjectedLine', parent=self.parent)
        name = obj.Name
        self.add_preceding_edge()
        self.restore_file()
        obj = self.doc.getObject(name)
        self.assertEqual(obj.ErrorMsg, '')
        links = spatial.input_links(obj)
        self.assertEqual([o.Name for o, _ in links], ['Sketch', 'OtherSketch', 'Sketch', 'OtherSketch'])
        self.assertEqual(links[0], links[2])
        self.assertNotEqual(links[0][1], self.vertex)
        self.assertLess((obj.Shape.Vertexes[0].Point-App.Vector(10, 20, 50)).Length, 1e-7)
        self.assertLess((obj.Shape.Vertexes[-1].Point-App.Vector(10, 20, 70)).Length, 1e-7)

    def test_deleted_batch_source_cannot_silently_reduce_outputs(self):
        second = self.doc.addObject('Part::Feature', 'SecondAnchor')
        second.Shape = Part.Vertex(App.Vector(70, 80, 90))
        self.parent.addObject(second)
        obj = spatial.create_spatial_edge(
            [(self.sketch, 'Edge2'), (self.anchor, 'Vertex1'), (second, 'Vertex1')],
            'EdgeTranslateB', parent=self.parent)
        self.assertEqual(len(obj.Shape.Edges), 2)
        self.doc.removeObject(second.Name)
        self.doc.recompute()
        self.assertIn('deleted', obj.ErrorMsg)
        self.assertTrue(obj.Shape.isNull())

    def test_face_boundary_tracks_edge_numbers(self):
        sketch = self.doc.addObject('Sketcher::SketchObject', 'Boundary')
        points = [App.Vector(x, y, 0) for x, y in ((0, 0), (20, 0), (20, 10), (0, 10))]
        sketch.addGeometry([Part.LineSegment(a, b) for a, b in zip(points, points[1:]+points[:1])], False)
        self.doc.recompute()
        face = create_face([(sketch, ['Edge1', 'Edge2', 'Edge3', 'Edge4'])])
        # Editing the native LinkSubList must use the same capture as creation.
        face.Edges = [(sketch, ['Edge1', 'Edge2', 'Edge3', 'Edge4'])]
        sketch.addGeometry(Part.LineSegment(App.Vector(-10, 0, 0), App.Vector()), False)
        self.doc.recompute()
        self.assertEqual(face.ErrorMsg, '')
        self.assertAlmostEqual(face.Shape.Area, 200)
        sketch.setConstruction(0, True)
        self.doc.recompute()
        self.assertTrue(face.ErrorMsg)
        self.assertTrue(face.Shape.isNull())
        sketch.setConstruction(0, False)
        self.doc.recompute()
        self.assertEqual(face.ErrorMsg, '')
        self.assertAlmostEqual(face.Shape.Area, 200)

    def test_replacing_geometry_without_its_id_does_not_retarget(self):
        old_id = self.sketch.getGeometryId(1)
        self.sketch.Geometry = [self.sketch.Geometry[0],
                                Part.LineSegment(App.Vector(10, 0, 0), App.Vector(15, 25, 0))]
        self.doc.recompute()
        self.assertNotEqual(self.sketch.getGeometryId(1), old_id)
        self.assert_missing()

    def test_whole_single_edge_sketch_is_captured_as_one_path(self):
        sketch = self.doc.addObject('Sketcher::SketchObject', 'SinglePath')
        sketch.addGeometry(Part.LineSegment(App.Vector(), App.Vector(0, 50, 0)), False)
        self.doc.recompute()
        body = create_body(sketch, self.body.Tip.Profil)
        sketch.addGeometry(Part.LineSegment(App.Vector(100, 0, 0), App.Vector(100, 10, 0)), False)
        self.doc.recompute()
        self.assertEqual(body.Tip.ErrorMsg, '')
        self.assertAlmostEqual(body.Tip.Shape.Volume, 300)

    def test_circle_seam_vertex_keeps_its_public_point_semantics(self):
        sketch = self.doc.addObject('Sketcher::SketchObject', 'Circle')
        sketch.addGeometry(Part.Circle(App.Vector(5, 7, 0), App.Vector(0, 0, 1), 10), False)
        self.doc.recompute()
        expected = sketch.Shape.Vertexes[0].Point
        line = create_line((sketch, ['Vertex1']), self.anchor)
        self.assertLess((line.Shape.Vertexes[0].Point-expected).Length, 1e-7)
        sketch.addGeometry(Part.LineSegment(App.Vector(-10, 0, 0), App.Vector()), False)
        self.doc.recompute()
        self.assertEqual(line.ErrorMsg, '')
        self.assertLess((line.Shape.Vertexes[0].Point-expected).Length, 1e-7)

    def test_copied_input_links_survive_internal_geometry_renumbering(self):
        links = spatial.input_links(self.spatial)
        self.sketch.delGeometry(0)
        self.doc.recompute()
        spatial.update_spatial_edge(self.spatial, inputs=links)
        self.check()

    def test_sketch_subelement_paths_through_a_container(self):
        line = create_line((self.parent, [self.sketch.Name+'.'+self.vertex]), self.anchor)
        face_sketch = self.doc.addObject('Sketcher::SketchObject', 'NestedBoundary')
        self.parent.addObject(face_sketch)
        points = [App.Vector(x, y, 0) for x, y in ((0, 0), (20, 0), (20, 10), (0, 10))]
        face_sketch.addGeometry([Part.LineSegment(a, b) for a, b in zip(points, points[1:]+points[:1])], False)
        self.doc.recompute()
        face = create_face([(self.parent, [face_sketch.Name+'.Edge'+str(i) for i in range(1, 5)])])
        self.add_preceding_edge()
        face_sketch.setConstruction(0, True)
        self.doc.recompute()
        self.assertTrue(face.ErrorMsg)
        face_sketch.setConstruction(0, False)
        self.doc.recompute()
        self.assertEqual(line.ErrorMsg, '')
        self.assertLess((line.Shape.Vertexes[0].Point-App.Vector(10, 20, 0)).Length, 1e-7)
        self.assertEqual(face.ErrorMsg, '')
        self.assertAlmostEqual(face.Shape.Area, 200)
