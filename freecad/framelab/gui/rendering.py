"""Fast defaults for FrameLab geometry; exact BReps remain unchanged."""

import FreeCAD as App


def enabled():
    return App.ParamGet("User parameter:BaseApp/Preferences/Mod/FrameLab").GetBool("FastRendering", True)


def enable_acceleration():
    if enabled():
        # Native FreeCAD setting: use GPU vertex buffers for BRep display.
        App.ParamGet("User parameter:BaseApp/Preferences/View").SetBool("UseVBO", True)


def configure(view):
    """Apply once on creation, leaving later user display edits alone."""
    if enabled():
        view.DisplayMode = "Shaded"
        view.Deviation = 1.0
        view.AngularDeflection = 28.5
