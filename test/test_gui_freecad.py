"""Task-panel transactions and GUI contracts, in the running FreeCAD GUI."""

import unittest

import FreeCAD as App
import FreeCADGui as Gui
import Part

from freecad.framelab.core import create_body, rectangle_profil, add_miter
from freecad.framelab.gui.panels import CreateBodyPanel, EditPanel


class GuiTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.doc = App.newDocument("FrameLabGuiTest")
        self.doc.UndoMode = 1
        self.line = self.doc.addObject("Part::Feature", "Line")
        self.line.Shape = Part.makeLine(App.Vector(), App.Vector(0, 0, 100))
        self.body = create_body(self.line, rectangle_profil(self.doc))

    def tearDown(self):
        Gui.Control.closeDialog()
        self.doc.abortTransaction()
        App.closeDocument(self.doc.Name)
        if self.previous:
            App.setActiveDocument(self.previous.Name)

    def test_new_miter_preview_cancel_rolls_back_everything(self):
        names = [o.Name for o in self.doc.Objects]
        tip = self.body.Tip.Name
        count = self.doc.UndoCount
        panel = EditPanel(self.body, new_miter=True)
        Gui.Control.showDialog(panel)
        panel.extension.setText("-5 mm")
        self.assertTrue(panel.preview())
        panel.extension.setText("12 mm")
        self.assertTrue(panel.preview())
        panel.reject()
        self.assertEqual([o.Name for o in self.doc.Objects], names)
        self.assertEqual(self.body.Tip.Name, tip)
        self.assertEqual(self.doc.UndoCount, count)

    def test_edit_expression_accept_is_one_undo(self):
        m = add_miter(self.body)
        count = self.doc.UndoCount
        panel = EditPanel(m)
        Gui.Control.showDialog(panel)
        panel.extension.setText("=2 * 5 mm")
        self.assertTrue(panel.accept())
        self.assertAlmostEqual(m.Extension.Value, 10)
        self.assertEqual(self.doc.UndoCount, count + 1)
        self.doc.undo()
        self.doc.recompute()
        self.assertAlmostEqual(m.Extension.Value, 0)

    def test_invalid_preview_and_edit_cancel(self):
        m = add_miter(self.body, extension=5)
        volume = m.Shape.Volume
        panel = EditPanel(m)
        Gui.Control.showDialog(panel)
        for field in panel.normal:
            field.setValue(0)
        self.assertFalse(panel.accept())
        self.assertTrue(m.ErrorMsg)
        self.assertIn("warning", m.ViewObject.Proxy.getIcon())
        panel.reject()
        self.assertEqual(m.ErrorMsg, "")
        self.assertAlmostEqual(m.Shape.Volume, volume)

    def test_create_body_panel_atomic_undo_and_failure(self):
        names = [o.Name for o in self.doc.Objects]
        count = self.doc.UndoCount
        panel = CreateBodyPanel((self.line, [""]))
        Gui.Control.showDialog(panel)
        panel.profil_selector.path.setText(self.body.Tip.Profil.Name)
        panel.auto_reference.setChecked(False)
        for field in panel.reference:
            field.setValue(0)
        self.assertFalse(panel.accept())
        self.assertEqual([o.Name for o in self.doc.Objects], names)
        panel.reference[0].setValue(1)
        self.assertTrue(panel.accept())
        self.assertEqual(self.doc.UndoCount, count + 1)
        self.doc.undo()
        self.doc.recompute()
        self.assertEqual([o.Name for o in self.doc.Objects], names)

    def test_init_double_click_and_delete_protection(self):
        init = self.body.Tip
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(init)
        self.assertFalse(init.ViewObject.Proxy.onDelete(init.ViewObject, []))
        self.assertTrue(init.ViewObject.Proxy.doubleClicked(init.ViewObject))
        self.assertTrue(Gui.Control.activeDialog())
        Gui.Control.closeDialog()
        self.doc.abortTransaction()

    def test_base_path_reference_precedes_init_in_tree(self):
        reference = self.body.BasePathReference
        self.assertFalse(reference.Visibility)
        self.assertTrue(reference.ViewObject.ShowInTree)
        self.assertEqual(len(self.body.AttachmentSupport), 1)
        support, names = self.body.AttachmentSupport[0]
        self.assertEqual(support, reference)
        self.assertEqual(tuple(names), ('Edge1',))
        self.assertEqual(reference.Shape.ShapeType, 'Edge')
        self.assertEqual(self.body.Group, [reference, self.body.Tip])


def run_tests():
    return unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(GuiTests))


if __name__ == "__main__":
    run_tests()
