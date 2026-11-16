"""Focused regression checks for bore alignment, native edits and compact UI."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

import FreeCAD as App
import FreeCADGui as Gui
import Part
from PySide import QtCore, QtGui as QtWidgets

import test_vendor_reference_freecad as helpers
from freecad.framelab.core import add_miter
from freecad.framelab.core.api import steps
from freecad.framelab.core.vendor import link_vendor_asset
from freecad.framelab.gui import commands
from freecad.framelab.gui.panels import EditPanel
from freecad.framelab.gui.vendor_browser import AssetBrowser, ProfilSelector


class VendorUpdateTests(unittest.TestCase):
    setUp = helpers.VendorTests.setUp
    tearDown = helpers.VendorTests.tearDown
    body = helpers.VendorTests.body

    def test_2060_cached_and_restored_metadata_upgrade_preserves_links(self):
        asset = link_vendor_asset("apas/ALU_P6_2060", self.doc)
        body = self.body(asset)
        original_shape = body.Shape.Volume
        asset.AlignmentPoints = json.dumps({"center": [0, 0, 0]})
        asset.AssetVersion = "2026-11-13"
        self.assertEqual(link_vendor_asset(asset.AssetPath, self.doc), asset)
        self.assertEqual(len(json.loads(asset.AlignmentPoints)), 3)
        self.assertEqual(body.Tip.Profil, asset)
        self.assertAlmostEqual(body.Shape.Volume, original_shape)
        # Persist an old embedded reference and exercise the restoration hook.
        asset.AlignmentPoints = json.dumps({"center": [0, 0, 0]})
        asset.AssetVersion = "2026-11-13"
        filename = Path(__file__).resolve().parents[1] / "freecad/framelab/dev/temp/framelab_2060_upgrade.FCStd"
        body_name, asset_name = body.Name, asset.Name
        self.doc.recompute()
        self.doc.saveAs(str(filename))
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(str(filename))
        self.doc.recompute()
        asset = self.doc.getObject(asset_name)
        self.assertEqual(len(json.loads(asset.AlignmentPoints)), 3)
        self.assertEqual(self.doc.getObject(body_name).Tip.Profil, asset)
        self.assertAlmostEqual(self.doc.getObject(body_name).Shape.Volume, original_shape)
        asset.AlignmentPoints = json.dumps({"custom": [1, 2, 0]})
        asset.AssetVersion = "2026-11-13"
        link_vendor_asset(asset.AssetPath, self.doc)
        self.assertEqual(json.loads(asset.AlignmentPoints), {"custom": [1, 2, 0]})

    def test_2060_three_bores_align_to_path(self):
        asset = link_vendor_asset("apas/ALU_P6_2060", self.doc)
        points = json.loads(asset.AlignmentPoints)
        self.assertEqual(len(points), 3)
        self.assertEqual(sorted(p[0] for p in points.values()), [-20, 0, 20])
        # These references must coincide with real circular holes, not slots.
        centres = [e.Curve.Center for e in asset.Shape.Edges
                   if isinstance(e.Curve, Part.Circle) and e.isClosed()]
        for key, point in points.items():
            self.assertTrue(any((centre - App.Vector(*point)).Length < 1e-6 for centre in centres))
            body = self.body(asset)
            body.Tip.AlignmentId = key
            self.doc.recompute()
            self.assertEqual(body.Tip.ErrorMsg, "")
            self.assertAlmostEqual(body.Shape.BoundBox.XMin, asset.Shape.BoundBox.XMin - point[0], places=5)

    def test_native_profil_edit_refreshes_two_miters_without_recompute(self):
        small = link_vendor_asset("apas/ALU_P6_2020", self.doc)
        large = link_vendor_asset("apas/ALU_P6_2060", self.doc)
        body = self.body(small)
        first = add_miter(body, plane_normal=App.Vector(1, 0, 1))
        last = add_miter(body, side="Start", plane_normal=App.Vector(-1, 0, 1))
        init = steps(body)[0]
        before = [o.Shape.Volume for o in (init, first, last)]
        init.Profil = large
        # Deliver the deferred property callback only; no doc.recompute here.
        QtWidgets.QApplication.processEvents()
        for obj, old in zip((init, first, last), before):
            self.assertEqual(obj.ErrorMsg, "")
            self.assertTrue(obj.Shape.isValid())
            self.assertGreater(obj.Shape.Volume, old * 2)
            self.assertEqual(json.loads(obj.ProcessData)["profil"], large.AssetId)
        self.assertAlmostEqual(body.Shape.Volume, last.Shape.Volume)

    def test_native_change_rollback_and_frozen_document(self):
        small = link_vendor_asset("apas/ALU_P6_2020", self.doc)
        large = link_vendor_asset("apas/ALU_P6_2060", self.doc)
        body = self.body(small)
        original = body.Shape.Volume
        self.doc.openTransaction("Change Profil")
        body.Tip.Profil = large
        self.doc.abortTransaction()
        QtWidgets.QApplication.processEvents()
        self.assertEqual(body.Tip.Profil, small)
        self.assertAlmostEqual(body.Shape.Volume, original)
        self.doc.RecomputesFrozen = True
        try:
            body.Tip.Profil = large
            QtWidgets.QApplication.processEvents()
            self.assertAlmostEqual(body.Shape.Volume, original)
        finally:
            self.doc.RecomputesFrozen = False
        self.doc.recompute()
        self.assertGreater(body.Shape.Volume, original * 2)

    def test_selector_input_reuses_local_and_vendor_objects(self):
        body = self.body()
        selector = ProfilSelector(self.doc, body.Tip.Profil)
        try:
            self.assertEqual(selector.resolve(), body.Tip.Profil)
            self.assertFalse(selector.findChildren(QtWidgets.QComboBox))
            self.assertEqual(len(selector.findChildren(QtWidgets.QPushButton)), 1)
            asset = link_vendor_asset("apas/ALU_P6_2060", self.doc)
            for value in (asset.Name, asset.AssetPath, "VendorReference/" + asset.Name,
                          "VendorReference/" + asset.AssetPath, "apas/P6_2060"):
                selector.path.setText(value)
                self.assertEqual(selector.resolve(), asset)
            selector.path.clear()
            with self.assertRaises(ValueError):
                selector.resolve()
        finally:
            selector.deleteLater()

    def test_qt_standard_buttons_and_compact_init_panel(self):
        body = self.body()
        panel = EditPanel(body.Tip)
        try:
            expected = QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
            self.assertEqual(panel.getStandardButtons(), getattr(expected, "value", expected))
            self.assertIsInstance(panel.getStandardButtons(), int)
            panel.form.layout().activate()
            self.assertLessEqual(panel.form.minimumSizeHint().width(), 360)
            self.assertLessEqual(panel.form.sizeHint().width(), 360)
        finally:
            panel.reject()
            panel.form.deleteLater()

    def test_toolbar_import_uses_shared_asset_browser(self):
        registered = {}
        with patch.object(Gui, "addCommand", side_effect=lambda key, cmd: registered.update({key: cmd})):
            commands.register()
        command = registered["FrameLab_ImportAsset"]
        self.assertIn("FrameLab_ImportAsset", commands.COMMANDS)
        self.assertEqual(command.GetResources()["MenuText"], "导入资产")
        selected = []

        def choose():
            for widget in QtWidgets.QApplication.topLevelWidgets():
                if isinstance(widget, AssetBrowser) and widget.isVisible():
                    selected.append(widget)
                    widget.search.setText("apas/ALU_P6_2060")
                    widget.filter()
                    widget.table.selectRow(0)
                    widget.accept()

        QtCore.QTimer.singleShot(0, choose)
        imported = command.action()
        self.assertEqual(len(selected), 1)
        self.assertEqual(imported.AssetPath, "apas/ALU_P6_2060")
        self.assertEqual(self.doc.VendorReference.Group, [imported])
