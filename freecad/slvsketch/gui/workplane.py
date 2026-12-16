"""Drawing frame selector anchored below the navigation cube of the edited view."""

import FreeCAD as App
from PySide6 import QtCore, QtWidgets

from .. import shape, slvs
from ..i18n import tr


def cube_rect(widget):
    """Return the navigation corner in logical pixels, including the preference offset."""
    if not App.ParamGet("User parameter:BaseApp/Preferences/View").GetBool("ShowNaviCube", True):
        return QtCore.QRect()
    prefs = App.ParamGet("User parameter:BaseApp/Preferences/NaviCube")
    corner = prefs.GetInt("CornerNaviCube", 1)
    size = prefs.GetInt("CubeSize", 132)
    dpr = widget.devicePixelRatioF()
    # Match NaviCubeImplementation::handleResize, which offsets each corner inward.
    dx = round(size * .05 + prefs.GetInt("OffsetX", 0) / dpr)
    dy = round(size * .05 + prefs.GetInt("OffsetY", 0) / dpr)
    x = widget.width() - size - dx if corner % 2 else dx
    y = widget.height() - size - dy if corner >= 2 else dy
    return QtCore.QRect(x, y, size, size)


class Selector(QtWidgets.QFrame):
    def __init__(self, viewport):
        super().__init__(viewport.widget)
        self.viewport = viewport
        self.setObjectName("SlvSketchWorkplane")
        self.setAutoFillBackground(True)
        self.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(6, 5, 6, 5)
        layout.setSpacing(3)
        self.mode = QtWidgets.QComboBox()
        for mode in ("Free 3D", "In Workplane"):
            self.mode.addItem(tr(mode), mode)
        self.mode.activated.connect(self.change_mode)
        self.plane = QtWidgets.QComboBox()
        self.plane.activated.connect(self.change_plane)
        self.origin = QtWidgets.QLabel()
        self.origin.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.align = QtWidgets.QPushButton()
        self.align.clicked.connect(viewport.align_view)
        for widget in (self.mode, self.plane, self.origin, self.align):
            widget.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
            layout.addWidget(widget)
        self.setMaximumWidth(205)
        self.retranslate()

    def retranslate(self):
        for i in range(self.mode.count()):
            self.mode.setItemText(i, tr(self.mode.itemData(i)))
        self.mode.setToolTip(tr("Free 3D uses this plane for the first position only. In Workplane binds new points to it."))
        self.plane.setToolTip(tr("Select a drawing plane or create one using the current selection"))
        self.align.setText(tr("Align view"))
        self.plane.setProperty("options", None)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.LanguageChange and hasattr(self, "align"):
            self.retranslate()
            self.sync(self.viewport.editor.data)

    def reposition(self):
        parent = self.parentWidget()
        self.adjustSize()
        x = max(0, parent.width() - self.width() - 9)
        cube = cube_rect(parent)
        y = 9
        if cube.intersects(QtCore.QRect(x, y, self.width(), self.height())):
            y = cube.bottom() + 10
            if y + self.height() > parent.height():
                x, y = max(0, cube.left() - self.width() - 9), 9
        self.move(x, y)

    def sync(self, data):
        viewport = self.viewport
        self.mode.setCurrentIndex(self.mode.findData(viewport.mode))
        planes = {h: name for name, h in data["planes"].items()}
        for entity in data["entities"]:
            if entity["type"] == slvs.SLVS_E_WORKPLANE:
                h = entity["h"]
                planes.setdefault(h, tr("Plane {0}", h))
        if self.plane.property("options") != list(planes):
            self.plane.clear()
            for handle, name in planes.items():
                self.plane.addItem(name, handle)
            self.plane.insertSeparator(self.plane.count())
            for name in ("XY", "XZ", "YZ"):
                self.plane.addItem(tr("Point + {0}", name), name)
            self.plane.addItem(tr("Point + two lines"), "lines")
            self.plane.addItem(tr("Point + normal"), "normal")
            self.plane.setProperty("options", list(planes))
        self.plane.setCurrentIndex(self.plane.findData(viewport.plane))
        o = ", ".join(f"{v:.4g}" for v in viewport.drawing_frame[0])
        self.origin.setText(f"({o})" + (f"  ·  {viewport.axis}" if viewport.axis else ""))
        self.reposition()

    def change_mode(self, index):
        self.viewport.set_mode(self.mode.itemData(index))

    def change_plane(self, index):
        viewport = self.viewport
        editor = viewport.editor
        choice = self.plane.itemData(index)
        try:
            if isinstance(choice, int):
                viewport.set_plane(choice)
                return
            data = editor.data
            geo = shape.index(data)
            selected = [geo.entities[h] for h in editor.selection]
            points = [e for e in selected if e["type"] in (slvs.SLVS_E_POINT_IN_2D, slvs.SLVS_E_POINT_IN_3D)]
            lines = [e for e in selected if e["type"] == slvs.SLVS_E_LINE_SEGMENT]
            if len(points) != 1:
                raise ValueError("Select a single point for the plane origin")
            origin = points[0]["h"]
            if choice == "lines":
                if len(lines) != 2 or len(selected) != 3:
                    raise ValueError("Select a point and two nonparallel lines")
                u, v = (line["h"] for line in lines)
            elif choice == "normal":
                normals = [e for e in selected if e["type"] in (slvs.SLVS_E_NORMAL_IN_2D, slvs.SLVS_E_NORMAL_IN_3D)]
                if len(normals) + len(lines) != 1 or len(selected) != 2:
                    raise ValueError("Select a point and a normal or a line")
                u, v = (normals or lines)[0]["h"], None
            else:
                if len(selected) != 1:
                    raise ValueError("Select just the origin point for this plane")
                u, v = data["planes"][choice], None
            h = editor.obj.Proxy.add_workplane(origin, u, v)
            editor.refresh()
            viewport.set_plane(h)
        except (KeyError, ValueError, RuntimeError) as exc:
            editor.report_error(exc)
            self.sync(editor.data)
