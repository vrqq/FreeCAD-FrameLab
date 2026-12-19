"""Session-only display modes for SlvSketch constraint annotations."""
import FreeCADGui as Gui
from PySide6 import QtCore, QtGui, QtWidgets

from .. import slvs as s
from . import tool_icon

GROUP = "SlvSketch_ConstraintView"
DYNAMIC = "AlwaysDynamic"
ALL = "AlwaysShowAll"
KINDS = {"Coincident": s.SLVS_C_POINTS_COINCIDENT,
         "Perpendicular": s.SLVS_C_PERPENDICULAR, "Parallel": s.SLVS_C_PARALLEL}
OPTIONS = {
    "Coincident": ("Coincident", "Constraint_Coincident", "Always show coincidences. Adapt other labels to the view."),
    "Perpendicular": ("Perpendicular", "Constraint_Perpendicular", "Always show perpendicular constraints. Adapt other labels to the view."),
    "Parallel": ("Parallel", "Constraint_Parallel", "Always show parallel constraints. Adapt other labels to the view."),
    ALL: ("Always Show All", "Std_ShowObjects", "Show every constraint label at every zoom level."),
    DYNAMIC: ("Always Dynamic", "SlvSketch_ConstraintDynamic", "Adapt constraint labels to zoom and available space."),
}
COMMANDS = tuple("SlvSketch_View" + key for key in OPTIONS)
mode = DYNAMIC


def _editor():
    from .editor import active
    return active()


def sync_actions():
    """Keep native group actions, standalone menu actions and the main icon in sync."""
    group = Gui.Command.get(GROUP)
    if not group:
        return
    actions = group.getAction()
    index = list(OPTIONS).index(mode)
    for i, name in enumerate(COMMANDS):
        for action in Gui.Command.get(name).getAction():
            with QtCore.QSignalBlocker(action):
                action.setChecked(i == index)
    if not actions:
        return
    # Gui.runCommand(group, index) changes the requested check with signals
    # blocked, so Qt's exclusive action group may still remember another item.
    if actions[index].actionGroup().checkedAction() != actions[index]:
        actions[index].setChecked(False)
    for i, action in enumerate(actions):
        action.setChecked(i == index)
    window = Gui.getMainWindow()
    primary = window.findChild(QtGui.QAction, GROUP)
    if primary:
        # Keep the primary checkable. FreeCAD switches its signal connections
        # in setupCheckable() if this changes during a dropdown activation.
        with QtCore.QSignalBlocker(primary):
            primary.setCheckable(True)
            primary.setChecked(True)
        primary.setIcon(actions[index].icon())
        primary.setToolTip(actions[index].toolTip())
        for widget in primary.associatedObjects():
            if isinstance(widget, QtWidgets.QToolButton):
                widget.setPopupMode(QtWidgets.QToolButton.InstantPopup)


def choose(key):
    global mode
    mode = DYNAMIC if key == mode and key in KINDS else key
    sync_actions()
    editor = _editor()
    if editor and editor.viewport.scene is not None:
        editor.viewport._label_layout()


class Option:
    def __init__(self, key):
        self.key = key

    def GetResources(self):
        name, icon, tip = OPTIONS[self.key]
        return dict(MenuText=name, ToolTip=tip, Pixmap=tool_icon(icon),
                    Checkable=self.key == mode, CmdType="ForEdit Alter3DView NoTransaction")

    def Activated(self, checked):
        choose(self.key)

    def IsActive(self):
        return _editor() is not None


class Group:
    def GetResources(self):
        return dict(MenuText="Constraint display", ToolTip="Choose which constraint labels stay visible",
                    Pixmap=tool_icon(OPTIONS[mode][1]), Exclusive=True, DropDownMenu=True,
                    CmdType="ForEdit Alter3DView")

    def GetCommands(self):
        return COMMANDS

    def GetDefaultCommand(self):
        return list(OPTIONS).index(mode)

    def Activated(self, index):
        choose(list(OPTIONS)[index])

    def IsActive(self):
        return _editor() is not None


def register():
    for name, key in zip(COMMANDS, OPTIONS):
        Gui.addCommand(name, Option(key))
    Gui.addCommand(GROUP, Group())
