"""Sketcher-style cursor and transient on-view parameters for drawing tools."""

import math

import FreeCAD as App
from PySide6 import QtCore, QtGui, QtWidgets

from . import curves, inspection, rendering, tool_icon
from .. import slvs as s
from ..i18n import tr

_Q = QtCore.Qt
_V = App.Vector
_POINTERS = {
    "Point": "Create_Point", "Line": "Create_Line_Polar", "Polyline": "Create_Lineset",
    "Circle": "Create_Circle", "Arc": "Create_Arc", "Rectangle": "Create_Box",
    "Circle3": "Create_3PointCircle", "Arc3": "Create_3PointArc",
    "Cubic": "Create_BSpline", "External": "External_Intersection", "Project": "External",
}
_LINE = ("Line", "Polyline")
_INPUT_TOOLS = (*_LINE, "Point", *curves.TOOLS, "Rectangle")
_POLAR = ("Length", "Angle")
_SPANS = ("Width", "Height")
_POSITION = ("X", "Y")
_MODES = (_POLAR, _SPANS, _POSITION)
_PRECISION = 1e-8


def _pixmap(name, size, scale, crosshair=False):
    """Use registered Qt resources, including the user's crosshair color."""
    key = tool_icon(name)
    size = round(size * scale)
    svg = QtCore.QFile(f"icons:{key}.svg")
    pixmap = QtGui.QPixmap()
    if svg.open(QtCore.QIODevice.ReadOnly):
        xml = bytes(svg.readAll())
        if crosshair:
            view = App.ParamGet("User parameter:BaseApp/Preferences/View")
            color = view.GetUnsigned("CursorCrosshairColor", 0xffffffff) >> 8
            xml = xml.replace(b"#ffffff", f"#{color:06x}".encode())
        pixmap.loadFromData(xml, "SVG")
    if pixmap.isNull():
        pixmap = QtGui.QIcon(key).pixmap(size, size)
    pixmap = pixmap.scaled(size, size, _Q.KeepAspectRatio, _Q.SmoothTransformation)
    pixmap.setDevicePixelRatio(scale)
    return pixmap


def cursor_for(tool, scale, mode=0):
    """Match Gui::ToolHandler and DrawSketchHandlerDimension in FreeCAD 26.3."""
    if tool == "Dimension":
        image = _pixmap("Sketcher_Crosshair", 32, scale, True)
        brush = QtGui.QPainter(image)
        brush.drawPixmap(16, 16, _pixmap("Constraint_Dimension", 16, scale))
        brush.end()
    else:
        name = "Create_Line" if tool == "Line" and mode else _POINTERS.get(tool)
        if not name:
            return None
        image = _pixmap("Sketcher_Pointer_" + name, 32, scale, True)
    hot = int(8 * scale) if QtGui.QGuiApplication.platformName() == "xcb" else 8
    return QtGui.QCursor(image, hot, hot) if not image.isNull() else QtGui.QCursor(_Q.CrossCursor)


def _quantity(name, value):
    return App.Units.Quantity(value, App.Units.Angle if name in ("Angle", "Sweep") else App.Units.Length)


def _parse(name, text):
    try:
        quantity = App.Units.Quantity(text.strip().replace(",", "."))
        unit = _quantity(name, 1.)
        if quantity.Unit.Type == "1":
            result = quantity.Value * unit.getUserPreferred()[1]
        elif quantity.Unit == unit.Unit:
            result = quantity.Value
        else:
            raise ValueError
        if not math.isfinite(result):
            raise ValueError
    except (ValueError, RuntimeError, TypeError, OverflowError):
        raise ValueError(tr("Enter a valid value")) from None
    if name in ("Length", "Radius", "Diameter") and result <= _PRECISION:
        raise ValueError(tr("Length must be positive"))
    if name == "Sweep" and not _PRECISION < abs(result) < 360. - _PRECISION:
        raise ValueError(tr("Enter a valid value"))
    return result


def _components(p, frame):
    o, u, v = map(_V, frame)
    delta = _V(p) - o
    return delta.dot(u), delta.dot(v), delta.dot(u.cross(v))


def _coordinates(values, frame):
    o, u, v = map(_V, frame)
    x, y, z = values
    return tuple(o + u * x + v * y + u.cross(v) * z)


