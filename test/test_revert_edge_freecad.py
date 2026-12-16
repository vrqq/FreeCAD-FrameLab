"""Linked endpoint reversal and its GUI command, inside FreeCAD."""

import unittest

import FreeCAD as App
import FreeCADGui as Gui
import Part

from freecad.framelab.core import create_body, create_line, rectangle_profil, revert_edge
from freecad.framelab.gui import commands


class RevertEdgeTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.selection = [(s.Object, list(s.SubElementNames))
                          for s in Gui.Selection.getSelectionEx()]
        self.doc = App.newDocument("FrameLabRevertEdgeTest")
        self.doc.UndoMode = 1

    def tearDown(self):
        App.closeDocument(self.doc.Name)
        if self.previous:
            App.setActiveDocument(self.previous.Name)
        Gui.Selection.clearSelection()
        for obj, names in self.selection:
            for name in names or [""]:
                Gui.Selection.addSelection(obj, name)

    def line(self):
        source = self.doc.addObject("Part::Feature", "Source")
        source.Shape = Part.makeLine(App.Vector(), App.Vector(0, 0, 100))
        return create_line((source, ["Vertex1"]), (source, ["Vertex2"]))

    def test_reverse_updates_body_and_is_one_undo(self):
        line = self.line()
        body = create_body(line, rectangle_profil(self.doc))
        start, end = line.StartPoint, line.EndPoint
        volume = body.Shape.Volume
        count = self.doc.UndoCount

        revert_edge(line)
        self.assertEqual((line.StartPoint, line.EndPoint), (end, start))
        self.assertEqual(line.ErrorMsg, "")
        self.assertLess((line.Shape.Vertexes[0].Point - App.Vector(0, 0, 100)).Length, 1e-6)
        self.assertEqual(body.Tip.ErrorMsg, "")
        self.assertAlmostEqual(body.Shape.Volume, volume)
        self.assertLess((body.getGlobalPlacement().Base - App.Vector(0, 0, 100)).Length, 1e-6)
        self.assertEqual(self.doc.UndoCount, count + 1)

        self.doc.undo()
        self.doc.recompute()
        self.assertEqual((line.StartPoint, line.EndPoint), (start, end))
        self.assertLess(line.Shape.Vertexes[0].Point.Length, 1e-6)
        self.doc.redo()
        self.doc.recompute()
        self.assertEqual((line.StartPoint, line.EndPoint), (end, start))
        self.assertEqual(body.Tip.ErrorMsg, "")

    def test_reverse_preserves_sketch_links_and_container_placement(self):
        parent = self.doc.addObject("App::Part", "Scope")
        parent.Placement = App.Placement(App.Vector(20, 30, 40),
                                         App.Rotation(App.Vector(1, 2, 3), 25))
        sketch = self.doc.addObject("Sketcher::SketchObject", "Sketch")
        sketch.addGeometry(Part.LineSegment(App.Vector(), App.Vector(0, 10, 0)), False)
        parent.addObject(sketch)
        self.doc.recompute()
        line = create_line((sketch, ["Vertex1"]), (sketch, ["Vertex2"]), parent=parent)
        start, end = line.StartPoint, line.EndPoint
        placement = line.Placement
        revert_edge(line)
        self.assertEqual((line.StartPoint, line.EndPoint), (end, start))
        self.assertEqual(line.getParentGeoFeatureGroup(), parent)
        self.assertEqual(line.Placement, placement)
        self.assertLess((line.Shape.Vertexes[0].Point - App.Vector(0, 10, 0)).Length, 1e-6)
        sketch.moveGeometry(0, 2, App.Vector(0, 25, 0), 0)
        self.doc.recompute()
        self.assertEqual(line.ErrorMsg, "")
        self.assertLess((line.Shape.Vertexes[0].Point - App.Vector(0, 25, 0)).Length, 1e-6)
        revert_edge(line)
        self.assertEqual((line.StartPoint, line.EndPoint), (start, end))

    def test_command_registration_selection_and_invalid_input(self):
        commands.register()
        self.assertIn("FrameLab_RevertEdge", commands.COMMANDS)
        self.assertIn("FrameLab_RevertEdge", Gui.listCommands())
        line = self.line()
        start, end = line.StartPoint, line.EndPoint
        Gui.Selection.clearSelection()
        with self.assertRaises(ValueError):
            commands.revert_edge()
        Gui.Selection.addSelection(line, "Edge1")
        Gui.runCommand("FrameLab_RevertEdge", 0)
        self.assertEqual((line.StartPoint, line.EndPoint), (end, start))
        self.assertEqual(Gui.Selection.getSelection(), [line])
        source = self.doc.getObject("Source")
        count = self.doc.UndoCount
        with self.assertRaisesRegex(ValueError, "LineFromPoint"):
            revert_edge(source)
        self.assertEqual(self.doc.UndoCount, count)
        Gui.Selection.addSelection(source)
        with self.assertRaises(ValueError):
            commands.revert_edge()
