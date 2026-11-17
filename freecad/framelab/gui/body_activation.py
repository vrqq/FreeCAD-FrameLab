"""Handle FrameLab Body tree double-clicks before native PartDesign switches WB.

Native Body has no Python ViewProvider proxy. Intercept only its tree row;
explicit PostFeature rows keep their normal edit actions. Selection is already
updated by the preceding mouse press; the hidden internal-name column prevents
ambiguous matching when several objects share a Label.
"""

import FreeCADGui as Gui
from PySide import QtCore, QtGui as QtWidgets


def activate_body(body):
    doc = Gui.getDocument(body.Document.Name)
    view = doc.activeView()
    parent = body.getParentGeoFeatureGroup()
    view.setActiveObject('assembly', parent if parent and parent.isDerivedFrom('Assembly::AssemblyObject') else None)
    view.setActiveObject("part", parent)
    view.setActiveObject("pdbody", body)


class BodyActivationFilter(QtCore.QObject):
    def eventFilter(self, watched, event):
        if event.type() != QtCore.QEvent.MouseButtonDblClick or event.button() != QtCore.Qt.LeftButton:
            return False
        tree = watched.parent()
        if not isinstance(tree, QtWidgets.QTreeWidget) or tree.metaObject().className() != "Gui::TreeWidget":
            return False
        item = tree.itemAt(event.pos())
        if item is None:
            return False
        matches = [obj for obj in Gui.Selection.getSelection()
                   if getattr(obj, "FrameLabBody", False) and obj.Name == item.text(2)]
        if len(matches) != 1:
            return False
        activate_body(matches[0])
        event.accept()
        return True


_filter = None


def install():
    global _filter
    if _filter is None:
        app = QtWidgets.QApplication.instance()
        _filter = BodyActivationFilter(app)
        app.installEventFilter(_filter)