def _parameters(fields, xyz, start, frame, locks):
    """Apply typed values to the initial cursor pick, in the active U/V frame."""
    if fields == _POSITION:
        x, y, z = _components(xyz, frame)
        vals = (locks.get("X", x), locks.get("Y", y))
        return _coordinates((*vals, z), frame), vals
    local = start, *frame[1:]
    x, y, z = _components(xyz, local)
    if fields[0] in ("Radius", "Diameter"):
        scale = 2 if fields[0] == "Diameter" else 1
        radius = locks.get(fields[0], scale*math.hypot(x, y)) / scale
        angle = math.radians(locks["Angle"]) if "Angle" in locks else math.atan2(y, x)
        values = (scale*radius, math.degrees(angle))[:len(fields)]
        return _coordinates((radius * math.cos(angle), radius * math.sin(angle), 0), local), values
    if fields == _SPANS:
        vals = abs(x), abs(y)
        x = math.copysign(locks.get("Width", vals[0]), x)
        y = math.copysign(locks.get("Height", vals[1]), y)
        return _coordinates((x, y, z), local), (abs(x), abs(y))
    length = math.hypot(x, y, z)
    angle = math.degrees(math.atan2(y, x))
    if "Angle" in locks:
        angle = locks["Angle"]
        dx, dy = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        radial = abs(x * dx + y * dy) if "Length" not in locks else math.hypot(x, y)
        x, y = radial * dx, radial * dy
        length = math.hypot(radial, z)
    if "Length" in locks:
        target = locks["Length"]
        if length < _PRECISION:
            x, y, z = math.cos(math.radians(angle)), math.sin(math.radians(angle)), 0.
            length = 1.
        x, y, z = (val * target / length for val in (x, y, z))
        length = target
    return _coordinates((x, y, z), local), (length, angle)


def _distance(proxy, plane, start, end, mode, value):
    from .. import dimensions
    axis = dimensions.axis_handle(proxy, plane, mode)
    h = proxy.add_constraint(s.SLVS_C_PROJ_PT_DISTANCE, ptA=start, ptB=end, entityA=axis, valA=value)
    proxy.set_dimension_mode(h, mode)


def _position(proxy, plane, point, values):
    origin = proxy.entity(plane)["point"][0]
    for key in _POSITION:
        if key in values:
            _distance(proxy, plane, origin, point, key.lower(), values[key])


