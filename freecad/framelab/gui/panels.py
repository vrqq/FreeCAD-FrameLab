"""Small task panels using exactly the same API as macros."""

import json

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtGui as QtWidgets

from ..core import create_body, create_profil, rectangle_profil, add_miter, update_feature
from .vendor_browser import ProfilSelector
from ..core.vendor import asset_is_used
from ..core.transaction import finish_transaction


def number(value=0, minimum=-1e6):
    widget = QtWidgets.QDoubleSpinBox()
    widget.setRange(minimum, 1e6)
    widget.setDecimals(6)
    widget.setValue(value)
    return widget


def vector_fields(layout, label, value):
    widget = QtWidgets.QWidget()
    row = QtWidgets.QFormLayout(widget)
    row.setContentsMargins(0, 0, 0, 0)
    fields = [number(v) for v in (value.x, value.y, value.z)]
    for axis, field in zip("XYZ", fields):
        row.addRow(axis, field)
    layout.addRow(label, widget)
    return fields


def read_vector(fields):
    return App.Vector(*(field.value() for field in fields))


class Panel:
    def __init__(self, title):
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle(title)
        self.layout = QtWidgets.QFormLayout(self.form)
        self.layout.setRowWrapPolicy(QtWidgets.QFormLayout.WrapAllRows)
        self.layout.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)

    def getStandardButtons(self):
        buttons = QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        return int(getattr(buttons, "value", buttons))

    def reject(self):
        Gui.Control.closeDialog()
        return True


class CreateBodyPanel(Panel):
    def __init__(self, path, parent=None):
        super().__init__("FrameLab — 从 Line 创建型材")
        self.path, self.parent = path, parent
        self.doc = path[0].Document
        self.layout.addRow("路径", QtWidgets.QLabel(path[0].Label + " " + ", ".join(path[1])))
        self.profil = QtWidgets.QComboBox()
        self.choices = [("rectangle", None)]
        self.profil.addItem("自定义矩形 / 方管")
        for obj in self.doc.Objects:
            if ("ReferenceListed" in obj.PropertiesList and not obj.ReferenceListed
                    and not asset_is_used(obj)):
                continue
            if "AlignmentPoints" in obj.PropertiesList and "MaterialCategory" in obj.PropertiesList:
                self.choices.append(("profil", obj))
                self.profil.addItem(obj.Label)
            elif obj.TypeId == "Sketcher::SketchObject" and obj != path[0]:
                self.choices.append(("sketch", obj))
                self.profil.addItem("Sketch: " + obj.Label)
        self.choices.append(("vendor", None))
        self.profil.addItem("VendorReference / 资产库…")
        self.layout.addRow("截面", self.profil)
        self.vendor_selector = ProfilSelector(self.doc)
        self.layout.addRow(self.vendor_selector)
        self.vendor_selector.hide()
        self.width, self.height, self.wall = number(20, 0.001), number(20, 0.001), number(0, 0)
        for label, widget in (("宽度 (mm)", self.width), ("高度 (mm)", self.height),
                              ("壁厚 (mm，0 为实心)", self.wall)):
            self.layout.addRow(label, widget)
        self.profil.currentIndexChanged.connect(self._selection_changed)
        self.layout.addRow(self.message)
        self.doc.openTransaction("Create profile Body")

    def _selection_changed(self, index):
        self.vendor_selector.setVisible(self.choices[index][0] == "vendor")
        for widget in (self.width, self.height, self.wall):
            widget.setEnabled(index == 0)

    def accept(self):
        try:
            kind, value = self.choices[self.profil.currentIndex()]
            if kind == "rectangle":
                profil = rectangle_profil(self.doc, self.width.value(), self.height.value(), wall=self.wall.value())
            elif kind == "vendor":
                profil = self.vendor_selector.resolve()
            elif kind == "sketch":
                profil = create_profil(self.doc, value)
            else:
                profil = value
            alignment = next(iter(json.loads(profil.AlignmentPoints)))
            body = create_body(self.path, profil, parent=self.parent, alignment_id=alignment)
            if body.Tip.ErrorMsg:
                raise ValueError(body.Tip.ErrorMsg)
            finish_transaction(self.doc)
            Gui.Selection.clearSelection()
            Gui.Selection.addSelection(body)
            Gui.Control.closeDialog()
            return True
        except Exception as error:
            finish_transaction(self.doc, abort=True)
            self.doc.recompute()
            self.vendor_selector.refresh()
            self.doc.openTransaction("Create profile Body")
            self.message.setText(str(error))
            return False

    def reject(self):
        finish_transaction(self.doc, abort=True)
        self.doc.recompute()
        return super().reject()


