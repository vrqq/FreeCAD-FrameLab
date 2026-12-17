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
    "Circle3": ("Circle through three points", "Create3PointCircle"),
    "Arc": ("Arc by center and ends", "CreateArc"),
    "Arc3": ("Arc through three points", "Create3PointArc"),
    "Cubic": ("Cubic Bézier", "CreateBSpline"),
}
SKETCH = ["SlvSketch_Create", "SlvSketch_Edit", "SlvSketch_Close",
          "SlvSketch_External", "SlvSketch_Project", "SlvSketch_Workplane", "SlvSketch_Align"]
_EDIT_TOOLS = [
    "SlvSketch_Intersection", "SlvSketch_Split", "SlvSketch_Transform",
    "SlvSketch_Construction", "SlvSketch_Delete",
]
CURVE_GROUPS = {"SlvSketch_Comp" + tool: ("SlvSketch_" + tool, "SlvSketch_" + tool + "3")
                for tool in ("Circle", "Arc")}
DRAW = ["SlvSketch_" + name for name in _TOOLS] + _EDIT_TOOLS
DRAW_TOOLBAR = ["SlvSketch_Point", "SlvSketch_Line", "SlvSketch_Polyline", "SlvSketch_Rectangle",
                *CURVE_GROUPS, "SlvSketch_Cubic", *_EDIT_TOOLS]


def _with_plane(icon, plane):
    from PySide6 import QtCore, QtGui
    result = QtGui.QIcon()
    for size in (16, 24, 32, 48, 64, 96, 128):
        pixmap = QtGui.QPixmap(size, size)
        pixmap.fill(QtCore.Qt.transparent)
        painter = QtGui.QPainter(pixmap)
        try:
            icon.paint(painter, 0, 0, size, size)
            width = round(size * .5)
            # Keep the transparent plane legible over a circle rim or dark theme.
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(QtGui.QColor(250, 250, 250, 225))
            painter.drawRoundedRect(QtCore.QRectF(size-width*.86, size-width, width*.78, width),
                                    width*.15, width*.15)
            plane.paint(painter, size-width, size-width, width, width)
        finally:
            painter.end()
        result.addPixmap(pixmap)
    return result


def workplane_icons(enabled):
    """Badge the drawing actions, including the dropdown's primary action."""
    from PySide6 import QtGui
    window = Gui.getMainWindow()
    plane = Gui.getIcon("Std_Plane") if enabled else None
    for name in [*("SlvSketch_" + tool for tool in _TOOLS), *CURVE_GROUPS]:
        command = Gui.Command.get(name)
        if not command:
            continue
        actions = list(command.getAction())
        if name in CURVE_GROUPS:
            actions.extend(window.findChildren(QtGui.QAction, name))
        for action in actions:
            base = action.property("SlvSketchBaseIcon")
            if enabled and base is None and not action.icon().isNull():
                action.setProperty("SlvSketchBaseIcon", action.icon())
                action.setIcon(_with_plane(action.icon(), plane))
            elif not enabled and base is not None:
                action.setIcon(base)
                action.setProperty("SlvSketchBaseIcon", None)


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
    container = (view.getActiveObject("pdbody") or view.getActiveObject("part")
                 or view.getActiveObject("assembly"))
    obj = create(doc, container=container)
    if not Gui.getDocument(doc.Name).setEdit(obj):
        raise RuntimeError("Unable to enter SlvSketch edit mode")


def _edit():
    obj = _selected()
    if obj is None:
        raise ValueError("Select a SlvSketch in the active document.")
    obj.ViewObject.Proxy.doubleClicked(obj.ViewObject)


class Command:
    def __init__(self, text, icon, action, *, editing=True, requires_selection=False,
                 shortcut="", tooltip=""):
        self.text = text
        self.icon = tool_icon(icon)
        self.action = action
        self.editing = editing
        self.requires_selection = requires_selection
        self.shortcut, self.tooltip = shortcut, tooltip or text

    def GetResources(self):
        return {"MenuText": self.text, "ToolTip": self.tooltip, "Pixmap": self.icon,
                "Accel": self.shortcut,
                "CmdType": "ForEdit NoTransaction" if self.editing else "NoTransaction"}

    def IsActive(self):
        edit = active()
        if self.editing:
            return edit is not None and edit.doc == App.ActiveDocument and not edit.transform
        return (edit is None and not Gui.Control.activeDialog()
                and (not self.requires_selection or _selected() is not None))

    def Activated(self):
        if not self.IsActive():
            return
        try:
            if self.editing:
                if not active().ensure_panel():
                    return
                active().clear_trial()
            self.action()
        except Exception as error:
            if active() is not None:
                active().report_error(error)
            App.Console.PrintError(f"SlvSketch: {tr(str(error))}\n")


