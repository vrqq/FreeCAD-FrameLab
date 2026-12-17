"""Geometry and transform controls in the Properties task box."""
import FreeCADGui as Gui
from PySide6 import QtCore, QtGui, QtWidgets as W

from .. import slvs, transform
from ..i18n import tr
from .constraints import _quantity


def _length_spin():
    spin = Gui.UiLoader().createWidget("Gui::PrefQuantitySpinBox")
    spin.setProperty("unit", "mm")
    spin.setProperty("minimum", -1e9)
    spin.setProperty("maximum", 1e9)
    spin.setProperty("autoAdjustWidth", False)
    spin.setButtonSymbols(W.QAbstractSpinBox.NoButtons)
    spin.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
    spin.setMinimumWidth(48)
    return spin


class _CanceledFormula(Exception):
    """Roll back a provisional coordinate dimension when its dialog is canceled."""


def _formula_dialog(field, obj, name):
    # QuantitySpinBox opens FreeCAD's DlgExpressionInput on '='. Use a fresh
    # binding so switching endpoints can never edit a previous point's property.
    host = _length_spin()
    host.setParent(field)
    try:
        host.setGeometry(field.rect())
        host.setProperty("rawValue", field.value())
        host.setProperty("binding", f"{obj.Document.Name}#{obj.Name}.{name}")
        if not host.property("binding"):
            raise ValueError(tr("Cannot bind the coordinate expression."))
        W.QApplication.sendEvent(host, QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Equal, QtCore.Qt.NoModifier, "="))
        dialog = host.findChild(W.QDialog)
        if dialog is None:
            raise ValueError(tr("Cannot open the expression editor."))
        # FreeCAD applies/discards the expression from the dialog's finished
        # signal. Keep the whole operation inside the sketch's undo transaction.
        dialog.exec()
    finally:
        host.setParent(None)
        host.deleteLater()


class _Length(W.QWidget):
    def __init__(self, owner, index):
        super().__init__()
        self.owner, self.index = owner, index
        layout = W.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.spin = _length_spin()
        layout.addWidget(self.spin)
        self.setFocusProxy(self.spin)
        self.entry = self.spin.findChild(W.QLineEdit)
        self.fx = self.entry.addAction(Gui.getIcon("bound-expression-unset"), W.QLineEdit.TrailingPosition)
        self.fx.triggered.connect(self.formula)
        self.spin.installEventFilter(self)
        self.entry.installEventFilter(self)

    def configure(self, value, expression, coordinate):
        self.spin.setReadOnly(bool(expression))
        self.fx.setVisible(coordinate)
        self.fx.setToolTip(expression or tr("Expression"))
        self.fx.setIcon(Gui.getIcon("bound-expression" if expression else "bound-expression-unset"))
        self.setValue(value)
        self.original = value, self.entry.text()

    def setValue(self, value):
        self.spin.setProperty("rawValue", value)

    def value(self):
        value, text = self.original
        if self.entry.text() == text:
            return value
        return _quantity(slvs.SLVS_C_PROJ_PT_DISTANCE, self.entry.text())

    def formula(self):
        self.owner.panel.run(lambda: self.owner.formula(self.index))

    def eventFilter(self, watched, event):
        if event.type() in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress):
            key = event.key()
            if key in (QtCore.Qt.Key_Enter, QtCore.Qt.Key_Return, QtCore.Qt.Key_Escape) or (
                    key == QtCore.Qt.Key_Equal and self.fx.isVisible()):
                event.accept()
                if event.type() == QtCore.QEvent.KeyPress and not event.isAutoRepeat():
                    if key == QtCore.Qt.Key_Equal:
                        self.formula()
                    elif key == QtCore.Qt.Key_Escape:
                        self.owner.cancel()
                    else:
                        self.owner.submit()
                return True
        return super().eventFilter(watched, event)


