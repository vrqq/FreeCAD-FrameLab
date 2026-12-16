"""Translate display text without importing a GUI in the headless binding."""
import sys


def tr(source, *args):
    app = sys.modules.get("FreeCAD")
    if getattr(app, "GuiUp", False):
        source = app.Qt.translate("SlvSketch", source)
    return source.format(*args) if args else source