class CurveGroup:
    def __init__(self, name):
        self.name = name

    def GetResources(self):
        title, icon = _TOOLS[self.name.removeprefix("SlvSketch_Comp")]
        return {"MenuText": title, "ToolTip": title, "Pixmap": tool_icon("Sketcher_" + icon),
                "CmdType": "ForEdit"}

    def GetCommands(self):
        return CURVE_GROUPS[self.name]

    def IsActive(self):
        return active() is not None and active().doc == App.ActiveDocument and not active().transform


class DimensionGroup:
    def GetResources(self):
        return {"MenuText": "Dimension", "ToolTip": "Dimension tools",
                "Pixmap": tool_icon("Constraint_Dimension"), "CmdType": "ForEdit"}

    def GetCommands(self):
        return constraints.DIMENSION_COMMANDS

    def IsActive(self):
        return active() is not None and active().doc == App.ActiveDocument and not active().transform


class HorizontalVerticalGroup:
    def GetResources(self):
        return {"MenuText": "Horizontal/Vertical Constraint",
                "ToolTip": "Constrains the selected elements either horizontally or vertically",
                "Pixmap": tool_icon("Constraint_HorVer"), "CmdType": "ForEdit"}

    def GetCommands(self):
        return constraints.HORVER_COMMANDS

    def IsActive(self):
        return active() is not None and active().doc == App.ActiveDocument and not active().transform


def configure_group(name):
    """Keep the automatic command as the primary action, as in Sketcher."""
    from PySide6 import QtGui
    actions = Gui.Command.get(name).getAction()
    if len(actions) < 2:
        return
    if name == "SlvSketch_CompDimensionTools":
        actions[1].setSeparator(True)
        # FreeCAD retains the first resource dictionary on live upgrades.
        for action, (suffix, (title, _, _)) in zip(actions[2:], constraints._DIMENSIONS.items()):
            action.setText(App.Qt.translate("SlvSketch_Constrain" + suffix, title))
    group = actions[0].actionGroup()
    if group.property("SlvSketchConfigured"):
        return

    def reset_default(_action):
        # PythonGroupCommand lacks GroupCommand::setRememberLast(false).
        group.parent().setProperty("defaultAction", 0)
        primary = Gui.getMainWindow().findChild(QtGui.QAction, name)
        if primary is not None:
            primary.setIcon(actions[0].icon())
            primary.setToolTip(actions[0].toolTip())

    group.triggered.connect(reset_default)
    group.setProperty("SlvSketchConfigured", True)


def register():
    def add(name, *args, **kwargs):
        Gui.addCommand("SlvSketch_" + name, Command(*args, **kwargs))

    add("Create", "Create SlvSketch", "SlvSketch_Create", _create, editing=False)
    add("Edit", "Edit SlvSketch", "Sketcher_EditSketch", _edit,
        editing=False, requires_selection=True)
    add("Close", "Close SlvSketch", "Sketcher_LeaveSketch", lambda: active().finish())
    add("External", "Reference external geometry", "Sketcher_Intersection",
        lambda: active().external(False))
    add("Project", "Project external geometry onto plane", "Sketcher_Projection",
        lambda: active().external(True))
    add("Align", "Align view to drawing plane", "Sketcher_ViewSketch",
        lambda: active().viewport.align_view())
    add("Workplane", "Workplane", "Sketcher_MapSketch", lambda: active().panel.new_plane())
    for tool, (name, icon) in _TOOLS.items():
        add(tool, name, "Sketcher_" + icon, lambda t=tool: active().start_tool(t))
    for name in CURVE_GROUPS:
        Gui.addCommand(name, CurveGroup(name))
    add("Intersection", "Intersection point of two lines", "SlvSketch_Intersection",
        lambda: active().intersection())
    add("Split", "Split a line at a selected point", "Sketcher_Split",
        lambda: active().split())
    add("Transform", "Transform", "Std_TransformManip", lambda: active().start_transform(), shortcut="G")
    add("Construction", "Toggle construction geometry", "Sketcher_ToggleConstruction",
        lambda: active().toggle_construction())
    add("Delete", "Delete selected geometry or constraints", "edit-delete",
        lambda: active().delete())
    add("Dimension", "Dimension", "Constraint_Dimension", lambda: active().start_dimension(),
        shortcut="D", tooltip="Constrains contextually based on the selection. The type can be changed with the M key.")
    names = constraints.register(active)
    Gui.addCommand("SlvSketch_CompDimensionTools", DimensionGroup())
    Gui.addCommand("SlvSketch_CompHorVer", HorizontalVerticalGroup())
    return ["SlvSketch_Dimension", *names]
