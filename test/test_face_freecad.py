"""Closed-edge face geometry, source tracking and GUI integration in FreeCAD."""

from pathlib import Path
import unittest

import FreeCAD as App
import FreeCADGui as Gui
import Part
import Sketcher

from freecad.framelab.core import create_face
from freecad.framelab.core.face import _same_boundary
from freecad.framelab.gui import commands


class FaceTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.selection = [(s.Object, list(s.SubElementNames)) for s in Gui.Selection.getSelectionEx()]
        self.doc = App.newDocument('FrameLabFaceTest')
        self.doc.UndoMode = 1

    def tearDown(self):
        App.closeDocument(self.doc.Name)
        if self.previous and self.previous.Name in App.listDocuments():
            App.setActiveDocument(self.previous.Name)
        Gui.Selection.clearSelection()
        for obj, names in self.selection:
            for name in names or ['']:
                Gui.Selection.addSelection(obj, name)

    def source(self, shape, parent=None):
        obj = self.doc.addObject('Part::Feature', 'Source')
        obj.Shape = shape
        if parent:
            parent.addObject(obj)
        return obj

    def rectangle(self, parent=None):
        points = [App.Vector(x, y, 0) for x, y in ((0, 0), (20, 0), (20, 10), (0, 10))]
        return self.source(Part.makePolygon(points + points[:1]), parent)

    def check(self, face, area):
        self.assertEqual(face.ErrorMsg, '')
        self.assertEqual(face.Shape.ShapeType, 'Face')
        self.assertTrue(face.Shape.isValid())
        self.assertAlmostEqual(face.Shape.Area, area, places=4)

    def test_unordered_subelements_and_source_edit(self):
        source = self.rectangle()
        face = create_face([(source, ['Edge3', 'Edge1', 'Edge4', 'Edge2'])])
        self.check(face, 200)
        source.Shape = Part.makePolygon([App.Vector(x, y, 0) for x, y in
                                        ((0, 0), (30, 0), (30, 10), (0, 10), (0, 0))])
        self.doc.recompute()
        self.check(face, 300)
        source.Shape = Part.makeLine(App.Vector(), App.Vector(1, 0, 0))
        self.doc.recompute()
        self.assertTrue(face.ErrorMsg)
        self.assertTrue(face.Shape.isNull())
        source.Shape = self.rectangle().Shape
        self.doc.recompute()
        self.check(face, 200)

    def test_curved_sketches_and_lines(self):
        spline = Part.BSplineCurve()
        spline.interpolate([App.Vector(0, 0, 0), App.Vector(10, 8, 0), App.Vector(20, 0, 0)])
        sketches = []
        for z in (0, 30):
            sketch = self.doc.addObject('Sketcher::SketchObject', 'Sketch')
            sketch.addGeometry(spline, False)
            sketch.Placement.Base.z = z
            sketches.append(sketch)
        left = self.source(Part.makeLine(App.Vector(), App.Vector(0, 0, 30)))
        right = self.source(Part.makeLine(App.Vector(20, 0, 30), App.Vector(20, 0, 0)))
        self.doc.recompute()
        links = [(obj, ['Edge1']) for obj in (left, sketches[1], right, sketches[0])]
        face = create_face(links)
        self.assertEqual(face.ErrorMsg, '')
        self.assertTrue(face.Shape.isValid())
        self.assertAlmostEqual(face.Shape.Area, spline.toShape().Length * 30, delta=0.01)
        self.assertTrue(_same_boundary(face.Shape, [obj.getSubObject('Edge1') for obj, _ in links]))

    def test_circle_and_whole_wire(self):
        circle = self.source(Part.makeCircle(5))
        face = create_face([(circle, [])])
        self.check(face, 25 * 3.141592653589793)
        self.check(create_face([(self.rectangle(), [])]), 200)

    def test_nonplanar_filling(self):
        wire = self.source(Part.makePolygon([App.Vector(*p) for p in
            ((0, 0, 0), (20, 0, 0), (25, 10, 3), (10, 20, 0), (0, 10, 2), (0, 0, 0))]))
        face = create_face([(wire, [])])
        self.assertEqual(face.ErrorMsg, '')
        self.assertTrue(face.Shape.isValid())
        self.assertEqual(len(face.Shape.Edges), 5)
        self.assertTrue(_same_boundary(face.Shape, wire.Shape.Edges))

    def test_crossing_boundary_is_rejected(self):
        wire = self.source(Part.makePolygon([App.Vector(x, y, 0) for x, y in
            ((0, 0), (20, 10), (0, 10), (20, 0), (0, 0))]))
        with self.assertRaisesRegex(ValueError, 'crossing'):
            create_face([(wire, [])])

    def test_nested_container_motion_and_output_placement(self):
        source_part = self.doc.addObject('App::Part', 'SourcePart')
        outer = self.doc.addObject('App::Part', 'Outer')
        output_part = self.doc.addObject('App::Part', 'OutputPart')
        outer.addObject(output_part)
        source_part.Placement = App.Placement(App.Vector(30, 40, 50), App.Rotation(App.Vector(1, 2, 3), 27))
        outer.Placement.Base = App.Vector(-50, 15, 70)
        output_part.Placement = App.Placement(App.Vector(5, 6, 7), App.Rotation(App.Vector(0, 1, 0), 45))
        source = self.rectangle(source_part)
        face = create_face([(source, [])], parent=output_part)
        for _ in range(2):
            self.doc.recompute()
            self.check(face, 200)
            actual = output_part.getGlobalPlacement().multVec(face.Shape.CenterOfMass)
            expected = source_part.getGlobalPlacement().multVec(source.Shape.CenterOfMass)
            self.assertLess((actual - expected).Length, 1e-6)
            source_part.Placement.Base.x += 15
            output_part.Placement.Base.y += 10
            face.Placement = App.Placement(App.Vector(3, 4, 5), App.Rotation(App.Vector(1, 0, 0), 20))

    def test_invalid_boundaries_create_no_objects(self):
        wire = self.rectangle()
        extra = self.source(Part.makeLine(App.Vector(50, 0, 0), App.Vector(60, 0, 0)))
        solid = self.source(Part.makeBox(1, 1, 1))
        cases = [[], [(wire, ['Edge1', 'Edge2', 'Edge3'])],
                 [(wire, []), (extra, [])], [(wire, ['Vertex1'])], [(solid, [])],
                 [(wire, ['Edge1', 'Edge2', 'Edge3', 'Edge4', 'Edge1'])]]
        names = [obj.Name for obj in self.doc.Objects]
        for links in cases:
            with self.subTest(links=links):
                with self.assertRaises((ValueError, Part.OCCError)):
                    create_face(links)
                self.assertEqual([obj.Name for obj in self.doc.Objects], names)

    def test_command_active_part_and_undo_redo(self):
        part = self.doc.addObject('App::Part', 'Scope')
        body = self.doc.addObject('PartDesign::Body', 'Body')
        part.addObject(body)
        source = self.rectangle(part)
        view = Gui.activeDocument().activeView()
        view.setActiveObject('part', part)
        view.setActiveObject('pdbody', body)
        Gui.Selection.clearSelection()
        for name in ('Edge3', 'Edge1', 'Edge4', 'Edge2'):
            Gui.Selection.addSelection(source, name)
        commands.face_from_closed_edges()
        face = Gui.Selection.getSelection()[0]
        name = face.Name
        self.assertEqual(face.getParentGeoFeatureGroup(), part)
        self.assertNotIn(face, body.Group)
        self.check(face, 200)
        self.doc.undo()
        self.assertIsNone(self.doc.getObject(name))
        self.doc.redo()
        self.doc.recompute()
        self.check(self.doc.getObject(name), 200)

    def test_save_restore_and_source_delete(self):
        source = self.rectangle()
        face = create_face([(source, [])])
        filename = Path(__file__).resolve().parents[1] / 'freecad/framelab/dev/temp/face_test.FCStd'
        source_name, face_name = source.Name, face.Name
        self.doc.saveAs(str(filename))
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(str(filename))
        face = self.doc.getObject(face_name)
        self.doc.recompute()
        self.check(face, 200)
        self.doc.removeObject(source_name)
        self.doc.recompute()
        self.assertTrue(face.ErrorMsg)
        self.assertTrue(face.Shape.isNull())
