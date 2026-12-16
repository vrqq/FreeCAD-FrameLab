"""SlvSketch mouse, keyboard and camera handling in the active FreeCAD view."""

import math

import FreeCAD as App
import FreeCADGui as Gui
from PySide6 import QtCore, QtWidgets
from pivy import coin

from . import inspection, rendering, workplane
from .. import shape
from ..i18n import tr

_E = QtCore.QEvent.Type
_Q = QtCore.Qt
_AXIS = {"X": (1, 0, 0), "Y": (0, 1, 0), "Z": (0, 0, 1)}


def _placement(obj):
    """Resolve the feature through its actual document container path."""
    root, path = obj, ""
    while (parent := root.getParentGeoFeatureGroup()) is not None:
        path = root.Name + "." + path
        root = parent
    return obj.getGlobalPlacementOf(obj, root, path)


def intersect(ray, frame, axis=None):
    """Intersect a local camera ray with a plane or find the closest axis point."""
    a, b = map(App.Vector, ray)
    origin, u, v = map(App.Vector, frame)
    direction = b - a
    if direction.Length < 1e-12:
        return None
    direction.normalize()
    if axis:
        unit = App.Vector(_AXIS[axis])
        normal = unit - direction * direction.dot(unit)
        denominator = unit.dot(normal)
        if abs(denominator) < 1e-9:
            return None
        return tuple(origin + unit * ((a-origin).dot(normal) / denominator))
    n = u.cross(v)
    denominator = direction.dot(n)
    if abs(denominator) < 1e-8:
        return None
    return tuple(a + direction * ((origin-a).dot(n) / denominator))


def _check_axis(frame, axis):
    """An XYZ direction can only move a UV point if it lies in the plane."""
    _, u, v = map(App.Vector, frame)
    if abs(u.cross(v).dot(App.Vector(_AXIS[axis]))) > 1e-9:
        raise ValueError(tr("{0} does not lie in this workplane. Choose an in-plane axis.", axis))


def _distance2(a, b):
    d = a - b
    return QtCore.QPointF.dotProduct(d, d)


def _segment_distance2(point, a, b):
    d = b - a
    length = QtCore.QPointF.dotProduct(d, d)
    if not length:
        return _distance2(point, a)
    t = QtCore.QPointF.dotProduct(point-a, d) / length
    return _distance2(point, a + d * max(0., min(1., t)))


