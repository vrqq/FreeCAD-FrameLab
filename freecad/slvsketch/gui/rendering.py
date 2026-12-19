"""Coin edit geometry and constraint tags, screen layout and Qt previews."""

from collections import defaultdict
from math import atan2, ceil, cos, hypot, inf, isfinite, sin, tau

import FreeCAD as App
import FreeCADGui as Gui
import Part
from PySide6 import QtCore, QtGui, QtWidgets
from pivy import coin

from .. import constraints, preferences, shape, slvs as s
from ..i18n import tr
from . import constraint_view, curves, label_layout, tool_icon
from .constraints import commands
from .workplane import plane_names

_POINT = (s.SLVS_E_POINT_IN_3D, s.SLVS_E_POINT_IN_2D)
_ICONS = {kind: icon for kind, _, _, icon in commands()}
_INCIDENCE = {s.SLVS_C_POINTS_COINCIDENT, s.SLVS_C_PT_ON_LINE, s.SLVS_C_PT_ON_CIRCLE,
              s.SLVS_C_PT_IN_PLANE, s.SLVS_C_AT_MIDPOINT}
_COLORS = {
    "reference": (0.23, .62, 1.), "normal": (1., 1., 1.), "construction": (.23, .66, 1.), "external": (.94, .32, .85),
    "vertex": (1., .27, .27), "selected": (.2, .95, .56), "preview": (1., .84, .14),
    "origin": (.94, .83, .36), "failed": (1., .36, .08), "handle": (.65, .73, .83),
}
_SYMBOLS = {
    s.SLVS_C_POINTS_COINCIDENT: "⦿", s.SLVS_C_HORIZONTAL: "━", s.SLVS_C_VERTICAL: "┃",
    s.SLVS_C_PARALLEL: "∥", s.SLVS_C_PERPENDICULAR: "⊥", s.SLVS_C_AT_MIDPOINT: "M",
    s.SLVS_C_WHERE_DRAGGED: "Fix", s.SLVS_C_PT_ON_CIRCLE: "⊙", s.SLVS_C_PT_ON_LINE: "∈",
    s.SLVS_C_EQUAL_LENGTH_LINES: "=", s.SLVS_C_EQUAL_RADIUS: "= R", s.SLVS_C_EQUAL_ANGLE: "= ∠",
    s.SLVS_C_ARC_LINE_TANGENT: "T", s.SLVS_C_CIRCLE_LINE_TANGENT: "T",
    s.SLVS_C_CUBIC_LINE_TANGENT: "T", s.SLVS_C_CURVE_CURVE_TANGENT: "T",
}
_PREFERENCES = {
    "normal": "EditedEdgeColor", "construction": "ConstructionColor", "external": "ExternalColor",
    "selected": "SelectionColor", "preview": "HighlightColor", "failed": "InvalidSketchColor",
    "dimension": "ConstrainedDimColor", "symbol": "ConstrainedIcoColor",
    "reference": "NonDrivingConstrDimColor",
}


def _color(name):
    """Read packed RGBA exactly as Sketcher's EditModeCoinManager does."""
    default = _COLORS.get(name, (.94, .23, .20))
    if name not in _PREFERENCES:
        return default
    packed = App.ParamGet("User parameter:BaseApp/Preferences/View").GetUnsigned(_PREFERENCES[name], 0)
    if not packed:
        return default
    return tuple(((packed >> shift) & 255) / 255. for shift in (24, 16, 8))


def label_text(c, planes, mode=None):
    kind = c["type"]
    value = c.get("valA", 0.)
    quantity = constraints.dimension_type(kind)
    if mode == "arc_length" or quantity in ("App::PropertyLength", "App::PropertyDistance"):
        prefix = "Ø " if kind == s.SLVS_C_DIAMETER else ""
        if mode == "radius":
            prefix, value = "R ", value / 2
        elif mode in ("x", "y"):
            prefix = mode.upper() + " "
        text = prefix + App.Units.Quantity(value, App.Units.Length).UserString
    elif quantity == "App::PropertyAngle":
        text = App.Units.Quantity(value, App.Units.Angle).UserString
    elif quantity == "App::PropertyFloat":
        text = f"×{value:.6g}"
    else:
        text = tr(_SYMBOLS[kind]) if kind in _SYMBOLS else constraints.label(kind)
    plane = c.get("wrkpl", 0)
    if kind == s.SLVS_C_PT_ON_LINE:
        text += " [3D]" if not plane else f" [{planes.get(plane, 'P' + str(plane))}]"
    elif plane and quantity:
        text += f" [{planes.get(plane, 'P' + str(plane))}]"
    return text


