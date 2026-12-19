"""FreeCAD entry point for the independent SlvSketch workbench."""

from pathlib import Path

import FreeCADGui as Gui

from .gui import ICON
from .gui.preferences import SlvSketchPreferences
from .i18n import tr


Gui.addLanguagePath(str(Path(__file__).resolve().with_name("translations")))
Gui.updateLocale()
if not getattr(Gui, "_slvsketch_preferences", False):
    Gui.addIcon("preferences-slvsketch", Path(ICON).read_bytes(), "SVG")
    Gui.addPreferencePage(SlvSketchPreferences, "SlvSketch")
    Gui._slvsketch_preferences = True


class SlvSketchWorkbench(Gui.Workbench):
    MenuText = "SlvSketch"
    Icon = ICON

    @property
    def ToolTip(self):
        return tr("Draw and constrain spatial sketches with SolveSpace")

    def Initialize(self):
        from .gui import commands, constraint_view

        constraint_commands = commands.register()
        constraint_view.register()
        self.appendToolbar("SlvSketch", commands.SKETCH)
        self.appendToolbar("SlvSketch drawing", commands.DRAW_TOOLBAR)
        self.appendToolbar("SlvSketch constraints", self.constraint_toolbar())
        self.appendMenu("SlvSketch", commands.SKETCH)
        self.appendMenu(["SlvSketch", "Draw"], commands.DRAW)
        self.appendMenu(["SlvSketch", "Constrain"], constraint_commands)
        self.appendMenu(["SlvSketch", "Constraint display"], list(constraint_view.COMMANDS))

    @staticmethod
    def constraint_toolbar():
        from .gui import constraints, constraint_view
        return ["SlvSketch_CompDimensionTools", "Separator", *constraints.TOOLBAR,
                "Separator", constraint_view.GROUP]

    def Activated(self):
        from .gui import constraint_view
        from .gui.commands import configure_group
        configure_group("SlvSketch_CompDimensionTools")
        configure_group("SlvSketch_CompHorVer")
        constraint_view.sync_actions()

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
