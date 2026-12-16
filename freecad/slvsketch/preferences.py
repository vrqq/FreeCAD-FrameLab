"""FreeCAD preferences and defaults shared by the GUI and headless library loader."""
import os
from pathlib import Path
import sys

GROUP = "User parameter:BaseApp/Preferences/Mod/SlvSketch"
DEFAULT_LIBRARY = Path("/Users/vrqq/trusted/solvespace/build/bin/libslvs.dylib")
AXIS_STYLES = ("Solid", "Dashed", "Dotted", "Dash-dot")
DEFAULT_POSITIVE_WIDTH = 2.5
DEFAULT_NEGATIVE_WIDTH = 1.5


def parameters():
    import FreeCAD as App
    return App.ParamGet(GROUP)


def leave_with_escape():
    return parameters().GetBool("LeaveSketchWithEscape", True)


def axis_settings():
    """Display settings in logical pixels, independent of the document's units."""
    group = parameters()
    style = group.GetString("AxisLineType", AXIS_STYLES[0])
    # Keep the previous common stroke as the negative half for existing profiles.
    old = group.GetFloat("AxisLineWidth", DEFAULT_NEGATIVE_WIDTH)
    positive = group.GetFloat("AxisPositiveWidth", old + DEFAULT_POSITIVE_WIDTH - DEFAULT_NEGATIVE_WIDTH)
    negative = group.GetFloat("AxisNegativeWidth", old)
    return (group.GetBool("ShowAxes", True),
            style if style in AXIS_STYLES else AXIS_STYLES[0],
            max(0.5, min(8., positive)), max(0.5, min(8., negative)))


def library_path(setting=None):
    """A saved user choice overrides the environment and the development path."""
    if setting is None and "FreeCAD" in sys.modules:
        setting = parameters().GetString("LibraryPath", "")
    return Path(setting or os.environ.get("SLVS_LIBRARY") or DEFAULT_LIBRARY).expanduser()