def preview_path(tool, points, xyz, frame, sweep_hint=0.):
    """Construct a temporary drawing guide without changing the feature."""
    pts = [App.Vector(p) for p in (*points, xyz)]
    _, u, v = map(App.Vector, frame)
    if len(pts) == 2 and tool == "Rectangle":
        a, b = pts
        side = u * (b - a).dot(u)
        pts = [a, a + side, b, b - side, a]
    elif len(pts) >= 2 and tool in curves.TOOLS:
        if tool in curves.RIM:
            if len(pts) == 3:
                try:
                    edge = curves.through_three(pts)
                except ValueError:
                    return [tuple(pt) for pt in pts]
                if tool == "Circle3":
                    edge = edge.Curve.toShape()
                return [tuple(pt) for pt in edge.discretize(Number=97)]
            pts = [(pts[0]+pts[1])*.5, pts[1]]
        center, start = pts[:2]
        offset = start - center
        radius = offset.Length
        sweep, angle = tau, 0.
        if tool == "Arc" and len(pts) == 3:
            angle = atan2(offset.dot(v), offset.dot(u))
            sweep = curves.signed_sweep(*pts, frame, sweep_hint) * tau / 360.
            if abs(sweep) < 1e-8:
                return [tuple(center), tuple(start)]
        angles = (angle + sweep * i / 80 for i in range(81))
        pts = [center + u * (radius * cos(t)) + v * (radius * sin(t)) for t in angles]
    elif len(pts) == 4 and tool == "Cubic":
        curve = Part.BezierCurve()
        curve.setPoles(pts)
        pts = curve.toShape().discretize(Number=65)
    return [tuple(p) for p in pts]


def _batch(parent, paths, color, vertices=False):
    """One draw node per style, even for a long polyline or many markers."""
    if not paths:
        return
    group = coin.SoSeparator()
    light = coin.SoBaseColor()
    light.rgb.setValue(*_color(color))
    group.addChild(light)
    style = coin.SoDrawStyle()
    style.lineWidth = 3 if color in ("selected", "failed") else 2
    style.pointSize = 9 if color in ("selected", "preview") else 6
    if color in ("handle", "construction"):
        style.linePattern = 0xcccc
    group.addChild(style)
    coords = coin.SoCoordinate3()
    xyzs = [p for path in paths for p in path]
    coords.point.setValues(0, len(xyzs), xyzs)
    group.addChild(coords)
    if vertices:
        node = coin.SoPointSet()
        node.numPoints = len(xyzs)
    else:
        node = coin.SoLineSet()
        node.numVertices.setValues(0, len(paths), [len(path) for path in paths])
    group.addChild(node)
    parent.addChild(group)