class Viewport(QtCore.QObject):
    """Keep transient edits separate from document geometry until mouse release."""

    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.view = Gui.getDocument(editor.obj.Document.Name).activeView()
        # FreeCAD 26.3's graphicsView() wrapper can retain a stale C++ address
        # when a document is closed and another viewer reuses its allocation.
        # Let Qt own the active MDI child's wrapper for the lifetime of the view.
        mdi = Gui.getMainWindow().findChild(QtWidgets.QMdiArea)
        window = mdi.activeSubWindow() if mdi and editor.doc == App.ActiveDocument else None
        views = window.findChildren(QtWidgets.QGraphicsView) if window else []
        self.graphics = views[0] if len(views) == 1 else self.view.graphicsView()
        self.widget = self.graphics.viewport()
        self.mode, self.plane = "Free 3D", editor.data["planes"]["XY"]
        self.drawing_frame = shape.frame(editor.data, self.plane)
        self.axis = self.tool = self.press = self._translation = None
        self.selection, self.constraints = [], []
        self.scene = self._camera = self._hover = None
        self.overrides = {}
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(250)  # Fallback for viewer changes without a paint event.
        self.timer.timeout.connect(self._sync_camera)

    def start(self):
        if self.scene is not None:
            return
        self.scene = rendering.Scene(self.view)
        self.tracking = self.widget.hasMouseTracking()
        self.labels = rendering.Annotations(self.widget)
        self.selector = workplane.Selector(self)
        from .hints import DrawingHints
        self.hints = DrawingHints(self)
        try:
            self.refresh()
            self.selector.show()
            self.widget.setMouseTracking(True)
            self.widget.installEventFilter(self)
            self.graphics.installEventFilter(self)
            self.timer.start()
        except Exception:
            self.close()
            raise

    def close(self):
        self.timer.stop()
        if self.scene is None:
            return
        self.hints.close()
        self.scene.close()
        self.scene = None
        for obj in (self.widget, self.graphics):
            try:
                obj.removeEventFilter(self)
                if obj is self.widget:
                    obj.setMouseTracking(self.tracking)
            except RuntimeError:
                pass  # The parent window was destroyed first.
        for overlay in (self.labels, self.selector):
            try:
                overlay.hide()
                overlay.deleteLater()
            except RuntimeError:
                pass

    def set_plane(self, handle):
        frame = shape.frame(self.editor.data, handle)
        self.plane, self.drawing_frame = handle, frame
        self._translation = None
        self.clear_axis()
        self.editor.mode_changed()

    def set_mode(self, mode):
        if mode not in ("Free 3D", "In Workplane"):
            raise ValueError("Unknown drawing mode")
        if mode != self.mode:
            self.mode = mode
            self.set_plane(self.plane)

    def translate_plane(self, point):
        if self.mode == "Free 3D":
            self._translation = tuple(point)
            self.drawing_frame = (self._translation, *self.drawing_frame[1:])
            self.selector.sync(self.data)

    def align_view(self):
        _, u, v = map(App.Vector, self.drawing_frame)
        local = App.Rotation(u, v, u.cross(v), "ZXY")
        orientation = _placement(self.editor.obj).Rotation.multiply(local)
        self.view.setCameraOrientation(orientation)
        self._sync_camera()

    def clear_axis(self):
        self.axis = None
        if self.scene:
            self.selector.sync(self.data)

    def set_selection(self, handles, constraints=()):
        handles, constraints = list(handles), list(constraints)
        if (handles, constraints) != (self.selection, self.constraints):
            self.selection, self.constraints = handles, constraints
            if self.scene:
                self.refresh()

    def set_tool(self, tool):
        if self.tool != tool:
            if self.tool == "Polyline" and self._translation is not None:
                self._translation = None
                self.drawing_frame = self.scene.geo.frame(self.plane)
            self.tool, self.press = tool, None
            self.hints.set_tool(tool)
            self.set_preview()
            self.clear_axis()

    def set_preview(self, points=()):
        if self.scene:
            self.scene.preview(points)

    def preview(self, tool, points, xyz):
        path = rendering.preview_path(tool, points, xyz, self.drawing_frame, self.hints.sweep)
        guides = []
        if tool == "Arc" and len(points) == 2:
            center = App.Vector(points[0])
            for tip in (path[0], path[-1]):
                guides.append((center, center + (App.Vector(tip)-center)*.8))
        elif tool in ("Circle3", "Arc3") and len(points) == 1:
            guides.append((points[0], xyz))
        self.scene.preview(path, guides)

    def refresh(self, data=None):
        if self.scene is None:
            return
        if data is None and self.editor.dimension:
            data = self.editor.dimension.staged
        self.data = self.editor.data if data is None else data
        self.failed = self.editor.failed_constraints
        self.scene.rebuild(self.data, _placement(self.editor.obj), self.selection,
                           self.constraints, self.failed)
        lost_plane = self.plane not in self.scene.geo.entities
        if lost_plane:
            self.plane = self.data["planes"]["XY"]
            self._translation = self.press = None
        frame = self.scene.geo.frame(self.plane)
        self.drawing_frame = (self._translation or frame[0], *frame[1:])
        if lost_plane:
            # Undo may remove a plane during a multi-click drawing operation.
            # Never reinterpret its pending picks as coordinates in another plane.
            self.editor.cancel()
            self.editor.message("The active plane was removed. Drawing plane reset to XY.")
        self.selector.sync(self.data)
        self._highlight(0)
        self._sync_camera(force=True)

    def _sync_camera(self, force=False):
        if self.scene is None:
            return
        try:
            state = self.view.getCamera(), self.view.getSize(), self.widget.size()
        except RuntimeError:
            self.close()
            return
        if not force and state == self._camera:
            return
        self._camera = state
        if not self.tool and not self.press:
            self.hints.inspect()
        w, h = state[1]
        self.height = h
        self.scale = w / max(self.widget.width(), 1) or 1.

        # Invert View3DInventorViewer::getNormalizedPosition on both axes.
        # FreeCAD 26.3 getPointOnScreen uses a different aspect in portrait views.
        volume = self.view.getCameraNode().getViewVolume()
        span = min(w, h)
        self.eye = None
        if self.view.getCameraType() == "Perspective":
            inverse = self.scene.placement.inverse()
            self.eye = inverse.multVec(App.Vector(volume.getProjectionPoint().getValue()))
            self.forward = inverse.Rotation.multVec(App.Vector(volume.getProjectionDirection().getValue()))

        def project(point):
            if not self._in_front(point):
                return None
            world = coin.SbVec3f(*self.scene.world(point))
            u, v, _ = volume.projectToScreen(world).getValue()
            if not math.isfinite(u) or not math.isfinite(v):
                return None
            return QtCore.QPointF((w/2 + (u-.5)*span) / self.scale,
                                   (h/2 - 1 - (v-.5)*span) / self.scale)

        self.project = project
        self._label_view = volume, w, h, self.scale
        self.labels.axes = rendering.project_axes(volume, self.scene.placement, w, h, self.scale)
        self.points = {h: q for h, p in self.scene.points.items() if (q := project(p)) is not None}
        # Never create a pickable segment joining opposite sides of the eye plane.
        self.paths = {}
        for handle, path in self.scene.paths.items():
            projected = list(map(project, path))
            if None not in projected:
                self.paths[handle] = projected
        self.anchors = {h: q for h, p in self.scene.anchors.items() if (q := project(p)) is not None}
        self._label_layout(camera_motion=not force)
        if not force and self.editor.dimension is not None:
            self.editor.dimension.camera_changed()

    def _in_front(self, point):
        return self.eye is None or self.forward.dot(App.Vector(point) - self.eye) > 1e-7

    def _label_layout(self, camera_motion=False):
        offsets = self.overrides
        if camera_motion:
            # Preserve the resolved label rows during navigation. Re-running
            # collision placement on each frame makes neighboring tags jump.
            offsets = {key: (rect.center() - center).toTuple()
                       for key, (rect, _, _, center, _) in self.labels.labels.items()}
            offsets.update(self.overrides)
        self.labels.layout_labels(self.data, self.points | self.anchors, self.paths, self.constraints,
                                  self.failed, offsets, project=self.project)
        self.scene.tags.sync(self.labels.labels, *self._label_view, self.labels.font())

    def _highlight(self, h):
        if h != self._hover:
            self._hover = h
            self.scene.highlight(h)

    def _pick(self, pos):
        # Prefer a real endpoint over a reference origin on a tie.
        choices = [(_distance2(pos, pt), self.scene.geo.entities[h]["group"] != 2, h)
                   for h, pt in self.points.items()]
        if choices:
            distance, _, point = min(choices)
            if distance <= 9**2:
                return point
        if self.tool and self.tool != "Dimension":
            return 0
        hit, best = 0, 6**2
        for h, path in self.paths.items():
            for a, b in zip(path, path[1:]):
                distance = _segment_distance2(pos, a, b)
                if distance < best:
                    hit, best = h, distance
        return hit

    def _bound_drawing(self):
        return self.mode == "In Workplane" or self.tool in ("Rectangle", "Arc", "Arc3")

    def _position(self, pos, frame=None):
        x, y = round(pos.x()*self.scale), self.height - 1 - round(pos.y()*self.scale)
        world = self.view.projectPointToLine(x, y)
        inverse = self.scene.placement.inverse()
        if frame is None:
            frame = self.drawing_frame
            if self.axis and self.editor.points:
                frame = self.editor.points[-1], *frame[1:]
            elif self.tool == "Circle" and self.editor.points:
                # A free circle may have snapped its center off the original plane.
                frame = self.editor.points[0], *frame[1:]
        xyz = intersect([inverse.multVec(pt) for pt in world], frame, self.axis)
        return xyz if xyz is not None and self._in_front(xyz) else None

    def _drawing_point(self, pos, handle):
        if not handle:
            return self._position(pos), None
        xyz = self.scene.points[handle]
        origin, u, v = map(App.Vector, self.drawing_frame)
        radius = self.tool == "Circle" and bool(self.editor.points)
        if radius:
            origin = App.Vector(self.editor.points[0])
        if self._bound_drawing() or radius:
            delta = App.Vector(xyz) - origin
            xyz = tuple(origin + u * delta.dot(u) + v * delta.dot(v))
        if self.axis:
            base = App.Vector(self.editor.points[-1]) if self.editor.points else origin
            if (App.Vector(xyz) - base).cross(App.Vector(_AXIS[self.axis])).Length > 1e-8:
                return self._position(pos), None
        return (xyz, handle) if self._in_front(xyz) else (None, None)

    def _key(self, event):
        key = event.key()
        if event.modifiers() & (_Q.ControlModifier | _Q.AltModifier | _Q.MetaModifier):
            return False
        if key == _Q.Key_Escape:
            if event.isAutoRepeat():
                return True
            if self.press is not None:
                self.press = None
                self.overrides.clear()
                self.clear_axis()
                self.refresh()
            else:
                self.editor.escape()
        elif key == _Q.Key_D and not event.isAutoRepeat():
            self.editor.start_dimension()
        elif key == _Q.Key_M and self.editor.dimension is not None:
            self.editor.dimension.cycle()
        elif self.tool in ("External", "Project"):
            return False
        elif key in (_Q.Key_Delete, _Q.Key_Backspace):
            self.editor.delete()
        elif key in (_Q.Key_X, _Q.Key_Y, _Q.Key_Z):
            if not event.isAutoRepeat():
                axis = None if self.axis == chr(key) else chr(key)
                self.clear_axis()
                if axis and self.tool and (self._bound_drawing()
                                           or (self.tool == "Circle" and self.editor.points)):
                    _check_axis(self.drawing_frame, axis)
                self.axis = axis
                self.selector.sync(self.data)
        else:
            return False
        return True

    def _on_press(self, pos, event):
        ctrl = bool(event.modifiers() & (_Q.ControlModifier | _Q.MetaModifier))
        self.hints.inspect()
        label = 0 if self.tool else self.labels.hit_key(pos)
        if label:
            rect, _, _, center, _ = self.labels.labels[label]
            self.press = dict(label=label, start=pos, offset=rect.center()-center, moved=False)
            handle = label[0] if isinstance(label, tuple) else label
            inspection.log_pick(self.editor, "C", handle)
            self.editor.select_constraint(handle, ctrl=ctrl)
            return
        handle = self._pick(pos)
        if handle:
            inspection.log_pick(self.editor, "E", handle)
        if self.editor.dimension is not None:
            self.press = {"dimension": self.editor.dimension}
            return
        self.press = dict(start=pos, handle=handle, moved=False)
        if self.tool:
            xyz, snap = self.hints.track(pos, *self._drawing_point(pos, handle))
            if xyz is None:
                self.editor.message("No visible intersection. Rotate the view or align to the plane.")
                return
            self.editor.clicked(xyz, snap)
            self.hints.advance()
            self.clear_axis()
            return
        if handle in self.scene.points and self.scene.geo.entities[handle]["group"] == 2:
            entity = self.scene.geo.entities[handle]
            wp = entity.get("wrkpl")
            frame = self.scene.geo.frame(wp) if wp else self.drawing_frame
            self.press["frame"] = (self.scene.points[handle], *frame[1:])
            self.press["bound"] = bool(wp)
        self.editor.select(handle, ctrl=ctrl)
        if handle in self.editor.selection:
            self.hints.inspect(pos, handle)

    def _motion(self, pos, finish):
        press = self.press
        if press and "dimension" in press:
            tool = press["dimension"]
            handle = self._pick(pos)
            if finish:
                self.press = None
                if not handle:
                    xy = round(pos.x()*self.scale), self.height - 1 - round(pos.y()*self.scale)
                    if tool.pick_external(pos, self.view.getObjectInfo(xy)):
                        return
                tool.click(pos, handle)
            else:
                tool.hover(pos, handle)
            return
        if press is None:
            if not finish:
                handle = self._pick(pos)
                if self.editor.dimension is not None:
                    self._highlight(handle)
                    self.hints.track(pos, None, None)
                    self.editor.dimension.hover(pos, handle)
                elif self.tool:
                    xyz, snap = self.hints.track(pos, *self._drawing_point(pos, handle))
                    self._highlight(snap)
                    if xyz is not None:
                        self.editor.moved(xyz, snap)
                    else:
                        self.set_preview()
                else:
                    self._highlight(handle)
            return
        if finish:
            self.press = None
        if not press["moved"] and _distance2(pos, press["start"]) < 16:
            return
        press["moved"] = True
        if "label" in press:
            h = press["label"]
            offset = press["offset"] + pos - press["start"]
            self.overrides[h] = offset.x(), offset.y()
            self._label_layout()
            if finish:
                handle, operand = h if isinstance(h, tuple) else (h, None)
                self.editor.obj.Proxy.set_label_offset(handle, self.overrides.pop(h), operand=operand)
                self.editor.refresh()
        elif "frame" in press:
            if press["bound"] and self.axis:
                _check_axis(press["frame"], self.axis)
            xyz = self._position(pos, press["frame"])
            if xyz is None:
                self.hints.inspect()
                self.editor.message("No visible intersection for this drag. Rotate the view.")
                if finish:
                    self.refresh()
                return
            h = press["handle"]
            if finish:
                self.editor.obj.Proxy.move_point(h, xyz)
                self.clear_axis()
                self.editor.clear_trial()
                self.editor.refresh()
            else:
                preview = self.editor.obj.Proxy.preview_move(h, xyz)
                self.editor.clear_trial()
                self.refresh(preview)
            self.hints.inspect(pos, h)

    def eventFilter(self, watched, event):
        if self.scene is None:
            return False
        kind = event.type()
        try:
            # Native ViewProvider::eventCallback posts resetEdit() on release.
            # Consume it even after a canceled tool or a dismissed dialog.
            if kind == _E.KeyRelease and event.key() == _Q.Key_Escape:
                event.accept()
                return True
            if kind in (_E.ShortcutOverride, _E.KeyPress) and self.hints.key(event):
                event.accept()
                return True
            if kind == _E.ShortcutOverride and not event.modifiers() and (
                event.key() == _Q.Key_D or
                (event.key() == _Q.Key_M and self.editor.dimension is not None)
            ):
                event.accept()
                return True
            if kind == _E.ShortcutOverride and event.key() in (
                    _Q.Key_Escape, _Q.Key_Delete, _Q.Key_Backspace, _Q.Key_X, _Q.Key_Y, _Q.Key_Z):
                if not event.modifiers() and (event.key() == _Q.Key_Escape
                                              or self.tool not in ("External", "Project")):
                    event.accept()
                    return True
            if kind == _E.KeyPress:
                return self._key(event)
            if watched is not self.widget:
                return False
            if kind == _E.Paint:
                # Project before FreeCAD renders this frame, including trackpad
                # navigation and animated views that emit no mouse moves.
                self._sync_camera()
                return False
            if kind == _E.Leave:
                self.hints.hide()
            if kind == _E.Resize:
                self.labels.setGeometry(self.widget.rect())
                self.selector.reposition()
                return False
            if self.tool in ("External", "Project"):
                return False
            if kind not in (_E.MouseMove, _E.MouseButtonPress, _E.MouseButtonRelease, _E.MouseButtonDblClick):
                return False
            pos = event.position()
            if self.press is None and workplane.cube_rect(self.widget).contains(pos.toPoint()):
                self.hints.hide()
                return False
            if event.buttons() & (_Q.MiddleButton | _Q.RightButton):
                return False
            if kind == _E.MouseMove:
                self._motion(pos, False)
                return self.press is not None
            if event.button() != _Q.LeftButton:
                return False
            self._sync_camera()
            if kind == _E.MouseButtonDblClick:
                if self.tool:
                    return True
                label = self.labels.hit(pos)
                if label:
                    self.editor.edit_dimension(label)
            elif kind == _E.MouseButtonPress:
                self._on_press(pos, event)
            elif self.press is not None:
                self._motion(pos, True)
            else:
                return self.tool == "Dimension"
            return True
        except Exception as exc:
            if kind == _E.MouseButtonRelease:
                self.overrides.clear()
                self.clear_axis()
                self.editor.refresh()
            self.editor.report_error(exc)
            return True
