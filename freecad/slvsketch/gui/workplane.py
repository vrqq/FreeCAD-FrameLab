"""Drawing frame selector anchored below the navigation cube of the edited view."""

import FreeCAD as App
from PySide6 import QtCore, QtWidgets

from .. import records, shape, slvs
from ..i18n import tr


def plane_names(data):
    """Presentation only. Solver handles and principal-plane keys stay stable."""
    aliases = data.get("principal_names", {})
    names = {h: aliases.get(key, key) for key, h in data["planes"].items()}
    items = {item["h"]: item for item in data["items"]}
    for entity in data["entities"]:
        if entity["type"] != slvs.SLVS_E_WORKPLANE or entity["h"] in names:
            continue
        h = entity["h"]
        item = items.get(h, {})
        mode = item.get("plane_inputs", {}).get("orientation")
        default = mode if isinstance(mode, str) and mode in data["planes"] else tr("Plane")
        names[h] = item.get("plane_name", default)
    return names


def _normal(frame):
    _, u, v = frame
    return tuple(App.Vector(u).cross(App.Vector(v)))


class _Component(QtWidgets.QDoubleSpinBox):
    def textFromValue(self, value):
        text = super().textFromValue(value)
        return text.rstrip("0").rstrip(self.locale().decimalPoint())


class TemporaryPlane(QtWidgets.QDialog):
    """A private drawing frame. Never allocate a solver entity for it."""
    def __init__(self, parent, data, frame):
        super().__init__(parent)
        self.setWindowTitle(tr("Temporary plane"))
        self.setMinimumWidth(530)
        self.data = data
        layout = QtWidgets.QVBoxLayout(self)
        origin = QtWidgets.QHBoxLayout()
        origin.setSpacing(8)
        layout.addLayout(origin)
        origin.addWidget(QtWidgets.QLabel(tr("Origin")))
        self.origin = []
        for axis, value in zip("XYZ", frame[0]):
            field = self._number(value, axis + "  ", " mm")
            self.origin.append(field)
            origin.addWidget(field, 1)
        box = QtWidgets.QGroupBox(tr("Normal vector"))
        layout.addWidget(box)
        grid = QtWidgets.QGridLayout(box)
        self.custom = QtWidgets.QRadioButton(tr("Custom"))
        grid.addWidget(self.custom, 0, 0)
        self.normal, self.presets = [], {}
        geo = shape.index(data)
        self.custom.setChecked(True)
        for i, (axis, value, name) in enumerate(zip("XYZ", _normal(frame), ("XY", "XZ", "YZ"))):
            field = self._number(value, axis + "  ")
            self.normal.append(field)
            grid.addWidget(field, i, 1)
            option = self.presets[name] = QtWidgets.QRadioButton(name)
            grid.addWidget(option, i, 2)
            if geo.frame(data["planes"][name])[1:] == frame[1:]:
                option.setChecked(True)
        self.custom_vector = _normal(frame)
        self.custom.toggled.connect(self._orientation_changed)
        for option in self.presets.values():
            option.toggled.connect(self._orientation_changed)
        self._orientation_changed(True)
        self.error = QtWidgets.QLabel()
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @staticmethod
    def _number(value, prefix, suffix=""):
        field = _Component()
        field.setDecimals(9)
        field.setRange(-1e9, 1e9)
        field.setPrefix(prefix)
        field.setSuffix(suffix)
        field.setButtonSymbols(QtWidgets.QAbstractSpinBox.NoButtons)
        field.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        field.setMinimumWidth(118)
        field.setValue(value)
        return field

    def _orientation_changed(self, checked):
        if not checked:
            if self.sender() is self.custom:
                self.custom_vector = tuple(field.value() for field in self.normal)
            return
        values = self.custom_vector
        for name, option in self.presets.items():
            if option.isChecked():
                values = _normal(shape.frame(self.data, self.data["planes"][name]))
        for field, value in zip(self.normal, values):
            field.setEnabled(self.custom.isChecked())
            field.setValue(value)

    def accept(self):
        origin = tuple(field.value() for field in self.origin)
        orientation = next((name for name, option in self.presets.items() if option.isChecked()),
                           tuple(field.value() for field in self.normal))
        if self.custom.isChecked() and not any(orientation):
            self.error.setText(tr("Enter a nonzero normal vector."))
            self.error.show()
            return
        try:
            self.frame = records.drawing_frame(self.data, origin, orientation)
        except ValueError as exc:
            self.error.setText(tr(str(exc)))
            self.error.show()
            return
        super().accept()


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
        self.origin.setTextFormat(QtCore.Qt.PlainText)
        self.origin.installEventFilter(self)
        self.align = QtWidgets.QPushButton()
        self.align.clicked.connect(viewport.align_view)
        for widget in (self.mode, self.plane, self.origin, self.align):
            widget.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
            layout.addWidget(widget)
        self.setMaximumWidth(300)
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
        planes = plane_names(data)
        options = [viewport.mode, *(f"{h}:{name}" for h, name in planes.items())]
        if self.plane.property("options") != options:
            self.plane.clear()
            for handle, name in planes.items():
                self.plane.addItem(f"{name} (E{handle})", handle)
            self.plane.insertSeparator(self.plane.count())
            if viewport.mode == "Free 3D":
                self.plane.addItem(tr("Temporary..."), "temporary")
            self.plane.addItem(tr("New Plane..."), "new")
            self.plane.setProperty("options", options)
        self.plane.setCurrentIndex(self.plane.findData("temporary" if viewport.temporary else viewport.plane))

        def coords(vector):
            return ", ".join(format(0. if abs(x) < 1e-10 else x, ".5g") for x in vector)

        frame = viewport.drawing_frame
        self.origin.setText(f"{tr('Origin')} ({coords(frame[0])})\n{tr('Normal')} ({coords(_normal(frame))})")
        self.origin.setToolTip(tr("Double-click to edit the temporary plane.") if viewport.temporary else "")
        self.origin.setCursor(QtCore.Qt.PointingHandCursor if viewport.temporary else QtCore.Qt.ArrowCursor)
        self.align.setText(tr("Align view") + (f"  ·  {viewport.axis}" if viewport.axis else ""))
        self.reposition()

    def eventFilter(self, watched, event):
        if (watched is self.origin and event.type() == QtCore.QEvent.MouseButtonDblClick
                and event.button() == QtCore.Qt.LeftButton and self.viewport.temporary):
            self.edit_temporary()
            return True
        return super().eventFilter(watched, event)

    def edit_temporary(self):
        vp = self.viewport
        if vp.mode != "Free 3D":
            return
        data = vp.editor.data
        frame = vp.temporary or vp.drawing_frame
        if not vp.temporary and len(vp.editor.selection) == 1:
            h = vp.editor.selection[0]
            geo = shape.index(data)
            if geo.entities[h]["type"] in (slvs.SLVS_E_POINT_IN_2D, slvs.SLVS_E_POINT_IN_3D):
                frame = (geo.point(h), *frame[1:])
        dialog = TemporaryPlane(self, data, frame)
        try:
            if dialog.exec():
                vp.set_temporary(dialog.frame)
                vp.editor.select(0)
        finally:
            dialog.deleteLater()
            self.sync(vp.editor.data)

    def change_mode(self, index):
        self.viewport.set_mode(self.mode.itemData(index))

    def change_plane(self, index):
        vp = self.viewport
        choice = self.plane.itemData(index)
        if choice == "temporary":
            self.edit_temporary()
        elif choice == "new":
            self.sync(vp.editor.data)
            vp.editor.panel.run(vp.editor.panel.new_plane)
        elif isinstance(choice, int):
            vp.set_plane(choice)
            vp.editor.select(0)