class DrawingHints(QtWidgets.QWidget):
    """Mouse-transparent overlay. The viewport owns focus and routes the keys."""

    def __init__(self, viewport):
        super().__init__(viewport.widget)
        self.vp = viewport
        self.editor = viewport.editor
        self.setObjectName("SlvSketchHints")
        self.setAttribute(_Q.WA_TransparentForMouseEvents)
        self.setAttribute(_Q.WA_NoSystemBackground)
        self.setGeometry(viewport.widget.rect())
        self.saved = None
        self.details = ()
        self.tool = None
        self.mode = 0
        self.pos = self.raw = self.snap = self.xyz = None
        self.fields, self.values = (), ()
        self.radius_lock = None
        self.second_locks = {}
        self.sweep = 0.
        self.start_locks = {}
        self._reset()

    def _reset(self):
        self.locks = {}
        self.active = 0
        self.buffer = ""
        self.error = ""
        self.stage = tuple(self.editor.points)

    def _cursor(self):
        widget = self.vp.widget
        self.pointer = cursor_for(self.tool, widget.devicePixelRatioF(), self.mode)
        if self.pointer:
            widget.setCursor(self.pointer)
        elif self.saved is not None:
            old, explicit = self.saved
            if explicit:
                widget.setCursor(old)
            else:
                widget.unsetCursor()
            self.saved = None

    def set_tool(self, tool):
        self.details = ()
        if tool and self.saved is None:
            widget = self.vp.widget
            self.saved = widget.cursor(), widget.testAttribute(_Q.WA_SetCursor)
        self.tool = tool
        self.mode = 0
        self.start_locks.clear()
        self.radius_lock = None
        self.second_locks.clear()
        self.sweep = 0.
        self.circle_field = curves.circle_field() if tool == "Circle" else None
        self._reset()
        self.fields, self.values = (), ()
        self.pos = self.raw = self.snap = self.xyz = None
        self.hide()
        self._cursor()

    def inspect(self, pos=None, handle=0):
        if self.tool:
            return
        self.details = inspection.describe(self.vp.scene.geo, handle) if handle else ()
        if not self.details:
            self.hide()
            return
        self.pos = pos
        self.setGeometry(self.vp.widget.rect())
        self.show()
        self.update()

    def close(self):
        try:
            self.set_tool(None)
            self.deleteLater()
        except RuntimeError:
            pass  # Qt already destroyed the view and its children.

    def _fields(self):
        if self.tool not in _INPUT_TOOLS:
            return ()
        if not self.editor.points or self.tool in curves.RIM:
            return _POSITION
        if self.tool in _LINE:
            return _MODES[self.mode]
        if self.tool == "Rectangle":
            return _SPANS
        if self.tool == "Circle":
            return (self.circle_field,)
        return ("Radius", "Angle") if len(self.editor.points) == 1 else ("Sweep",)

    def _input(self):
        values = self.locks.copy()
        if self.buffer:
            values[self.fields[self.active]] = _parse(self.fields[self.active], self.buffer)
        return values

    def _evaluate(self):
        self.fields = self._fields()
        if not self.fields:
            self.xyz = self.raw
            self.values = ()
            return
        frame = self.vp.drawing_frame
        anchor = self.editor.points[-1] if self.editor.points else frame[0]
        locks = self._input()
        if self.fields == ("Sweep",):
            arc = self.editor.points[0], *frame[1:]
            u, v, _ = _components(anchor, arc)
            alpha = math.atan2(v, u)
            sweep = locks.get("Sweep", curves.signed_sweep(arc[0], anchor, self.raw, frame, self.sweep))
            self.sweep = sweep
            beta, radius = alpha + math.radians(sweep), math.hypot(u, v)
            self.xyz = _coordinates((radius * math.cos(beta), radius * math.sin(beta), 0), arc)
            self.values = (sweep,)
        else:
            self.xyz, self.values = _parameters(self.fields, self.raw, anchor, frame, locks)

    def track(self, pos, xyz, snap):
        """Resolve provisional values before preview and before a mouse click."""
        self.pos, self.raw, self.snap = pos, xyz, snap
        if self.tool and self.pointer and self.vp.widget.cursor() != self.pointer:
            # Navigation gestures may temporarily replace the viewer cursor.
            self.vp.widget.setCursor(self.pointer)
        if not self.tool or (xyz is None and self.tool not in ("Dimension", "External", "Project")):
            self.hide()
            return xyz, snap
        if self.geometry() != self.vp.widget.rect():
            self.setGeometry(self.vp.widget.rect())
        self.show()
        try:
            self._evaluate()
            self.error = ""
        except ValueError as exc:
            self.error = str(exc)
            self.update()
            return None, None
        self.update()
        # An explicit input has precedence over a nearby automatic snap. Do
        # not add a coincidence that duplicates the user's driving dimensions.
        if not self.fields or not (self.locks or self.buffer):
            # An unsnapped arc endpoint follows the same sweep as the preview.
            if self.fields == ("Sweep",) and not snap:
                return self.xyz, None
            return xyz, snap
        return self.xyz, None

    def advance(self):
        """Transfer first-point inputs only after a successful editor pick."""
        if self.stage == tuple(self.editor.points) and self.tool != "Point":
            return
        if not self.stage and self.editor.points:
            self.start_locks = self._input()
        elif self.tool in ("Arc", "Arc3") and len(self.editor.points) == 2:
            self.second_locks = self._input()
            self.radius_lock = self.second_locks.get("Radius")
            self.sweep = 0.
        else:
            self.radius_lock = None
            self.second_locks.clear()
            self.sweep = 0.
            self.start_locks.clear()
        self._reset()
        self.hide()
        self.fields = self._fields()
        self.values = ()
        if self.editor.points:
            self.raw, self.snap = self.editor.points[-1], None
        if self.raw is not None and self.fields:
            self._evaluate()

    def _redraw(self):
        xyz, snap = self.track(self.pos, self.raw, self.snap)
        if xyz is not None:
            self.editor.moved(xyz, snap)
        else:
            self.vp.set_preview()

    def key(self, event):
        if self.tool not in _INPUT_TOOLS:
            return False
        key, text, mods = event.key(), event.text(), event.modifiers()
        enter = key in (_Q.Key_Return, _Q.Key_Enter)
        tab = key in (_Q.Key_Tab, _Q.Key_Backtab)
        control = bool(mods & (_Q.ControlModifier | _Q.MetaModifier))
        paste = event.matches(QtGui.QKeySequence.Paste)
        if mods & _Q.AltModifier or (control and not (paste or enter)):
            return False
        mode = key == _Q.Key_M and self.tool in (*_LINE, *curves.TOOLS) and not self.buffer
        clear = key in (_Q.Key_Delete, _Q.Key_Backspace)
        cancel = key == _Q.Key_Escape and bool(self.buffer or self.locks)
        typing = bool(text and text.isprintable() and (text[0] in "0123456789-,.+" or self.buffer))
        if not (enter or tab or mode or clear or cancel or typing or paste):
            return False
        event.accept()
        if event.type() == QtCore.QEvent.ShortcutOverride:
            return True
        if mode and self.tool in curves.TOOLS:
            self.editor.start_tool(self.tool[:-1] if self.tool in curves.RIM else self.tool+"3")
            return True
        if self.raw is None:
            pos = QtCore.QPointF(self.vp.widget.rect().center())
            self.track(pos, self.vp._position(pos) or self.vp.drawing_frame[0], None)
        if mode:
            self.mode = (self.mode + 1) % len(_MODES)
            self._reset()
            self._cursor()
        elif cancel:
            self._reset()
        elif clear:
            self.locks.pop(self.fields[self.active], None)
            self.buffer = self.buffer[:-1] if key == _Q.Key_Backspace else ""
        elif enter or tab:
            if self.error:
                self.editor.message(self.error)
                return True
            if self.buffer or (enter and not control):
                name = self.fields[self.active]
                self.locks[name] = self._input().get(name, self.values[self.active])
            self.buffer = ""
            if (control and enter) or len(self.locks) == len(self.fields):
                xyz, snap = self.track(self.pos, self.raw, self.snap)
                if xyz is not None:
                    self.editor.clicked(xyz, snap)
                    self.advance()
                    self.vp.clear_axis()
                return True
            step = -1 if key == _Q.Key_Backtab or mods & _Q.ShiftModifier else 1
            self.active = (self.active + step) % len(self.fields)
        else:
            self.locks.pop(self.fields[self.active], None)
            self.buffer += QtWidgets.QApplication.clipboard().text().strip() if paste else text
        self._redraw()
        return True

    def apply_line(self, proxy, line):
        """Persist typed driving values as native constraints in the line's transaction."""
        if self.tool not in _LINE or not (self.start_locks or self.locks or self.buffer):
            return
        from .. import dimensions
        wp = self.vp.plane
        a, b = proxy.endpoints(line)
        locks = self._input()
        if not self.vp.temporary:
            _position(proxy, wp, a, self.start_locks)
            _position(proxy, wp, b, locks)
        if "Length" in locks:
            proxy.add_constraint(s.SLVS_C_PT_PT_DISTANCE, ptA=a, ptB=b,
                                 wrkpl=wp if self.vp.mode == "In Workplane" else 0, valA=locks["Length"])
        if self.vp.temporary:
            return  # Temporary frame components are initial values only.
        if "Angle" in locks:
            value = math.remainder(locks["Angle"], 360.)
            if abs(math.sin(math.radians(value))) < _PRECISION:
                proxy.add_constraint(s.SLVS_C_HORIZONTAL, entityA=line, wrkpl=wp)
            elif abs(math.cos(math.radians(value))) < _PRECISION:
                proxy.add_constraint(s.SLVS_C_VERTICAL, entityA=line, wrkpl=wp)
            else:
                # Native line direction is start minus end. Reverse it to
                # measure the positive drawing direction relative to U.
                axis = dimensions.axis_handle(proxy, wp, "x")
                proxy.add_constraint(s.SLVS_C_ANGLE, entityA=line, entityB=axis, other=1, wrkpl=wp, valA=value)
        for i, key in enumerate(_SPANS):
            if key in locks:
                if abs(self.values[i]) < _PRECISION:
                    kind = s.SLVS_C_VERTICAL if i == 0 else s.SLVS_C_HORIZONTAL
                    proxy.add_constraint(kind, entityA=line, wrkpl=wp)
                else:
                    xyz = _components(self.xyz, (self.stage[-1], *self.vp.drawing_frame[1:]))
                    _distance(proxy, wp, a, b, ("x", "y")[i], xyz[i])

    def apply_rim_positions(self, proxy, result, reverse):
        a, b = proxy.endpoints(result)
        _position(proxy, self.vp.plane, b if reverse else a, self.start_locks)
        _position(proxy, self.vp.plane, a if reverse else b, self.second_locks)

    def apply_shape(self, proxy, result):
        """Attach only explicitly entered values to the newly drawn item."""
        if not (self.start_locks or self.locks or self.buffer or self.radius_lock):
            return
        from .. import dimensions
        wp = self.vp.plane
        locks = self._input()
        if self.tool == "Point":
            if not self.vp.temporary:
                _position(proxy, wp, result, locks)
        elif self.tool == "Rectangle":
            start = proxy.endpoints(result[0])[0]
            if not self.vp.temporary:
                _position(proxy, wp, start, self.start_locks)
            for key, mode, edge in zip(_SPANS, ("x", "y"), result):
                if key in locks:
                    a, b = proxy.endpoints(edge)
                    if self.vp.mode == "Free 3D":
                        proxy.add_constraint(s.SLVS_C_PT_PT_DISTANCE, ptA=a, ptB=b, valA=abs(locks[key]))
                        continue
                    candidate = dimensions.choose(proxy.data(), [a, b], mode, plane=wp)
                    dimensions.commit(proxy, candidate, abs(locks[key]))
        elif self.tool in ("Arc", "Circle"):
            center = proxy.entity(result)["point"][0]
            if not self.vp.temporary:
                _position(proxy, wp, center, self.start_locks)
            radius = locks.get("Radius", self.radius_lock)
            if "Diameter" in locks or radius is not None:
                value = locks["Diameter"] if "Diameter" in locks else 2*radius
                h = proxy.add_constraint(s.SLVS_C_DIAMETER, entityA=result, valA=value)
                proxy.set_dimension_mode(h, "diameter" if "Diameter" in locks else "radius")
            if abs(abs(locks.get("Sweep", 0.)) - 180.) < _PRECISION:
                # A cosine angle has zero derivative at 180 degrees. The
                # native arc already keeps the two radii equal, so require
                # its center to lie on the chord for a semicircle.
                center, a, b = proxy.entity(result)["point"]
                fields = dict(ptA=center, entityA=-1, wrkpl=wp)
                candidate = dimensions.Candidate("arc_angle", ((s.SLVS_C_PT_ON_LINE, fields),),
                                                 (("segment", a, b),))
                (kind, fields), = dimensions.materialize(proxy, candidate)
                proxy.add_constraint(kind, **fields)
            elif "Sweep" in locks:
                candidate = dimensions.choose(proxy.data(), [result], "arc_angle", plane=wp)
                dimensions.commit(proxy, candidate, abs(locks["Sweep"]))

    def _prompt(self):
        points = self.editor.points
        if self.tool in curves.RIM:
            return (tr("Pick first rim point"), tr("Pick second rim point"),
                    tr("Pick third rim point"))[len(points)]
        if self.tool in _LINE:
            if not points:
                return tr("Pick first point")
            return tr("Pick next point") if self.tool == "Polyline" else tr("Pick second point")
        if self.tool in ("Arc", "Circle"):
            if not points:
                return tr("Pick center")
            if self.tool == "Circle":
                return tr("Pick rim point")
            return tr("Pick arc start") if len(points) == 1 else tr("Pick arc end")
        if self.tool == "Rectangle":
            return tr("Pick opposite corner") if points else tr("Pick first point")
        if self.tool == "Cubic":
            return tr("Pick control point") if len(points) in (1, 2) else tr("Pick a point")
        return tr("Pick a point") if self.tool == "Point" else tr("Select geometry")

    def _display_values(self):
        if self.fields:
            return list(zip(self.fields, self.values))
        if self.xyz is None:
            return []
        return list(zip(_POSITION, _components(self.xyz, self.vp.drawing_frame)))

    def _line_guides(self, painter):
        """Reference the drawing plane's U axis even in a rotated perspective view."""
        project = self.vp.project
        start = self.editor.points[-1]
        a, b = project(start), project(self.xyz)
        if a is None or b is None:
            return []
        delta = b - a
        length = math.hypot(delta.x(), delta.y())
        if length < 10:
            return []
        unit = delta / length
        offset = QtCore.QPointF(unit.y(), -unit.x()) * 28
        painter.setPen(QtGui.QPen(QtGui.QColor("#e13831"), 1.2))
        painter.drawLine(a + offset, b + offset)
        for p, sign in ((a, 1), (b, -1)):
            tip = p + offset
            painter.drawLine(p, tip + offset * .18)
            for side in (-1, 1):
                painter.drawLine(tip, tip + unit * (7 * sign) + offset * (.1 * side))
        theta = math.radians(self.values[1])
        radius = self.values[0] * min(.58, 62. / length)
        frame = (start, *self.vp.drawing_frame[1:])

        def at(t, r):
            return project(_coordinates((r * math.cos(t), r * math.sin(t), 0), frame))

        arc = [at(theta * i / 32, radius) for i in range(33)]
        if all(p is not None for p in arc):
            painter.drawLine(a, arc[0])
            painter.drawPolyline(QtGui.QPolygonF(arc))
        return [(a + b) * .5 + offset, at(theta / 2, radius * 1.35)]

    def _box(self, painter, text, center, occupied, active=False, locked=False, error=False):
        metrics = painter.fontMetrics()
        rect = QtCore.QRectF(0, 0, min(self.width() - 8, metrics.horizontalAdvance(text) + 14),
                            metrics.height() + 6)
        rect.moveCenter(center)
        rect.moveLeft(max(4, min(rect.left(), self.width() - rect.width() - 4)))
        rect.moveTop(max(4, min(rect.top(), self.height() - rect.height() - 4)))
        # Choose the nearest free row, even when the cursor is near a corner.
        preferred = rect.top()
        rows = [preferred]
        for taken in occupied:
            rows.extend((taken.bottom() + 4, taken.top() - rect.height() - 4))
        for y in sorted(rows, key=lambda row: abs(row-preferred)):
            if 4 <= y <= self.height() - rect.height() - 4:
                trial = rect.translated(0, y-preferred)
                if not any(trial.intersects(taken) for taken in occupied):
                    rect = trial
                    break
        occupied.append(rect)
        # Keep state visible on the common white surface, even with a dark theme.
        if error:
            border, ink = "#bf3030", "#741313"
        elif locked:
            border, ink = "#168452", "#064f36"
        elif active:
            border, ink = "#146ccb", "#073b75"
        else:
            border, ink = "#64748b", "#152238"
        rendering.paint_tip_frame(painter, rect, QtGui.QColor(border))
        painter.setPen(QtGui.QColor(ink))
        painter.drawText(rect, _Q.AlignCenter, text)

    def paintEvent(self, event):
        if not (self.tool or self.details) or self.pos is None:
            return
        painter = QtGui.QPainter(self)
        try:
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            occupied = [QtCore.QRectF(self.vp.selector.geometry()),
                        QtCore.QRectF(self.pos.x() - 10, self.pos.y() - 10, 36, 36)]
            direction = 1 if self.pos.y() + 150 < self.height() else -1
            anchor = self.pos + QtCore.QPointF(60, 38 * direction)
            gap = QtCore.QPointF(0, (painter.fontMetrics().height() + 11) * direction)
            if self.details:
                for line in self.details:
                    width = painter.fontMetrics().horizontalAdvance(line) + 14
                    x = self.pos.x()+20+width/2
                    if x+width/2 > self.width():
                        x = self.pos.x()-20-width/2
                    self._box(painter, line, QtCore.QPointF(x, anchor.y()), occupied)
                    anchor += gap
                return
            guides = []
            if self.fields in (_POLAR, ("Radius", "Angle")) and self.values and self.editor.points and self.xyz:
                guides = self._line_guides(painter)
            elif self.tool == "Circle" and self.editor.points and self.xyz:
                center = _V(self.editor.points[0])
                a = self.vp.project(center*2 - _V(self.xyz) if self.circle_field == "Diameter" else center)
                b = self.vp.project(self.xyz)
                if a is not None and b is not None:
                    painter.setPen(QtGui.QPen(QtGui.QColor("#e13831"), 1.2))
                    painter.drawLine(a, b)
                    rendering._arrow(painter, b, a-b)
                    if self.circle_field == "Diameter":
                        rendering._arrow(painter, a, b-a)
                    guides = [(a+b)*.5 + QtCore.QPointF(0, -18)]
            for i, (name, value) in enumerate(self._display_values()):
                active = bool(self.fields) and i == self.active
                text = self.buffer + "▏" if active and self.buffer else _quantity(name, value).UserString
                center = guides[i] if i < len(guides) and guides[i] is not None else anchor
                if center is anchor:
                    anchor = anchor + gap
                label = tr(name)
                if name in _POSITION:
                    plane = next((tag for tag, h in self.vp.data["planes"].items() if self.vp.plane == h), "UV")
                    label = "UV"[i] if self.vp.temporary else plane[i]
                self._box(painter, label + "  " + text, center, occupied, active, name in self.locks)
            if self.error:
                self._box(painter, self.error, anchor, occupied, error=True)
            else:
                hint = self._prompt()
                if self.tool in (*_LINE, *curves.TOOLS):
                    hint += "  ·  " + tr("M: switch mode")
                self._box(painter, hint, anchor, occupied)
                if self.fields:
                    self._box(painter, tr("Tab: next value · Enter: accept"), anchor + gap, occupied)
        finally:
            painter.end()
