"""Keep native Part display and use FreeCAD's edit lifecycle."""

import FreeCADGui as Gui

from . import ICON


class ViewProvider:
    def getIcon(self):
        return ICON

    def doubleClicked(self, view):
        if Gui.Control.activeDialog():
            return False
        if Gui.activeWorkbench().name() != "SlvSketchWorkbench":
            Gui.activateWorkbench("SlvSketchWorkbench")
        return Gui.getDocument(view.Object.Document.Name).setEdit(view.Object)

    def setEdit(self, view, mode):
        if mode != 0:
            return None
        from .editor import begin
        return begin(view.Object) is not None

    def unsetEdit(self, view, mode):
        if mode != 0:
            return None
        from .editor import active
        edit = active()
        if edit is not None and edit.obj == view.Object:
            edit.close()
        return True

    def dumps(self):
        return None

    def loads(self, state):
        pass


def attach(obj):
    obj.ViewObject.Proxy = ViewProvider()