class PlaneFields(QtWidgets.QGroupBox):
    """Create saved planes or edit the selected plane in Properties."""
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        grid = QtWidgets.QGridLayout(self)
        grid.setContentsMargins(6, 6, 6, 6)
        self.name_label = QtWidgets.QLabel()
        self.name = QtWidgets.QLineEdit()
        self.name.setObjectName("SlvSketchPlaneName")
        self.name.returnPressed.connect(self.apply)
        grid.addWidget(self.name_label, 0, 0)
        grid.addWidget(self.name, 0, 1, 1, 3)
        self.method = QtWidgets.QComboBox()
        self.method.currentIndexChanged.connect(self._method_changed)
        grid.addWidget(self.method, 1, 0, 1, 4)
        self.reference = QtWidgets.QLabel()
        self.reference.setWordWrap(True)
        grid.addWidget(self.reference, 2, 0, 1, 4)
        self.position, self.normal = [], []
        self.position_label = QtWidgets.QLabel()
        self.normal_label = QtWidgets.QLabel()
        grid.addWidget(self.position_label, 4, 0)
        grid.addWidget(self.normal_label, 5, 0)
        for col, axis in enumerate("XYZ", 1):
            grid.addWidget(QtWidgets.QLabel(axis), 3, col)
            for row, fields in ((4, self.position), (5, self.normal)):
                field = QtWidgets.QLineEdit()
                field.setMinimumWidth(42)
                field.returnPressed.connect(self.apply)
                grid.addWidget(field, row, col)
                fields.append(field)
        self.note = QtWidgets.QLabel()
        self.note.setWordWrap(True)
        grid.addWidget(self.note, 6, 0, 1, 4)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Apply | QtWidgets.QDialogButtonBox.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.Apply).clicked.connect(self.apply)
        buttons.rejected.connect(self.hide)
        grid.addWidget(buttons, 7, 0, 1, 4)
        self.geometry_fields = [grid.itemAtPosition(3, i).widget() for i in range(1, 4)]
        self.geometry_fields.extend([self.method, self.reference, self.position_label, self.normal_label,
                                     self.note, *self.position, *self.normal])
        self.hide()

    def _method_changed(self):
        mode = self.method.currentData()
        self.name.setPlaceholderText(mode if mode in ("XY", "XZ", "YZ") else tr("Plane"))
        for widget in (self.normal_label, *self.normal):
            widget.setVisible(self.method.currentData() == "normal")

    def load(self, handle=None):
        e = self.panel.editor
        vp = e.viewport
        data = e.data
        geo = shape.index(data)
        self.handle = handle
        self.principal = handle in data["planes"].values()
        self.directions = []
        self.name_label.setText(tr("Name"))
        self.setTitle(tr("Workplane") + (f" E{handle}" if handle else ""))
        for field in self.geometry_fields:
            field.setVisible(not self.principal)
        if self.principal:
            key = next(key for key, h in data["planes"].items() if h == handle)
            self.name.setText(plane_names(data)[handle])
            self.name.setPlaceholderText(key)
            self.show()
            return
        self.name.clear()
        self.points = []
        base, u, v = geo.frame(handle) if handle else vp.drawing_frame
        normal = tuple(App.Vector(u).cross(App.Vector(v)))
        orientation = next((name for name, h in data["planes"].items()
                            if geo.frame(h)[1:] == (u, v)), normal)
        position = [format(x, ".15g") for x in base]
        if handle:
            item = next(i for i in data["items"] if i["h"] == handle)
            self.name.setText(item.get("plane_name", ""))
            spec = item.get("plane_inputs")
            if spec:
                self.points = spec["points"]
                orientation = spec["orientation"]
                expressions = dict(e.obj.ExpressionEngine)
                position = ["="+expressions[n] if n in expressions else format(getattr(e.obj, n).Value, ".15g")
                            for n in spec["properties"]]
            else:
                orientation = "Existing"
                origin = item.get("support", {}).get("origin")
                if isinstance(origin, int):
                    self.points = [origin]
                    position = ["0"]*3
        else:
            self.points = [h for h in e.selection if geo.entities[h]["type"] in
                           (slvs.SLVS_E_POINT_IN_2D, slvs.SLVS_E_POINT_IN_3D)]
            if len(self.points) not in (0, 1, 3):
                raise ValueError(tr("Select one origin point or three plane points."))
            if self.points:
                position = ["0"]*3
            if len(self.points) == 1:
                directions = [h for h in e.selection if h not in self.points]
                kinds = [geo.entities[h]["type"] for h in directions]
                if (kinds == [slvs.SLVS_E_LINE_SEGMENT]*2 or
                        len(kinds) == 1 and kinds[0] in (slvs.SLVS_E_LINE_SEGMENT,
                                                       slvs.SLVS_E_NORMAL_IN_2D, slvs.SLVS_E_NORMAL_IN_3D)):
                    self.directions = directions
        self.method.clear()
        if len(self.points) == 3:
            self.method.addItem(tr("Three points"), "points")
        elif self.directions:
            self.method.addItem(tr("Point + two lines" if len(self.directions) == 2 else "Point + normal"),
                                "directions")
        else:
            if orientation == "Existing":
                self.method.addItem(tr("Keep orientation"), "Existing")
            for name in ("XY", "XZ", "YZ"):
                self.method.addItem(name, name)
            self.method.addItem(tr("Normal"), "normal")
            self.method.setCurrentIndex(self.method.findData(orientation if isinstance(orientation, str) else "normal"))
        self.reference.setText(" → ".join(f"E{p}" for p in self.points + self.directions))
        self.reference.setVisible(bool(self.points))
        self.position_label.setText(tr("Offset") if self.points else tr("Origin"))
        self.normal_label.setText(tr("Normal"))
        if not isinstance(orientation, str):
            normal = orientation
        for field, value in zip(self.position, position):
            field.setText(value)
            field.setToolTip(value)
        for field, value in zip(self.normal, normal):
            field.setText(format(value, ".15g"))
        self.note.setText(tr("Enter mm or a FreeCAD expression, e.g. =VarSet.Height"))
        self._method_changed()
        self.show()

    def apply(self):
        self.panel.run(self._apply)

    def _apply(self):
        editor = self.panel.editor
        vp = editor.viewport
        proxy = editor.obj.Proxy
        name = self.name.text()
        h = self.handle
        if self.principal:
            proxy.rename_principal_plane(h, name)
        else:
            orientation = self.method.currentData()
            if orientation == "normal":
                orientation = tuple(float(field.text().strip()) for field in self.normal)
            position = [field.text().strip() for field in self.position]
            with proxy.batch("Define workplane"):
                if self.directions:
                    h = proxy.add_workplane(self.points[0], *self.directions)
                    orientation = "Existing"
                h = proxy.define_workplane(position, orientation, points=self.points, handle=h, name=name)
        editor.refresh()
        vp.set_plane(h)
        editor.select(h)