class _Number(W.QDoubleSpinBox):
    submitted = QtCore.Signal()
    canceled = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.setDecimals(9)
        self.setRange(-1e9, 1e9)
        self.setButtonSymbols(W.QAbstractSpinBox.NoButtons)
        self.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
        self.setMinimumWidth(48)

    def textFromValue(self, value):
        return super().textFromValue(value).rstrip("0").rstrip(self.locale().decimalPoint())

    def event(self, event):
        if event.type() in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress,
                            QtCore.QEvent.KeyRelease) and event.key() in (
                QtCore.Qt.Key_Enter, QtCore.Qt.Key_Return, QtCore.Qt.Key_Escape):
            event.accept()
            if event.type() == QtCore.QEvent.KeyPress and not event.isAutoRepeat():
                if event.key() == QtCore.Qt.Key_Escape:
                    self.canceled.emit()
                else:
                    self.interpretText()
                    self.submitted.emit()
            return True
        return super().event(event)


class Properties(W.QGroupBox):
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.editor = panel.editor
        self.grid = W.QGridLayout(self)
        self.grid.setContentsMargins(6, 6, 6, 6)
        self.headings = [W.QLabel() for _ in range(3)]
        for i, label in enumerate(self.headings, 1):
            self.grid.addWidget(label, 0, i)
            self.grid.setColumnStretch(i, 1)
        self.rows, self.numbers, self.lengths = [], [], []
        for row in range(4):
            label = W.QLabel()
            self.rows.append(label)
            self.grid.addWidget(label, row+1, 0)
            for col in range(3):
                if row < 2:
                    field = _Number()
                    field.submitted.connect(self.submit)
                    field.canceled.connect(self.cancel)
                    field.valueChanged.connect(self.changed)
                    self.numbers.append(field)
                    self.grid.addWidget(field, row+1, col+1)
                length = _Length(self, len(self.lengths))
                self.lengths.append(length)
                self.grid.addWidget(length, row+1, col+1)
        self.error = W.QLabel()
        self.error.setWordWrap(True)
        self.error.setTextFormat(QtCore.Qt.PlainText)
        self.grid.addWidget(self.error, 5, 0, 1, 4)
        self.buttons = W.QDialogButtonBox()
        self.buttons.accepted.connect(self.submit)
        self.buttons.rejected.connect(self.cancel)
        self.buttons.clicked.connect(self._clicked)
        self.grid.addWidget(self.buttons, 6, 0, 1, 4)
        self.hide()

    def _clicked(self, button):
        if self.buttons.buttonRole(button) == W.QDialogButtonBox.ApplyRole:
            self.submit()

    def _layout(self, axes, labels, values, enabled):
        for label, axis in zip(self.headings, axes):
            label.setText(axis)
        for i, row in enumerate(self.rows):
            row.setVisible(i < len(labels))
            if i < len(labels):
                row.setText(labels[i])
        self.fields = self.numbers if self.editor.transform else self.lengths
        for field in self.lengths if self.editor.transform else self.numbers:
            field.hide()
        for i, field in enumerate(self.fields):
            field.setVisible(i < len(values))
            if i < len(values):
                field.setEnabled(enabled[i])
                if self.editor.transform:
                    with QtCore.QSignalBlocker(field):
                        field.setValue(values[i])
                else:
                    field.configure(values[i], self.expressions.get(i), i < len(self.points)*3)
        self.buttons.setStandardButtons(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel
                                        if self.editor.transform else W.QDialogButtonBox.Apply)
        for button in self.buttons.buttons():
            button.setAutoDefault(False)
        self.error.hide()
        self.show()

    def sync(self):
        e = self.editor
        if e.transform:
            self.setTitle(tr("Transform"))
            flags = [True]*6
            if e.transform.selection.bound:
                flags[2:5] = [False]*3
            self._layout("UVW", [tr("Move (mm)"), tr("Rotate (°)")], e.transform.values, flags)
            self.sync_transform()
            return
        self.hide()
        if e.tool or len(e.selection) != 1 or e.selected_constraints:
            return
        geo = e.viewport.scene.geo
        h = e.selection[0]
        entity = geo.entities.get(h)
        if not entity:
            return
        self.points = transform.control_points(entity)
        if entity["group"] != 2 or not self.points:
            return
        self.setTitle("")
        self.drivers, self.expressions = {}, {}
        data = e.viewport.data
        formulas = dict(e.obj.ExpressionEngine)
        axes = {data["axes"][a]: i for i, a in enumerate("XYZ")}
        for c in data["constraints"]:
            if (c["type"] == slvs.SLVS_C_PROJ_PT_DISTANCE and c["ptA"] == data["origin"]
                    and c["ptB"] in self.points and c["entityA"] in axes and not c.get("wrkpl")):
                i = 3*self.points.index(c["ptB"]) + axes[c["entityA"]]
                self.drivers[i] = c["h"]
                self.expressions[i] = formulas.get(data["dimensions"].get(str(c["h"])))
        self.radius = entity.get("distance") if entity["type"] == slvs.SLVS_E_CIRCLE else None
        labels, values, flags = [], [], []
        for p in self.points:
            labels.append(f"E{p}")
            values.extend(geo.point(p))
            plane = geo.entities[p]["wrkpl"]
            if plane:
                _, u, v = geo.frame(plane)
                flags.extend(abs(a)+abs(b) > 1e-10 for a, b in zip(u, v))
            else:
                flags.extend([True]*3)
        if self.radius:
            labels.append(tr("Radius"))
            values.append(geo.params[geo.entities[self.radius]["param"][0]])
            flags.append(True)
        self.original = values
        self._layout("XYZ", labels, values, flags)

    def formula(self, index):
        obj = self.editor.obj
        proxy = obj.Proxy
        point = self.points[index//3]
        axis = "XYZ"[index%3]
        h = self.drivers.get(index)
        try:
            with proxy.batch("Edit coordinate expression"):
                data = proxy.data()
                if h is None:
                    h = proxy.add_constraint(slvs.SLVS_C_PROJ_PT_DISTANCE, ptA=data["origin"],
                                             ptB=point, entityA=data["axes"][axis],
                                             valA=self.original[index])
                name = proxy.expose_dimension(h, f"Point{point}{axis}")
                before = dict(obj.ExpressionEngine).get(name)
                _formula_dialog(self.fields[index], obj, name)
                after = dict(obj.ExpressionEngine).get(name)
                if before == after:
                    if str(h) not in data["dimensions"]:
                        obj.removeProperty(name)
                    raise _CanceledFormula
                if not after and name == f"Point{point}{axis}":
                    proxy.delete(constraints=[h])
        except _CanceledFormula:
            return
        self.editor.refresh()

    def sync_transform(self):
        tool = self.editor.transform
        for field, value in zip(self.fields, tool.values):
            if abs(field.value()-value) > 1e-9:
                with QtCore.QSignalBlocker(field):
                    field.setValue(value)
        self.error.setText(tr(tool.error))
        self.error.setVisible(bool(tool.error))
        self.buttons.button(W.QDialogButtonBox.Ok).setEnabled(not tool.error)

    def changed(self):
        if self.editor.transform:
            self.editor.transform.update([field.value() for field in self.fields[:6]])

    def cancel(self):
        if self.editor.transform:
            self.editor.cancel()
        else:
            self.sync()

    def submit(self):
        if self.editor.transform:
            self.editor.transform.confirm()
            return
        if self.isHidden():
            return
        def apply():
            values = [field.value() if abs(field.value()-old) > 1e-9 else old
                      for field, old in zip(self.fields, self.original)]
            points = {p: values[i:i+3] for i, p in zip(range(0, len(values), 3), self.points)
                      if values[i:i+3] != self.original[i:i+3]}
            radii = {self.radius: values[-1]} if self.radius and values[-1] != self.original[-1] else {}
            if points or radii:
                proxy = self.editor.obj.Proxy
                with proxy.batch("Edit geometry"):
                    for i, h in self.drivers.items():
                        if values[i] != self.original[i]:
                            proxy.edit_constraint(h, valA=values[i])
                    proxy.edit_geometry(points, radii=radii)
                self.editor.refresh()
        self.panel.run(apply)
