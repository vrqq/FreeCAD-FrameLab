"""FreeCAD entry point for the independent SlvSketch workbench."""

from pathlib import Path

import FreeCADGui as Gui

from .gui import ICON
from .i18n import tr


Gui.addLanguagePath(str(Path(__file__).resolve().with_name("translations")))
Gui.updateLocale()


class SlvSketchWorkbench(Gui.Workbench):
    MenuText = "SlvSketch"
    Icon = ICON

    @property
    def ToolTip(self):
        return tr("Draw and constrain spatial sketches with SolveSpace")

    def Initialize(self):
        from .gui import commands, constraints

        constraint_commands = commands.register()
        self.appendToolbar("SlvSketch", commands.SKETCH)
        self.appendToolbar("SlvSketch drawing", commands.DRAW)
        self.appendToolbar("SlvSketch constraints", constraints.TOOLBAR)
        self.appendMenu("SlvSketch", commands.SKETCH)
        self.appendMenu(["SlvSketch", "Draw"], commands.DRAW)
        self.appendMenu(["SlvSketch", "Constrain"], constraint_commands)

    def ContextMenu(self, recipient):
        from .gui import commands

        self.appendContextMenu("SlvSketch", commands.SKETCH)

    def Deactivated(self):
        from .gui.editor import active
        edit = active()
        if edit is not None:
            edit.finish()

    def GetClassName(self):
        return "Gui::PythonWorkbench"


Gui.addWorkbench(SlvSketchWorkbench())