class EditPanel(Panel):
    def __init__(self, obj, *, new_miter=False):
        super().__init__("FrameLab — " + ("Miter" if new_miter else obj.FeatureType))
        self.doc = obj.Document
        self.doc.openTransaction("Add Miter" if new_miter else "Edit " + obj.Label)
        try:
            self.obj = add_miter(obj) if new_miter else obj
            obj = self.obj
            if obj.FeatureType == "Miter":
                self.side = QtWidgets.QComboBox()
                self.side.addItems(["Start", "End"])
                self.side.setCurrentIndex(0 if obj.Side == "Start" else 1)
                self.extension = QtWidgets.QLineEdit()
                expression = dict(obj.ExpressionEngine).get("Extension")
                self.extension.setText("=" + expression if expression else str(obj.Extension))
                self.extension.setToolTip("输入长度（例如 -5 mm），或以 = 开头的 FreeCAD 表达式")
                self.layout.addRow("端点", self.side)
                self.layout.addRow("延长 / 缩短", self.extension)
                self.normal = vector_fields(self.layout, "切面法向量（端点局部坐标）", obj.PlaneNormal)
            else:
                self.profil_selector = ProfilSelector(self.doc, obj.Profil)
                self.layout.addRow("Profil", self.profil_selector)
                self.alignment = QtWidgets.QComboBox()
                self.alignment.addItems(list(json.loads(obj.Profil.AlignmentPoints)) if obj.Profil else [])
                self.alignment.setCurrentText(obj.AlignmentId)
                self.profil_selector.selected.connect(self._profil_changed)
                self.layout.addRow("对齐点", self.alignment)
                self.offset = vector_fields(self.layout, "截面偏移 (mm)", obj.Offset)
                self.offset[2].setEnabled(False)
                self.angle = number(obj.Angle.Value)
                self.layout.addRow("截面旋转 (°)", self.angle)
                self.reference = vector_fields(self.layout, "局部 X 参考方向", obj.ReferenceDirection)
            preview = QtWidgets.QPushButton("预览")
            preview.clicked.connect(self.preview)
            self.layout.addRow(preview)
            self.layout.addRow(self.message)
        except Exception:
            finish_transaction(self.doc, abort=True)
            raise

    def _profil_changed(self, profil):
        current = self.alignment.currentText()
        self.alignment.clear()
        self.alignment.addItems(list(json.loads(profil.AlignmentPoints)))
        index = self.alignment.findText(current)
        self.alignment.setCurrentIndex(index if index >= 0 else 0)

    def preview(self):
        try:
            obj = self.obj
            if obj.FeatureType == "Miter":
                text = self.extension.text().strip()
                obj.setExpression("Extension", text[1:] if text.startswith("=") else None)
                props = {"Side": self.side.currentText(), "PlaneNormal": read_vector(self.normal)}
                if not text.startswith("="):
                    props["Extension"] = text
            else:
                profil = self.profil_selector.resolve()
                props = {"Profil": profil, "AlignmentId": self.alignment.currentText(), "Offset": read_vector(self.offset),
                         "Angle": self.angle.value(), "ReferenceDirection": read_vector(self.reference)}
            update_feature(obj, **props)
            self.message.setText(obj.ErrorMsg)
            return not obj.ErrorMsg
        except Exception as error:
            self.message.setText(str(error))
            return False

    def accept(self):
        if not self.preview():
            return False
        finish_transaction(self.doc)
        Gui.Control.closeDialog()
        return True

    def reject(self):
        finish_transaction(self.doc, abort=True)
        self.doc.recompute()
        return super().reject()
