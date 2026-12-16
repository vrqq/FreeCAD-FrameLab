"""Unpickable Coin preview geometry and screen-space dimension labels."""

from collections import defaultdict
from math import atan2, cos, sin, tau

import FreeCAD as App
import Part
from PySide6 import QtCore, QtGui, QtWidgets
from pivy import coin

from .. import constraints, shape, slvs as s
from ..i18n import tr

_POINT = (s.SLVS_E_POINT_IN_3D, s.SLVS_E_POINT_IN_2D)
_COLORS = {
    "normal": (1., 1., 1.), "construction": (.23, .66, 1.), "external": (.94, .32, .85),
    "vertex": (1., .27, .27), "selected": (.2, .95, .56), "preview": (1., .84, .14),
    "origin": (.94, .83, .36), "failed": (1., .36, .08), "handle": (.65, .73, .83),
}
_SYMBOLS = {
    s.SLVS_C_POINTS_COINCIDENT: "●", s.SLVS_C_HORIZONTAL: "━", s.SLVS_C_VERTICAL: "┃",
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


def label_text(c, planes):
    kind = c["type"]
    value = c.get("valA", 0.)
    quantity = constraints.dimension_type(kind)
    if quantity in ("App::PropertyLength", "App::PropertyDistance"):
        text = ("Ø " if kind == s.SLVS_C_DIAMETER else "") + App.Units.Quantity(value, App.Units.Length).UserString
    elif quantity == "App::PropertyAngle":
        text = App.Units.Quantity(value, App.Units.Angle).UserString
    elif quantity == "App::PropertyFloat":
        text = f"×{value:.6g}"
    else:
        text = tr(_SYMBOLS[kind]) if kind in _SYMBOLS else constraints.label(kind)
    plane = c.get("wrkpl", 0)
    if plane and quantity:
        text += f" [{planes.get(plane, 'P' + str(plane))}]"
    return text


def preview_path(tool, points, xyz, frame):
    """Construct a temporary drawing guide without changing the feature."""
    pts = [App.Vector(p) for p in (*points, xyz)]
    _, u, v = map(App.Vector, frame)
    if len(pts) == 2 and tool == "Rectangle":
        a, b = pts
        side = u * (b - a).dot(u)
        pts = [a, a + side, b, b - side, a]
    elif len(pts) >= 2 and tool in ("Circle", "Arc"):
        center, start = pts[:2]
        offset = start - center
        radius = offset.Length
        sweep, angle = tau, 0.
        if tool == "Arc":
            if len(pts) < 3:
                return [tuple(p) for p in pts]
            angle = atan2(offset.dot(v), offset.dot(u))
            end = pts[2] - center
            sweep = (atan2(end.dot(v), end.dot(u)) - angle) % tau or tau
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

    def preview(self, points):
        self.guide.removeAllChildren()
        if points:
            _batch(self.guide, [[self.world(p) for p in points]], "preview", len(points) == 1)

    def highlight(self, handle):
        self.marker.removeAllChildren()
        if handle in self.points:
            _batch(self.marker, [[self.world(self.points[handle])]], "preview", vertices=True)
        elif handle in self.paths:
            _batch(self.marker, [[self.world(p) for p in self.paths[handle]]], "preview")


class Annotations(QtWidgets.QWidget):
    """Qt text and hit boxes in logical pixels, independent of zoom and DPI."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setGeometry(parent.rect())
        self.labels = {}
        self.show()

    def layout_labels(self, data, points, paths, selected, failed, overrides):
        planes = {h: name for name, h in data["planes"].items()}
        labels = {}
        palette = {name: QtGui.QColor.fromRgbF(*_color(name)) for name in ("failed", "selected", "dimension", "symbol")}
        for c in data["constraints"]:
            h = c["h"]
            anchors = []
            for key in ("ptA", "ptB", "entityA", "entityB", "entityC", "entityD"):
                operand = c.get(key)
                if operand in points:
                    anchors.append(points[operand])
                elif operand in paths:
                    path = paths[operand]
                    anchors.append((path[0] + path[-1]) * .5 if len(path) == 2 else path[len(path)//2])
            if not anchors:
                continue
            center = sum(anchors, QtCore.QPointF()) / len(anchors)
            text = label_text(c, planes)
            rect = QtCore.QRectF(self.fontMetrics().boundingRect(text)).adjusted(-5, -2, 5, 2)
            offset = overrides.get(h, data.get("offsets", {}).get(str(h)))
            rect.moveCenter(center + QtCore.QPointF(*(offset or (15, -20))))
            if offset is None:
                while any(rect.intersects(old[0]) for old in labels.values()):
                    rect.translate(0, -rect.height() - 2)
            base = "dimension" if constraints.dimension_type(c["type"]) else "symbol"
            ink = palette["failed" if h in failed else "selected" if h in selected else base]
            labels[h] = rect, text, ink, center, anchors if c["type"] == s.SLVS_C_PT_PT_DISTANCE else []
        self.labels = labels
        self.update()

    def hit(self, pos):
        for h, (rect, *_) in reversed(self.labels.items()):
            if rect.contains(pos):
                return h
        return 0

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        for rect, text, ink, center, anchors in self.labels.values():
            color = QtGui.QColor(ink)
            painter.setPen(QtGui.QPen(color, 1))
            if len(anchors) == 2:
                a, b = anchors
                d = b - a
                length = (d.x()**2 + d.y()**2)**.5
                if length > 1:
                    unit = d / length
                    normal = QtCore.QPointF(-unit.y(), unit.x())
                    delta = normal * QtCore.QPointF.dotProduct(rect.center() - center, normal)
                    painter.drawLine(a + delta, b + delta)
                    for point, sign in ((a, 1), (b, -1)):
                        tip = point + delta
                        painter.drawLine(point, tip)
                        for side in (-1, 1):
                            painter.drawLine(tip, tip + unit * (7 * sign) + normal * (3 * side))
            else:
                painter.drawLine(center, rect.center())
            background = 30 if color.lightnessF() > .6 else 255
            painter.setBrush(QtGui.QColor(background, background, background, 222))
            painter.drawRoundedRect(rect, 3., 3.)
            painter.drawText(rect, QtCore.Qt.AlignmentFlag.AlignCenter, text)
        painter.end()