class Scene:
    """Generate the same local paths for rendering and viewport picking."""

    def __init__(self, view):
        self.graph = view.getSceneGraph()
        self.root = coin.SoSeparator()
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        light = coin.SoLightModel()
        light.model = coin.SoLightModel.BASE_COLOR
        depth = coin.SoDepthBuffer()
        depth.function = coin.SoDepthBuffer.ALWAYS
        depth.write = False
        self.geometry, self.guide, self.marker = (coin.SoSeparator() for _ in range(3))
        for node in (pick, light, depth, self.geometry, self.guide, self.marker):
            self.root.addChild(node)
        self.tags = CoinLabels(self.root)
        self.graph.addChild(self.root)

    def close(self):
        if self.graph.findChild(self.root) >= 0:
            self.graph.removeChild(self.root)

    def rebuild(self, data, placement, selection, constraints, failed):
        self.geometry.removeAllChildren()
        self.placement = placement
        geo = self.geo = shape.index(data)
        points, paths = self.points, self.paths = {}, {}
        origin = data["origin"]
        points[origin] = geo.point(origin)
        # Place orientation-only labels at the owning plane or curve center.
        self.anchors = {}
        for e in data["entities"]:
            if e.get("normal") and e.get("point"):
                self.anchors[e["normal"]] = geo.point(e["point"][0])
            if e["type"] == s.SLVS_E_WORKPLANE or e["h"] in data["axes"].values():
                self.anchors[e["h"]] = geo.point(e["point"][0])
        lines, vertices = defaultdict(list), defaultdict(list)
        selected, bad = set(selection), set()
        for c in data["constraints"]:
            for key in ("ptA", "ptB", "entityA", "entityB", "entityC", "entityD"):
                if c["h"] in constraints:
                    selected.add(c.get(key))
                if c["h"] in failed:
                    bad.add(c.get(key))

        def style(h, default):
            return "failed" if h in bad else "selected" if h in selected else default

        vertices[style(origin, "origin")].append([self.world(points[origin])])
        for item in data["items"]:
            h = item["h"]
            e = geo.entities[h]
            if e["type"] == s.SLVS_E_WORKPLANE:
                continue
            color = "external" if item["external"] else "construction" if item["construction"] else "normal"
            pts = [h] if e["type"] in _POINT else [p for p in e.get("point", ()) if p]
            for p in pts:
                points[p] = geo.point(p)
                key = style(p, "external" if item["external"] else "vertex")
                vertices[key].append([self.world(points[p])])
            if e["type"] in _POINT:
                continue
            if e["type"] == s.SLVS_E_LINE_SEGMENT:
                path = [points[p] for p in pts]
            else:
                path = [tuple(p) for p in geo.edge(h).discretize(Number=97)]
            if e["type"] == s.SLVS_E_CUBIC:
                lines["handle"].append([self.world(points[p]) for p in pts])
            paths[h] = path
            lines[style(h, color)].append([self.world(p) for p in path])
        for key, batch in lines.items():
            _batch(self.geometry, batch, key)
        for key, batch in vertices.items():
            _batch(self.geometry, batch, key, vertices=True)

    def world(self, p):
        return tuple(self.placement.multVec(App.Vector(p)))

    def preview(self, points, guides=()):
        self.guide.removeAllChildren()
        if points:
            _batch(self.guide, [[self.world(p) for p in points]], "preview", len(points) == 1)
        if guides:
            _batch(self.guide, [[self.world(p) for p in path] for path in guides], "handle")

    def highlight(self, handle):
        self.marker.removeAllChildren()
        if handle in self.points:
            _batch(self.marker, [[self.world(self.points[handle])]], "preview", vertices=True)
        elif handle in self.paths:
            _batch(self.marker, [[self.world(p) for p in self.paths[handle]]], "preview")


def _unit(vector):
    length = hypot(vector.x(), vector.y())
    return vector / length if length > 1e-6 else QtCore.QPointF()


def _arrow(painter, tip, direction):
    unit = _unit(direction)
    normal = QtCore.QPointF(-unit.y(), unit.x())
    for side in (-1, 1):
        painter.drawLine(tip, tip + unit * 7 + normal * (3 * side))


def _clip_interval(bounds, lo=-inf, hi=inf):
    """Find the parameter range satisfying each value + t*slope >= 0."""
    for value, slope in bounds:
        if slope > 1e-12:
            lo = max(lo, -value/slope)
        elif slope < -1e-12:
            hi = min(hi, -value/slope)
        elif value < 0:
            return None
    return (lo, hi) if lo <= hi else None


