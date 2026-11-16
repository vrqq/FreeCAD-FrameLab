"""VendorReference context menu and generic catalogue import command."""

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtGui as QtWidgets

from ..core.vendor import hide_unused_assets, link_vendor_asset


def browse_assets(doc=None):
    from .vendor_browser import AssetBrowser
    doc = doc or App.ActiveDocument
    dialog = AssetBrowser()
    try:
        if dialog.exec_() == QtWidgets.QDialog.Accepted:
            obj = link_vendor_asset(dialog.asset_path, doc)
            Gui.Selection.clearSelection()
            Gui.Selection.addSelection(obj)
            return obj
    finally:
        dialog.deleteLater()


class ReferenceViewProvider:
    def __init__(self, view):
        view.Proxy = self

    def setupContextMenu(self, view, menu):
        browse = menu.addAction("Browse assets…")
        browse.triggered.connect(lambda: self._run(lambda: browse_assets(view.Object.Document)))
        hide = menu.addAction("Hide all unused")
        hide.triggered.connect(lambda: self._run(lambda: hide_unused_assets(view.Object.Document)))

    @staticmethod
    def _run(action):
        try:
            action()
        except Exception as error:
            App.Console.PrintWarning("FrameLab: " + str(error) + "\n")

    def dumps(self):
        return None

    def loads(self, state):
        pass
