"""Workbench actions. Each edit delegates its document changes to the proxy."""

import FreeCAD as App
import FreeCADGui as Gui

from . import constraints, tool_icon
from .editor import active
from .view_provider import ViewProvider
from ..i18n import tr

_TOOLS = {
    "Point": ("Point", "CreatePoint"),
    "Line": ("Line", "CreateLine"),
    "Polyline": ("Polyline", "CreatePolyline"),
    "Rectangle": ("Rectangle", "CreateRectangle"),
    "Circle": ("Circle", "CreateCircle"),
    "Arc": ("Arc by center and ends", "CreateArc"),
    "Cubic": ("Cubic Bézier", "CreateBSpline"),
}
SKETCH = ["SlvSketch_Create", "SlvSketch_Edit", "SlvSketch_Close",
          "SlvSketch_External", "SlvSketch_Project", "SlvSketch_Align"]
DRAW = ["SlvSketch_" + name for name in _TOOLS] + [
    "SlvSketch_Intersection", "SlvSketch_Split", "SlvSketch_Construction", "SlvSketch_Delete",
]


def _selected():
    selection = Gui.Selection.getSelection()
    if len(selection) == 1 and selection[0].Document == App.ActiveDocument:
        if isinstance(getattr(selection[0].ViewObject, "Proxy", None), ViewProvider):
            return selection[0]
    return None


def _create():
    from .. import create

    doc = App.ActiveDocument or App.newDocument()
    view = Gui.getDocument(doc.Name).activeView()
    container = view.getActiveObject("part") or view.getActiveObject("assembly")
    obj = create(doc, container=container)
    if not Gui.getDocument(doc.Name).setEdit(obj):
        raise RuntimeError("Unable to enter SlvSketch edit mode")


def _edit():
    obj = _selected()
    if obj is None:
        raise ValueError("Select a SlvSketch in the active document.")
    obj.ViewObject.Proxy.doubleClicked(obj.ViewObject)


class Command:
    def __init__(self, text, icon, action, *, editing=True, requires_selection=False):
        self.text = text
        self.icon = tool_icon(icon)
        self.action = action
        self.editing = editing
        self.requires_selection = requires_selection

    def GetResources(self):
        return {"MenuText": self.text, "ToolTip": self.text, "Pixmap": self.icon,
                "CmdType": "ForEdit NoTransaction" if self.editing else "NoTransaction"}

    def IsActive(self):
        edit = active()
        if self.editing:
            return edit is not None and edit.doc == App.ActiveDocument
        return (edit is None and not Gui.Control.activeDialog()
                and (not self.requires_selection or _selected() is not None))

    def Activated(self):
        if not self.IsActive():
            return
        try:
            if self.editing:
                active().clear_trial()
            self.action()
        except Exception as error:
            if active() is not None:
                active().report_error(error)
            App.Console.PrintError(f"SlvSketch: {tr(str(error))}\n")


def register():
    def add(name, *args, **kwargs):
        Gui.addCommand("SlvSketch_" + name, Command(*args, **kwargs))

    add("Create", "Create SlvSketch", "Sketcher_NewSketch", _create, editing=False)
    add("Edit", "Edit SlvSketch", "Sketcher_EditSketch", _edit,
        editing=False, requires_selection=True)
    add("Close", "Close SlvSketch", "Sketcher_LeaveSketch", lambda: active().finish())
    add("External", "Reference external geometry", "Sketcher_Intersection",
        lambda: active().external(False))
    add("Project", "Project external geometry onto plane", "Sketcher_Projection",
        lambda: active().external(True))
    add("Align", "Align view to drawing plane", "Sketcher_ViewSketch",
        lambda: active().viewport.align_view())
    for tool, (name, icon) in _TOOLS.items():
        add(tool, name, "Sketcher_" + icon, lambda t=tool: active().start_tool(t))
    add("Intersection", "Intersection point of two lines", "Sketcher_Intersection",
        lambda: active().intersection())
    add("Split", "Split a line at a selected point", "Sketcher_Split",
        lambda: active().split())
    add("Construction", "Toggle construction geometry", "Sketcher_ToggleConstruction",
        lambda: active().toggle_construction())
    add("Delete", "Delete selected geometry or constraints", "edit-delete",
        lambda: active().delete())
    return constraints.register(active)