def project_axes(volume, placement, w, h, scale):
    """Clip the three infinite sketch axes to the view, including perspective."""
    span = min(w, h)
    if span <= 0:
        return {}
    matrix = volume.getMatrix().getValue()

    def clip_coords(vector, weight):
        # Coin uses row vectors. Axis directions have no translation.
        return tuple(sum(x * row[j] for x, row in zip((*vector, weight), matrix))
                     for j in (0, 1, 3))

    x, y, cw = clip_coords(placement.Base, 1.)
    result = {}
    for name, unit in zip("XYZ", ((1, 0, 0), (0, 1, 0), (0, 0, 1))):
        dx, dy, dw = clip_coords(placement.Rotation.multVec(App.Vector(unit)), 0.)
        # Intersect x,y bounds and the eye half-space before dividing by W.
        interval = _clip_interval(((cw - 1e-7, dw),
                                   (w*cw/span + x, w*dw/span + dx), (w*cw/span - x, w*dw/span - dx),
                                   (h*cw/span + y, h*dw/span + dy), (h*cw/span - y, h*dw/span - dy)))
        if interval is None:
            continue
        ends = []
        for t in interval:
            if isfinite(t):
                u, v = (x+t*dx)/(cw+t*dw), (y+t*dy)/(cw+t*dw)
            elif abs(dw) > 1e-12:
                u, v = dx/dw, dy/dw
            else:  # Orthographic view looking directly down an axis.
                u, v = x/cw, y/cw
            ends.append(QtCore.QPointF((w + span*u)/(2*scale), (h - 2 - span*v)/(2*scale)))
        # Clip the origin in model space too. A panned or perspective view
        # can contain only one half of the axis, even with the origin behind us.
        if interval[0] >= 0:
            split = ends[0]
        elif interval[1] <= 0:
            split = ends[1]
        else:
            split = QtCore.QPointF((w + span*x/cw)/(2*scale), (h - 2 - span*y/cw)/(2*scale))
        result[name] = ends[0], split, ends[1]
    return result


def paint_tip_frame(painter, rect, border):
    """Use the same one-device-pixel outline in Coin bitmaps and Qt overlays."""
    pen = QtGui.QPen(border)
    pen.setCosmetic(True)
    painter.setPen(pen)
    painter.setBrush(QtGui.QColor(255, 255, 255, 215))
    painter.drawRoundedRect(rect, 3., 3.)
    painter.setPen(QtGui.QColor("#152238"))


def _paint_axes(painter, axes, occupied=()):
    visible, style, positive, negative = preferences.axis_settings()
    if not visible:
        return
    qt = QtCore.Qt
    pattern = dict(zip(preferences.AXIS_STYLES, (qt.SolidLine, qt.DashLine, qt.DotLine, qt.DashDotLine)))
    view = App.ParamGet("User parameter:BaseApp/Preferences/View")
    defaults = {"X": 0xcc3333ff, "Y": 0x33cc33ff, "Z": 0x3333ccff}
    taken = list(occupied)
    bounds = QtCore.QRectF(painter.viewport())
    painter.save()
    for name, (a, origin, b) in axes.items():
        packed = view.GetUnsigned(f"Axis{name}Color", defaults[name])
        color = QtGui.QColor.fromRgb(packed >> 8)
        color.setAlpha(128)
        if QtCore.QLineF(a, b).length() < 2:
            painter.setPen(QtGui.QPen(color, positive, pattern[style], qt.FlatCap))
            painter.drawEllipse(a, 5., 5.)
            candidates = [a + QtCore.QPointF(x, y) for x in (14, -14) for y in (-14, 14)]
        else:
            direction = _unit(b-a)
            for end, width in ((a, negative), (b, positive)):
                if origin != end:
                    painter.setPen(QtGui.QPen(color, width, pattern[style], qt.FlatCap))
                    painter.drawLine(origin, end)
            painter.setPen(QtGui.QPen(color, 1.5))
            _arrow(painter, b - direction * 5, -direction)
            candidates = [b - direction * offset for offset in (23, 45, 67, 89)]
        rect = QtCore.QRectF(0, 0, 17, 17)
        for pos in candidates:
            rect.moveCenter(pos)
            if bounds.contains(rect) and not any(rect.intersects(old) for old in taken):
                break
        else:
            rect.moveCenter(candidates[0])
        taken.append(rect)
        color.setAlpha(235)
        paint_tip_frame(painter, rect, color)
        painter.drawText(rect, qt.AlignCenter, name)
        painter.setBrush(qt.NoBrush)
    painter.restore()


