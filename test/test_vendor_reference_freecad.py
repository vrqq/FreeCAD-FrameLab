"""Focused tests for VendorReference and the new asset selection UI only."""

from dataclasses import replace
from pathlib import Path
import unittest
from unittest.mock import patch

import FreeCAD as App
import FreeCADGui as Gui
import Part
from PySide import QtCore, QtGui as QtWidgets

from freecad.framelab.core import create_body, rectangle_profil, load_vendor_profil
from freecad.framelab.core.vendor import (asset_catalogue, link_vendor_asset,
                                        hide_unused_assets, reference_group,
                                        collect_vendor_references, resolve_asset)
from freecad.framelab.gui.vendor_browser import AssetBrowser
from freecad.framelab.gui.panels import EditPanel, CreateBodyPanel
from freecad.framelab.core.transaction import finish_transaction


class VendorTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.doc = App.newDocument("VendorReferenceTest")
        self.doc.UndoMode = 1

    def tearDown(self):
        if Gui.Control.activeDialog():
            Gui.Control.closeDialog()
        finish_transaction(self.doc, abort=True)
        App.closeDocument(self.doc.Name)
        if self.previous and self.previous.Name in App.listDocuments():
            App.setActiveDocument(self.previous.Name)

    def body(self, profil=None):
        line = self.doc.addObject("Part::Feature", "Line")
        line.Shape = Part.makeLine(App.Vector(), App.Vector(0, 0, 100))
        return create_body(line, profil or rectangle_profil(self.doc))

    def test_lazy_import_aliases_reuse_and_document_scope(self):
        self.assertGreater(len(asset_catalogue()), 10)
        self.assertEqual(len(self.doc.Objects), 0)
        asset = link_vendor_asset("apas/ALU_P6_2020", self.doc)
        count = len(self.doc.Objects)
        self.assertEqual(reference_group(self.doc).Group, [asset])
        self.assertEqual(asset.Label, "apas/ALU_P6_2020")
        self.assertFalse(asset.Visibility)
        self.assertTrue(asset.ViewObject.ShowInTree)
        self.assertEqual(link_vendor_asset("apas/P6_2020", self.doc), asset)
        self.assertEqual(load_vendor_profil(self.doc, "apas_aluminum_profile", "P6-2020"), asset)
        self.assertEqual(len(self.doc.Objects), count)
        self.assertIsNone(App.getActiveTransaction())
        other = App.newDocument("VendorScopeTest")
        try:
            duplicate = link_vendor_asset(asset.AssetPath, other)
            self.assertNotEqual(duplicate.Document, asset.Document)
        finally:
            App.closeDocument(other.Name)

    def test_hide_unused_keeps_links_and_reveals_reused_entries(self):
        used = link_vendor_asset("apas/ALU_P6_2020", self.doc)
        unused = link_vendor_asset("apas/ALU_P6_2040", self.doc)
        body = self.body(used)
        volume = body.Shape.Volume
        hidden = hide_unused_assets(self.doc)
        self.assertEqual(hidden, [unused])
        self.assertTrue(used.ViewObject.ShowInTree)
        self.assertFalse(unused.ViewObject.ShowInTree)
        self.assertIsNotNone(self.doc.getObject(unused.Name))
        self.assertEqual(body.Tip.Profil, used)
        self.assertAlmostEqual(body.Shape.Volume, volume)
        self.assertEqual(link_vendor_asset(unused.AssetPath, self.doc), unused)
        self.assertTrue(unused.ViewObject.ShowInTree)
        hide_unused_assets(self.doc)
        body.Tip.Profil = unused  # Native property editor / script assignment.
        self.doc.recompute()
        self.assertTrue(unused.ViewObject.ShowInTree)
        self.assertTrue(unused.ReferenceListed)
        self.assertEqual(body.Tip.ErrorMsg, "")

    def test_explicit_hidden_import_and_app_link_usage(self):
        asset = link_vendor_asset("bosch/3842523135", self.doc, listed=False)
        self.assertFalse(asset.ViewObject.ShowInTree)
        self.assertTrue(asset.Shape.isValid())
        link = self.doc.addObject("App::Link", "NutInstance")
        link.setLink(asset)
        self.doc.recompute()
        self.assertTrue(asset.ViewObject.ShowInTree)
        self.assertNotIn(asset, hide_unused_assets(self.doc))

    def test_bad_id_wrong_kind_and_unavailable_do_not_create_assets(self):
        for path, kind in (("../../config.py", None), ("apas/unknown", None),
                           ("bosch/3842551596", "profil"), ("bosch/ALU_2020_N6", "profil"),
                           ("apas/ALU_P6_2080", "profil")):
            with self.subTest(path=path), self.assertRaises(ValueError):
                link_vendor_asset(path, self.doc, kind=kind)
            self.assertEqual(len(self.doc.Objects), 0)

    def test_import_and_hide_undo_redo(self):
        asset = link_vendor_asset("apas/ALU_P6_2020", self.doc)
        name = asset.Name
        self.doc.undo()
        self.assertEqual(len(self.doc.Objects), 0)
        self.doc.redo()
        self.doc.recompute()
        asset = self.doc.getObject(name)
        hide_unused_assets(self.doc)
        self.assertFalse(asset.ReferenceListed)
        self.doc.undo()
        self.doc.recompute()
        self.assertTrue(asset.ReferenceListed)
        self.assertTrue(asset.ViewObject.ShowInTree)

    def test_legacy_profil_is_adopted_without_changing_links(self):
        p = rectangle_profil(self.doc)
        p.AssetId = "apas_aluminum_profile/P6-2020"
        body = self.body(p)
        group = collect_vendor_references(self.doc)
        self.assertIn(p, group.Group)
        self.assertEqual(body.Tip.Profil, p)
        self.assertEqual(link_vendor_asset("apas/ALU_P6_2020", self.doc), p)

    def test_save_restore_reuses_embedded_reference(self):
        asset = link_vendor_asset("apas/ALU_P6_2020", self.doc)
        hidden = link_vendor_asset("apas/ALU_P6_2040", self.doc)
        body = self.body(asset)
        hide_unused_assets(self.doc)
        names = (asset.Name, hidden.Name, body.Name)
        path = Path(__file__).resolve().parents[1] / "freecad/framelab/dev/temp/framelab_vendor.FCStd"
        self.doc.saveAs(str(path))
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(str(path))
        self.doc.recompute()
        asset, hidden, body = [self.doc.getObject(name) for name in names]
        self.assertFalse(hidden.ViewObject.ShowInTree)
        self.assertEqual(body.Tip.Profil, asset)
        # Canonical IDs and embedded geometry survive without the vendor package.
        with patch("freecad.framelab.core.vendor._catalogue", ()):
            self.assertEqual(link_vendor_asset(asset.AssetPath, self.doc), asset)
        menu = QtWidgets.QMenu()
        reference_group(self.doc).ViewObject.Proxy.setupContextMenu(reference_group(self.doc).ViewObject, menu)
        self.assertIn("Hide all unused", [a.text() for a in menu.actions()])

    def test_init_switch_preview_cancel_and_accept(self):
        body = self.body()
        init, original = body.Tip, body.Tip.Profil
        init.AlignmentId = "bottom_left"
        self.doc.recompute()
        panel = EditPanel(init)
        Gui.Control.showDialog(panel)
        panel.profil_selector.path.setText("apas/ALU_P6_2020")
        self.assertTrue(panel.preview(), panel.message.text())
        first_name = init.Profil.Name
        self.assertEqual(init.Profil.AssetPath, "apas/ALU_P6_2020")
        self.assertEqual(init.AlignmentId, "center")
        panel.profil_selector.path.setText("apas/ALU_P6_2040")
        self.assertTrue(panel.preview(), panel.message.text())
        self.assertTrue(self.doc.getObject(first_name).ViewObject.ShowInTree)
        panel.reject()
        self.assertEqual(init.Profil, original)
        self.assertEqual(init.AlignmentId, "bottom_left")
        self.assertIsNone(self.doc.getObject(first_name))
        panel = EditPanel(init)
        Gui.Control.showDialog(panel)
        panel.profil_selector.path.setText("apas/P6_2020")
        self.assertTrue(panel.accept())
        self.assertEqual(init.Profil.AssetPath, "apas/ALU_P6_2020")
        self.doc.undo()
        self.doc.recompute()
        self.assertEqual(init.Profil, original)

    def test_init_existing_link_selection_and_wrong_kind(self):
        asset = link_vendor_asset("apas/ALU_P6_2020", self.doc)
        body = self.body()
        panel = EditPanel(body.Tip)
        Gui.Control.showDialog(panel)
        panel.profil_selector.path.setText("bosch/3842551596")
        self.assertFalse(panel.preview())
        self.assertFalse(any(getattr(o, "AssetKind", "") == "connector" for o in self.doc.Objects))
        panel.profil_selector.path.setText("VendorReference/" + asset.Name)
        self.assertTrue(panel.accept())
        self.assertEqual(body.Tip.Profil, asset)

    def test_create_panel_import_cancel_and_commit(self):
        line = self.doc.addObject("Part::Feature", "Line")
        line.Shape = Part.makeLine(App.Vector(), App.Vector(0, 0, 100))
        panel = CreateBodyPanel((line, [""]))
        Gui.Control.showDialog(panel)
        panel.profil.setCurrentIndex(len(panel.choices) - 1)
        panel.vendor_selector.path.setText("apas/ALU_P6_2020")
        imported = panel.vendor_selector.resolve()
        name = imported.Name
        panel.reject()
        self.assertIsNone(self.doc.getObject(name))
        panel = CreateBodyPanel((line, [""]))
        Gui.Control.showDialog(panel)
        panel.profil.setCurrentIndex(len(panel.choices) - 1)
        panel.vendor_selector.path.setText("apas/ALU_P6_2020")
        self.assertTrue(panel.accept())
        body = next(o for o in self.doc.Objects if getattr(o, "FrameLabBody", False))
        self.assertEqual(body.Tip.Profil.AssetPath, "apas/ALU_P6_2020")
        self.doc.undo()
        self.doc.recompute()
        self.assertEqual([o.Name for o in self.doc.Objects], [line.Name])

    def test_cancel_untouched_selector_closes_empty_transaction(self):
        body = self.body()
        panel = EditPanel(body.Tip)
        Gui.Control.showDialog(panel)
        panel.reject()
        self.assertIsNone(App.getActiveTransaction())
        panel = CreateBodyPanel(body.BasePath)
        Gui.Control.showDialog(panel)
        panel.reject()
        self.assertIsNone(App.getActiveTransaction())

    def test_large_catalogue_paging_search_and_category_without_geometry(self):
        source = resolve_asset("apas/ALU_P6_2020")
        records = [replace(source, path=f"apas/TEST_{i:05d}", label=f"Profile {i}",
                           aliases=(), category=("型材截面", f"Series {i % 8}")) for i in range(5000)]
        browser = AssetBrowser(records=records)
        try:
            self.assertEqual(browser.model.rowCount(), 100)
            self.assertEqual(len(self.doc.Objects), 0)
            browser.change_page(1)
            self.assertEqual(browser.model.records[0].path, "apas/TEST_00100")
            browser.search.setText("TEST_04999")
            browser.filter()
            self.assertEqual(browser.model.rowCount(), 1)
            browser.table.selectRow(0)
            browser.accept()
            self.assertEqual(browser.asset_path, "apas/TEST_04999")
            self.assertEqual(len(self.doc.Objects), 0)
            browser.search.clear()
            vendor_node = browser.categories.topLevelItem(0).child(0)
            browser.categories.setCurrentItem(vendor_node.child(0).child(0))
            browser.filter()
            self.assertEqual(len(browser.matches), 625)
        finally:
            browser.deleteLater()

    def test_preview_size_and_profile_only_filter(self):
        browser = AssetBrowser()
        try:
            index = next(i for i, a in enumerate(browser.model.records) if a.preview and a.available)
            browser.table.selectRow(index)
            pixmap = browser.thumbnail.pixmap()
            self.assertFalse(pixmap.isNull())
            self.assertLessEqual(pixmap.width(), 144)
            self.assertLessEqual(pixmap.height(), 112)
            self.assertEqual(len(self.doc.Objects), 0)
        finally:
            browser.deleteLater()
        profiles = AssetBrowser(kind="profil")
        try:
            self.assertTrue(all(a.kind == "profil" for a in profiles.records))
            index = next(i for i, a in enumerate(profiles.model.records) if not a.available)
            profiles.table.selectRow(index)
            self.assertIsNone(profiles.asset_path)
            self.assertFalse(profiles.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        finally:
            profiles.deleteLater()

    def test_general_browser_import_and_context_menu_hide(self):
        from freecad.framelab.gui.vendor_reference import browse_assets

        def select_connector():
            for widget in QtWidgets.QApplication.topLevelWidgets():
                if isinstance(widget, AssetBrowser) and widget.isVisible():
                    try:
                        widget.search.setText("bosch/3842551596")
                        widget.filter()
                        widget.table.selectRow(0)
                        widget.accept()
                    finally:
                        if widget.isVisible():
                            widget.reject()

        QtCore.QTimer.singleShot(0, select_connector)
        asset = browse_assets(self.doc)
        self.assertEqual(asset.AssetPath, "bosch/3842551596")
        self.assertTrue(asset.Shape.isValid())
        menu = QtWidgets.QMenu()
        group = reference_group(self.doc)
        group.ViewObject.Proxy.setupContextMenu(group.ViewObject, menu)
        next(a for a in menu.actions() if a.text() == "Hide all unused").trigger()
        self.assertFalse(asset.ReferenceListed)
        self.assertFalse(asset.ViewObject.ShowInTree)


def run_tests():
    return unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(VendorTests))


if __name__ == "__main__":
    run_tests()
