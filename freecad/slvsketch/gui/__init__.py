"""SlvSketch interface components, loaded only in a FreeCAD GUI session."""

from functools import lru_cache
from pathlib import Path

# FreeCAD may request both icons before SketcherGui registers its resources.
ICON = str(Path(__file__).resolve().with_name("SlvSketch.svg"))


@lru_cache(maxsize=None)
def tool_icon(name):
    """Resolve built-in tool artwork even when SlvSketch is the startup workbench."""
    from PySide6.QtCore import QFile

    if name == "Std_TransformManip":
        # Core commands can resolve a theme icon without an icons: SVG file.
        import FreeCADGui as Gui
        return Gui.Command.get(name).getInfo()["pixmap"]
    path = f"icons:{name}.svg"
    if name.startswith("SlvSketch_") and not QFile.exists(path):
        # The task panel and scripts can request icons before workbench startup.
        import FreeCADGui as Gui
        Gui.addIconPath(str(Path(ICON).with_name("icons")))
    elif not QFile.exists(path) and name.startswith(("Sketcher_", "Constraint_")):
        # SketcherGui registers the Qt resources and the BitmapFactory search
        # paths. This does not activate its workbench or create a SketchObject.
        try:
            import SketcherGui  # noqa: F401
        except ImportError:
            return ICON
    return name if QFile.exists(path) else ICON