def _paint_leader(painter, target, center, guide):
    """Draw extension lines using the projected direction, including rotated planes."""
    style, *points = guide
    if style == "linear":
        a, b, direction = points
        unit = _unit(direction)
        if not unit.isNull():
            ta, tb = (target + unit * QtCore.QPointF.dotProduct(pt - target, unit) for pt in (a, b))
            painter.drawLine(a, ta)
            painter.drawLine(b, tb)
            painter.drawLine(ta, tb)
            painter.drawLine(ta, target)
            _arrow(painter, ta, tb - ta)
            _arrow(painter, tb, ta - tb)
            return
    elif style in ("radius", "diameter"):
        path = points[0]
        direction = _unit(target - center)
        dot = QtCore.QPointF.dotProduct
        edge = max(path, key=lambda pt: dot(direction, _unit(pt - center)))
        if style == "diameter":
            other = min(path, key=lambda pt: dot(direction, _unit(pt - center)))
            painter.drawLine(other, edge)
            _arrow(painter, other, center - other)
        else:
            painter.drawLine(center, edge)
        _arrow(painter, edge, center - edge)
        painter.drawLine(edge, target)
        return
    elif style == "angle":
        a, b = points
        radius = max(15., hypot((target-center).x(), (target-center).y()))
        start = atan2(a.y(), a.x())
        sweep = (atan2(b.y(), b.x()) - start + tau/2) % tau - tau/2
        arc = [center + QtCore.QPointF(cos(t), sin(t)) * radius
               for t in (start + sweep * i/40 for i in range(41))]
        painter.drawPolyline(QtGui.QPolygonF(arc))
        for idx, neighbor in ((0, 1), (-1, -2)):
            painter.drawLine(center, arc[idx])
            _arrow(painter, arc[idx], arc[neighbor] - arc[idx])
        painter.drawLine(arc[20], target)
        return
    painter.drawLine(center, target)


def _paint_tag(painter, rect, text, color, guide):
    paint_tip_frame(painter, rect, color)
    if guide[0] == "badge":
        painter.drawText(rect.adjusted(4, 0, -22, 0), QtCore.Qt.AlignCenter, text)
        icon = QtCore.QRectF(rect.right()-21, rect.center().y()-9, 18, 18)
        guide[1].paint(painter, icon.toRect())
    elif guide[0] == "coincident":
        # Draw ⦿ independently of the platform's mathematical font coverage.
        painter.setPen(QtGui.QPen(color, 1.8))
        painter.setBrush(QtCore.Qt.NoBrush)
        painter.drawEllipse(rect.center(), 7., 7.)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(rect.center(), 3.5, 3.5)
    else:
        painter.drawText(rect, QtCore.Qt.AlignCenter, text)


class _Leader:
    """Collect the same screen-space strokes used by the dimension preview."""
    def __init__(self):
        self.paths = []

    def drawLine(self, a, b):
        self.paths.append((a, b))

    def drawPolyline(self, points):
        self.paths.append(points)


class _CoinTag:
    def __init__(self):
        self.root = coin.SoSeparator()
        self.color = coin.SoBaseColor()
        self.coords = coin.SoCoordinate3()
        self.lines = coin.SoLineSet()
        self.position = coin.SoTranslation()
        self.icon = coin.SoImage()
        self.icon.horAlignment = coin.SoImage.CENTER
        self.icon.vertAlignment = coin.SoImage.HALF
        for node in (self.color, self.coords, self.lines, self.position, self.icon):
            self.root.addChild(node)
        self.signature = None

    def update(self, label, world, scale, font):
        rect, text, color, center, guide = label
        anchor = rect.center()
        self.position.translation.setValue(*world(anchor))
        leader = _Leader()
        _paint_leader(leader, anchor, center, guide)
        points = [world(p) for path in leader.paths for p in path]
        self.coords.point.setValues(0, len(points), points)
        self.lines.numVertices.setValues(0, len(leader.paths), list(map(len, leader.paths)))
        self.lines.numVertices.setNum(len(leader.paths))

        # Camera motion changes only the position and strokes. Retain the same
        # SoImage and pixel buffer until its text, icon, color or scale changes.
        artwork = guide[1].cacheKey() if guide[0] == "badge" else None
        signature = guide[0], text, color.rgba(), artwork, scale, font.key(), rect.size()
        if signature == self.signature:
            return
        self.color.rgb.setValue(color.redF(), color.greenF(), color.blueF())
        width, height = ceil((rect.width()+4)*scale), ceil((rect.height()+4)*scale)
        bitmap = QtGui.QImage(width, height, QtGui.QImage.Format_RGBA8888)
        bitmap.setDevicePixelRatio(scale)
        bitmap.fill(QtCore.Qt.transparent)
        painter = QtGui.QPainter(bitmap)
        try:
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.setFont(font)
            local = QtCore.QRectF(rect)
            local.moveCenter(QtCore.QPointF(width/(2*scale), height/(2*scale)))
            _paint_tag(painter, local, text, color, guide)
        finally:
            painter.end()
        # FreeCAD BitmapFactory::convert uses bottom-up, straight RGBA8888.
        bitmap = bitmap.flipped(QtCore.Qt.Vertical)
        self.icon.image.setValue(coin.SbVec2s(width, height), 4, bytes(bitmap.constBits()))
        self.signature = signature


