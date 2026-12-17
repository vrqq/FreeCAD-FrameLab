"""Sketcher-style center and three-rim picks in the active drawing frame."""

import math
import FreeCAD as App
import Part

from .. import slvs as s
from ..i18n import tr

TOOLS = ("Circle", "Arc", "Circle3", "Arc3")
RIM = ("Circle3", "Arc3")


def circle_field():
    group = App.ParamGet("User parameter:BaseApp/Preferences/Mod/Sketcher/dimensioning")
    if group.GetBool("DimensioningRadius", True) and not group.GetBool("DimensioningDiameter", True):
        return "Radius"
    return "Diameter"


def signed_sweep(center, start, end, frame, previous=0.):
    """Choose the branch nearest the previous cursor angle across the ±180° seam."""
    origin, a, b = map(App.Vector, (center, start, end))
    u, v = map(App.Vector, frame[1:])
    a, b = a-origin, b-origin
    if b.Length <= Part.Precision.confusion():
        return 0.
    angle = math.degrees(math.atan2(b.dot(v), b.dot(u)) - math.atan2(a.dot(v), a.dot(u)))
    return min((angle, angle + (360 if angle < 0 else -360)), key=lambda x: abs(x-previous))


def through_three(points):
    """Sketcher takes endpoints first, then a point on the desired side."""
    a, b, via = map(App.Vector, points)
    if (b-a).cross(via-a).Length <= Part.Precision.confusion() * (b-a).Length:
        raise ValueError(tr("Choose three distinct, non-collinear points."))
    return Part.Arc(a, via, b).toShape()


def add(editor, args, options):
    proxy = editor.obj.Proxy
    tool, points = editor.tool, editor.points
    hints = editor.viewport.hints
    frame = editor.viewport.drawing_frame
    u, v = map(App.Vector, frame[1:])
    if tool in RIM:
        curve = through_three(points).Curve
        center = tuple(curve.Location)
        reverse = curve.Axis.dot(u.cross(v)) < 0
        if tool == "Circle3":
            if not options["wrkpl"]:
                u = curve.XAxis
                v = curve.Axis.cross(u)
                if reverse:
                    v = -v
            result = proxy.add_circle(center, curve.Radius, u=tuple(u), v=tuple(v), **options)
            rim = editor._snaps
        else:
            first, second = (1, 0) if reverse else (0, 1)
            result = proxy.add_arc(center, args[first], args[second], **options)
            hints.apply_rim_positions(proxy, result, reverse)
            rim = editor._snaps[2:]
    elif tool == "Circle":
        result = proxy.add_circle(args[0], math.dist(*points), u=tuple(u), v=tuple(v), **options)
        # A curve hit sets the radius at the picked location. Only an actual
        # point can be the operand of the native point-on-circle relation.
        rim = [args[1]] if isinstance(args[1], int) else []
    else:
        sweep = signed_sweep(*points, frame, hints.sweep)
        if abs(sweep) < 1e-7 or abs(sweep) >= 360.-1e-7:
            raise ValueError(tr("Choose a different arc endpoint."))
        # libslvs arcs always run counterclockwise. Swap the actual snap
        # handles as well as the coordinates for clockwise picks.
        a, b = args[1:]
        result = proxy.add_arc(args[0], b if sweep < 0 else a, a if sweep < 0 else b, **options)
        rim = ()
    for point in rim:
        if point:
            proxy.add_constraint(s.SLVS_C_PT_ON_CIRCLE, ptA=point, entityA=result)
    return result
