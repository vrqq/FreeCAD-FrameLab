"""Screen-sized translation arrows and rotation arcs in the sketch editor."""
from math import atan2, cos, degrees, hypot, sin, tau

import FreeCAD as App
from PySide6 import QtCore, QtGui

from ..transform import Selection

_P = QtCore.QPointF


def _cross(a, b):
    return a.x()*b.y() - a.y()*b.x()


def _length(v):
    return hypot(v.x(), v.y())


class Transform:
    """Hold the initial selection and solve each preview from the saved records."""
    def __init__(self, editor):
        self.editor = editor
        vp = editor.viewport
        view = App.ParamGet("User parameter:BaseApp/Preferences/View")
        self.colors = [QtGui.QColor.fromRgb(view.GetUnsigned(f"Axis{axis}Color", default) >> 8)
                       for axis, default in zip("XYZ", (0xcc3333ff, 0x33cc33ff, 0x3333ccff))]
        self.size = max(.5, view.GetFloat("DraggerScale", .03)/.03)
        self.original = editor.obj.Records
        self.selection = Selection(editor.data, editor.selection,
                                   vp.plane if vp.mode == "In Workplane" else 0)
        self.values = (0.,) * 6
        self.drag = None
        self.preview = None
        self.paths = {}
        self.error = ""

    def update(self, values):
        self.values = tuple(values)
        self.error = ""
        self.preview = None
        try:
            if any(self.values):
                points, normals = self.selection.targets(self.values[:3], self.values[3:])
                self.preview = self.editor.obj.Proxy.preview_geometry(points, normals=normals)
        except (ValueError, ArithmeticError, RuntimeError) as exc:
            self.error = str(exc)
        self.editor.viewport.refresh(self.preview)
        self.editor.panel.sync_transform()

    def confirm(self):
        if self.editor.obj.Records != self.original:
            self.editor.cancel()
            return
        if self.error:
            return
        if any(self.values):
            points, normals = self.selection.targets(self.values[:3], self.values[3:])
            try:
                self.editor.obj.Proxy.edit_geometry(points, normals=normals)
            except (ValueError, ArithmeticError, RuntimeError) as exc:
                self.error = str(exc)
                self.editor.panel.sync_transform()
                return
        self.editor.cancel()
        self.editor.refresh()

    def project(self):
        """Differentiate the camera projection at the pivot in pixels per mm."""
        vp = self.editor.viewport
        self.paths.clear()
        pivot = self.selection.pivot(self.values[:3])
        self.center = vp.project(pivot)
        if self.center is None:
            return
        volume, w, h, scale = vp._label_view
        matrix = volume.getMatrix().getValue()

        def clip(point, weight):
            return [sum(x*row[j] for x, row in zip((*point, weight), matrix)) for j in (0, 1, 3)]

        x, y, z = clip(vp.scene.world(pivot), 1.)
        if abs(z) < 1e-10:
            return
        self.vectors = []
        for axis in self.selection.axes:
            a, b, c = clip(vp.scene.placement.Rotation.multVec(App.Vector(axis)), 0.)
            self.vectors.append(_P(a*z-x*c, y*c-b*z) * (min(w, h)/(2*scale*z*z)))
        length = max(map(_length, self.vectors))
        if length < 1e-10:
            return
        self.end_on = None
        for i, v in enumerate(self.vectors):
            if not (self.selection.bound and i == 2):
                if _length(v) > .08*length:
                    self.paths[i] = [self.center, self.center + v * (82*self.size/_length(v))]
                else:
                    self.end_on = i
            a, b = self.vectors[(i+1)%3], self.vectors[(i+2)%3]
            if abs(_cross(a, b)) > .1*length**2 and (not self.selection.bound or i == 2):
                # SoRotatorGeometry uses a quarter arc with a spherical midpoint.
                self.paths[3+i] = [self.center + (a*cos(t*tau/96) + b*sin(t*tau/96)) * (52*self.size/length)
                                   for t in range(25)]

    def paint(self, painter):
        painter.save()
        for key in sorted(self.paths, reverse=True):
            points = self.paths[key]
            color = QtGui.QColor("#ffcc32") if self.drag and self.drag[0] == key else self.colors[key%3]
            painter.setPen(QtGui.QPen(color, (2. if key < 3 else 4.)*self.size))
            painter.drawPolyline(QtGui.QPolygonF(points))
            painter.setPen(QtCore.Qt.NoPen)
            if key < 3:
                tip = points[-1]
                direction = (tip-self.center)/82
                normal = _P(-direction.y(), direction.x())
                base = tip-direction*16
                shade = QtGui.QLinearGradient(base-normal*5, base+normal*5)
                shade.setColorAt(0, color.darker(140))
                shade.setColorAt(.65, color.lighter(145))
                shade.setColorAt(1, color)
                painter.setBrush(shade)
                painter.drawPolygon(QtGui.QPolygonF([tip, base+normal*5, base-normal*5]))
            else:
                pivot = points[len(points)//2]
                radius = 5.5*self.size
                shade = QtGui.QRadialGradient(pivot-_P(.3, .3)*radius, 1.4*radius)
                shade.setColorAt(0, color.lighter(180))
                shade.setColorAt(.5, color)
                shade.setColorAt(1, color.darker(160))
                painter.setBrush(shade)
                painter.drawEllipse(pivot, radius, radius)
        if self.paths:
            painter.setPen(QtGui.QPen(QtGui.QColor("#152238"), 2))
            painter.setBrush(QtCore.Qt.white if self.end_on is None else self.colors[self.end_on])
            painter.drawEllipse(self.center, 10., 10.)
            if self.end_on is not None:
                painter.setPen(QtCore.Qt.white)
                painter.drawText(QtCore.QRectF(self.center-_P(10, 10), QtCore.QSizeF(20, 20)),
                                 QtCore.Qt.AlignCenter, "UVW"[self.end_on])
        painter.restore()

    def press(self, pos):
        from .interaction import _segment_fraction, _distance2
        hits = [(_distance2(pos, a+(b-a)*_segment_fraction(pos, a, b)), key)
                for key, path in self.paths.items() for a, b in zip(path, path[1:])]
        if not hits:
            return
        if self.end_on is not None and _distance2(pos, self.center) <= 10**2:
            # End-on axes have no projected direction. Use a vertical drag.
            vectors = list(self.vectors)
            vectors[self.end_on] = _P(0, -max(map(_length, vectors)))
            self.drag = self.end_on, pos, self.center, vectors, self.values[self.end_on]
            return
        distance, key = min(hits)
        if distance <= 8**2:
            self.drag = key, pos, self.center, self.vectors, self.values[key]
            self.editor.viewport.labels.update()

    def motion(self, pos, finish):
        if self.drag is None:
            return
        key, start, center, vectors, initial = self.drag
        if key < 3:
            v = vectors[key]
            delta = _P.dotProduct(pos-start, v) / _P.dotProduct(v, v)
        else:
            a, b = vectors[(key+1)%3], vectors[(key+2)%3]
            def angle(point):
                return atan2(_cross(a, point-center), _cross(point-center, b))
            delta = (degrees(angle(pos)-angle(start))+180) % 360 - 180
            self.drag = key, pos, center, vectors, initial+delta
        if finish:
            self.drag = None
        values = list(self.values)
        values[key] = initial+delta
        self.update(values)
