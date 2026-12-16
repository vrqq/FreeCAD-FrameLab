"""Read-only information about an edit pick, in the sketch's local frame."""
import math

import FreeCAD as App
import FreeCADGui as Gui

from .. import slvs as s
from ..i18n import tr


def _length(value):
    return App.Units.Quantity(value, App.Units.Length).UserString


def _xyz(point):
    return "   ".join(f"{name} {_length(value)}" for name, value in zip("XYZ", point))


def describe(geo, handle):
    """Read solved values from the preview or committed geometry, never the mouse ray."""
    entity = geo.entities.get(handle)
    if not entity:
        return ()
    kind = entity["type"]
    if kind in (s.SLVS_E_POINT_IN_3D, s.SLVS_E_POINT_IN_2D):
        return (_xyz(geo.point(handle)),)
    if kind == s.SLVS_E_LINE_SEGMENT:
        a, b = map(geo.point, entity["point"][:2])
        return (tr("Length") + "  " + _length(math.dist(a, b)),)
    if kind not in (s.SLVS_E_CIRCLE, s.SLVS_E_ARC_OF_CIRCLE):
        return ()
    edge = geo.edge(handle)
    radius = edge.Curve.Radius
    center = tr("Center") + "  " + _xyz(geo.point(entity["point"][0]))
    size = tr("Radius") + "  " + _length(radius) + "   Ø " + _length(2*radius)
    if kind == s.SLVS_E_CIRCLE:
        return center, size, tr("Circumference") + "  " + _length(edge.Length)
    sweep = App.Units.Quantity(math.degrees(edge.Length/radius), App.Units.Angle)
    return center, size, tr("Arc length") + "  " + _length(edge.Length) + "   " + tr("Sweep") + "  " + sweep.UserString


def log_pick(editor, section, handle):
    """Echo a selection comment without feeding internal picks to FreeCAD selection."""
    obj = editor.obj
    args = [obj.Document.Name, obj.Name]
    if section == "E":
        # Only published geometry has native subnames. A center, construction
        # point or constraint retains its editor ID alongside the object pick.
        keys = {f"slvsP{handle}", f"slvsL{handle}"}
        for key, name in obj.Shape.ElementMap.items():
            if key.split(";", 1)[0] in keys:
                args.append(name)
                break
    call = ", ".join(map(repr, args))
    Gui.doCommandGui(f"# Gui.Selection.addSelection({call})  # {section}{handle!r}")