class CoinLabels:
    """Screen-sized Sketcher-style icons rendered in the edit scene."""
    def __init__(self, parent):
        self.root = coin.SoType.fromName("SoSkipBoundingGroup").createInstance()
        self.root.getField("mode").setValue(1)  # EXCLUDE_BBOX, even during Fit All
        parent.addChild(self.root)
        self.nodes = {}

    def sync(self, labels, volume, w, h, scale, font):
        span = min(w, h)
        if span <= 0:
            return
        # Project the 2D layout back onto a camera-facing plane inside the
        # clipping range. This preserves pixel offsets for arbitrary 3D views.
        depth = volume.getNearDist() + volume.getDepth()*.5

        def world(p):
            u = .5 + (p.x()*scale - w/2)/span
            v = .5 + (h/2 - 1 - p.y()*scale)/span
            return volume.getPlanePoint(depth, coin.SbVec2f(u, v)).getValue()

        for key in self.nodes.keys() - labels.keys():
            self.root.removeChild(self.nodes.pop(key).root)
        for key, label in labels.items():
            if key not in self.nodes:
                self.nodes[key] = _CoinTag()
                self.root.addChild(self.nodes[key].root)
            self.nodes[key].update(label, world, scale, font)


class Annotations(QtWidgets.QWidget):
    """Lay out Coin tags, hit regions, axes and transient dimension previews."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setGeometry(parent.rect())
        self.labels = {}
        self.dragger = None
        self.box = None
        self.icons = {}
        self.axes = {}
        self.preview = []
        self.show()

    def _point(self, h):
        if h in self.points:
            return self.points[h]
        if self.project and h in self.geo.entities:
            return self.project(self.geo.point(h))
        return None

    def _path(self, h, helpers):
        if h in self.paths:
            return self.paths[h]
        if h < 0 and -h <= len(helpers):
            helper = helpers[-h - 1]
            if helper[0] == "segment":
                return [self._point(p) for p in helper[1:]]
        entity = self.geo.entities.get(h)
        if entity and entity["type"] == s.SLVS_E_LINE_SEGMENT:
            return [self._point(p) for p in entity["point"][:2]]
        return []

    def _guide(self, c, mode, helpers, frame):
        """Return a stable screen anchor plus painter inputs for this dimension."""
        kind = c["type"]
        a, b = c.get("entityA", 0), c.get("entityB", 0)
        pa, pb = (self._point(c.get(key)) for key in ("ptA", "ptB"))
        if kind in (s.SLVS_C_PT_ON_LINE, s.SLVS_C_PT_ON_CIRCLE):
            return pa, ("simple",)
        first, second = self._path(a, helpers), self._path(b, helpers)
        if kind == s.SLVS_C_DIAMETER and first:
            center = self._point(self.geo.entities[a]["point"][0])
            if center is not None:
                return center, (mode or "diameter", first)
        if kind in (s.SLVS_C_PT_PT_DISTANCE, s.SLVS_C_PROJ_PT_DISTANCE) and None not in (pa, pb):
            direction = pb-pa
            if kind == s.SLVS_C_PROJ_PT_DISTANCE:
                if first and None not in first:
                    direction = first[0] - first[-1]
                elif frame and self.project and mode in ("x", "y"):
                    origin, u, v = frame
                    axis = u if mode == "x" else v
                    p, q = self.project(origin), self.project(tuple(x+y for x, y in zip(origin, axis)))
                    if None not in (p, q):
                        direction = q-p
            return (pa + pb) / 2, ("linear", pa, pb, direction)
        if kind == s.SLVS_C_PT_LINE_DISTANCE and first and pa is not None and None not in first:
            v = _unit(first[-1]-first[0])
            foot = first[0] + v * QtCore.QPointF.dotProduct(pa-first[0], v)
            return (pa + foot) / 2, ("linear", pa, foot, pa-foot)
        if kind == s.SLVS_C_ANGLE and first and second and None not in first + second:
            line1, line2 = QtCore.QLineF(*first), QtCore.QLineF(*second)
            result, center = line1.intersects(line2)
            if result != QtCore.QLineF.NoIntersection:
                va = first[0]-first[-1]
                vb = second[0]-second[-1]
                if c.get("other"):
                    va = -va
                # Flip both rays together toward the actual selected segments.
                if QtCore.QPointF.dotProduct(va, (first[0]+first[-1])*.5-center) < 0:
                    va, vb = -va, -vb
                return center, ("angle", va, vb)
        anchors = [p for p in (pa, pb) if p is not None]
        for key in ("entityA", "entityB", "entityC", "entityD"):
            h = c.get(key, 0)
            path = self._path(h, helpers)
            if path and None not in path:
                anchors.append((path[0] + path[-1]) * .5 if len(path) == 2 else path[len(path)//2])
            elif h in self.points:
                anchors.append(self.points[h])
        if anchors:
            return sum(anchors, QtCore.QPointF()) / len(anchors), ("simple",)
        return None, None

    def _badge_anchor(self, handle):
        path = self.paths.get(handle)
        if not path:
            return self.points.get(handle)
        # A viewport-dependent midpoint slides along the curve as the view
        # moves. Keep a fixed model anchor even when part of it leaves the view.
        if len(path) != 2:
            return path[len(path)//2]
        if self.project:
            a, b = map(self.geo.point, self.geo.entities[handle]["point"][:2])
            return self.project(tuple((x+y)*.5 for x, y in zip(a, b)))
        return (path[0] + path[1])*.5

    def _badges(self, c, ink, operands, data, overrides):
        """One movable label per operand, all selecting the same constraint."""
        h, kind = c["h"], c["type"]
        if kind not in self.icons:
            self.icons[kind] = Gui.getIcon(tool_icon(_ICONS[kind]))
        text = f"C{h}"
        metrics = self.fontMetrics()
        saved = data.get("operand_offsets", {}).get(str(h), {})
        default = data["offsets"].get(str(h), (22, -21))
        for operand in operands:
            center = self._badge_anchor(operand)
            if center is None:
                continue
            key = h, operand
            offset = overrides.get(key, saved.get(str(operand)))
            rect = QtCore.QRectF(0, 0, metrics.horizontalAdvance(text) + 32, max(22, metrics.height()+4))
            rect.moveCenter(center + QtCore.QPointF(*(offset or default)))
            self.labels[key] = rect, text, ink, center, ("badge", self.icons[kind])

    def _label(self, c, mode, ink, offset=None, *, pos=None, helpers=(), frame=None):
        center, guide = self._guide(c, mode, helpers, frame)
        if center is None:
            return None
        text = label_text(c, self.planes, mode)
        metrics = self.fontMetrics()
        height = max(22, metrics.height()+4)
        if c["type"] == s.SLVS_C_POINTS_COINCIDENT:
            guide = ("coincident",)
            rect = QtCore.QRectF(0, 0, height, height)
        else:
            rect = QtCore.QRectF(0, 0, metrics.horizontalAdvance(text)+10, height)
        if pos is not None:
            rect.moveCenter(pos)
        else:
            rect.moveCenter(center + QtCore.QPointF(*(offset or (15, -20))))
        return rect, text, ink, center, guide

    def layout_labels(self, data, points, paths, selected, failed, overrides, project=None,
                      camera_motion=False):
        self.planes = plane_names(data)
        self.geo, self.project = shape.index(data), project
        self.points, self.paths = points, paths
        previous = self.labels
        self.labels = {}
        self.palette_colors = {name: QtGui.QColor.fromRgbF(*_color(name))
                               for name in ("failed", "selected", "dimension", "symbol", "reference")}
        modes = data.get("dimension_modes", {})
        references = set(data["axes"].values()) | set(data["planes"].values())
        for c in data["constraints"]:
            h = c["h"]
            base = "dimension" if constraints.dimension_type(c["type"]) else "symbol"
            ink = self.palette_colors["failed" if h in failed else "selected" if h in selected else base]
            if base == "symbol" and c["type"] not in _INCIDENCE and c["type"] in _ICONS:
                operands = dict.fromkeys(c[key] for key in ("ptA", "ptB", "entityA", "entityB", "entityC", "entityD")
                                         if c.get(key) and c[key] not in references)
                if len(operands) > 1:
                    self._badges(c, ink, operands, data, overrides)
                    continue
            offset = overrides.get(h, data.get("offsets", {}).get(str(h)))
            label = self._label(c, modes.get(str(h)), ink, offset)
            if label:
                self.labels[h] = label
        for name, measurement in data.get("measurements", {}).items():
            if measurement.get("kind") != "dimension":
                continue
            c = dict(measurement["fields"], type=measurement["type"], valA=measurement["value"])
            ink = self.palette_colors["selected" if name in selected else "reference"]
            offset = overrides.get(name, measurement.get("offset"))
            label = self._label(c, measurement.get("mode"), ink, offset)
            if label:
                self.labels[name] = label
        self.labels = label_layout.arrange(self.labels, data, points, paths, selected, failed, overrides,
                                          previous, constraint_view.mode, camera_motion)
        self.update()

    def clear_dimension(self):
        self.preview.clear()
        self.update()

    def preview_dimension(self, candidate, pos, frame, *, reference=False):
        self.preview.clear()
        ink = self.palette_colors["reference" if reference else "dimension"]
        for i, (kind, fields) in enumerate(candidate.parts):
            mode = ("x", "y")[i % 2] if candidate.mode == "lock" else candidate.mode
            target = pos + QtCore.QPointF(0, 24*i)
            if candidate.mode == "lock" and i < 2:
                p = self._point(fields["ptB"])
                if p is not None:
                    target = QtCore.QPointF(p.x(), pos.y()) if i == 0 else QtCore.QPointF(pos.x(), p.y())
            label = self._label(dict(fields, type=kind), mode, ink,
                                pos=target, helpers=candidate.helpers, frame=frame)
            if label:
                self.preview.append(label)
        self.update()

    def preview_offsets(self):
        if not self.preview:
            return None
        return [(rect.center().x() - center.x(), rect.center().y() - center.y())
                for rect, _, _, center, _ in self.preview]

    def hit_key(self, pos):
        for h, (rect, *_) in reversed(self.labels.items()):
            if rect.contains(pos):
                return h
        return 0

    def hit(self, pos):
        key = self.hit_key(pos)
        return key[0] if isinstance(key, tuple) else key

    def set_box(self, start=None, end=None):
        self.box = (start, end) if start is not None else None
        self.update()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        try:
            # Committed tags are in Coin. Keep the translucent axes behind
            # them and use Qt only for the interactive placement preview.
            occupied = [row[0] for row in (*self.labels.values(), *self.preview)]
            painter.save()
            region = QtGui.QRegion(self.rect())
            for rect in occupied:
                region -= QtGui.QRegion(rect.toAlignedRect())
            painter.setClipRegion(region)
            _paint_axes(painter, self.axes, occupied)
            painter.restore()
            for rect, text, ink, center, guide in self.preview:
                painter.setBrush(QtCore.Qt.NoBrush)
                painter.setPen(QtGui.QPen(ink, 1))
                _paint_leader(painter, rect.center(), center, guide)
                _paint_tag(painter, rect, text, ink, guide)
            if self.dragger:
                self.dragger.paint(painter)
            if self.box:
                start, end = self.box
                crossing = start.x() > end.x()
                color = QtGui.QColor("#00ff00" if crossing else "#0066ff")
                pen = QtGui.QPen(color, 1, QtCore.Qt.DashLine if crossing else QtCore.Qt.SolidLine)
                painter.setPen(pen)
                color.setAlpha(35)
                painter.setBrush(color)
                painter.drawRect(QtCore.QRectF(start, end).normalized())
        finally:
            painter.end()
