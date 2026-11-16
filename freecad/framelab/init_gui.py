# SPDX-License-Identifier: CC0-1.0
# SPDX-FileNotice: Part of the FrameLab workbench.

"""Register the FrameLab workbench with FreeCAD's GUI."""

from pathlib import Path

import FreeCADGui


_ICON = Path(__file__).parent / "resources" / "icons" / "logo.svg"


class FrameLabWorkbench(FreeCADGui.Workbench):
    """Parametric profile Bodies and ordered machining features."""

    MenuText = "FrameLab"
    ToolTip = "Parametric profile-frame design workbench"
    Icon = str(_ICON)

    def Initialize(self):
        from .gui.commands import COMMANDS, VENDOR_COMMANDS, register
        register()
        self.appendToolbar("FrameLab", COMMANDS)
        self.appendMenu("FrameLab", COMMANDS)
        self.appendMenu(["FrameLab", "VendorReference"], VENDOR_COMMANDS)

    def ContextMenu(self, recipient):
        from .gui.commands import COMMANDS
        self.appendContextMenu("FrameLab", COMMANDS)

    def GetClassName(self):
        return "Gui::PythonWorkbench"


FreeCADGui.addWorkbench(FrameLabWorkbench())
