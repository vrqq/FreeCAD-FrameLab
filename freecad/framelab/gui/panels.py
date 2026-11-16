"""Small task panels using exactly the same API as macros."""

import json

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtGui as QtWidgets

from ..core import create_bodies, add_miter, update_feature
from ..core.api import validate_base_paths, path_reference
from .vendor_browser import ProfilSelector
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


class InitFields:
    """The same Init controls and property mapping for creation and editing."""

    def init_fields(self, profil=None, *, alignment="center", offset=None, angle=0, reference=None):
        self.profil_selector = ProfilSelector(self.doc, profil)
        self.layout.addRow("Profil", self.profil_selector)
        self.alignment = QtWidgets.QComboBox()
        self.alignment.addItems(list(json.loads(profil.AlignmentPoints)) if profil else [alignment])
        self.alignment.setCurrentText(alignment)
        self.profil_selector.selected.connect(self._profil_changed)
        self.layout.addRow("对齐点", self.alignment)
        self.offset = vector_fields(self.layout, "截面偏移 (mm)", offset or App.Vector())
        self.offset[2].setEnabled(False)
        self.angle = number(angle)
        self.layout.addRow("截面旋转 (°)", self.angle)
        self.reference = vector_fields(self.layout, "局部 X 参考方向", reference or App.Vector(1, 0, 0))

    def _profil_changed(self, profil):
        current = self.alignment.currentText()
        self.alignment.clear()
        self.alignment.addItems(list(json.loads(profil.AlignmentPoints)))
        index = self.alignment.findText(current)
        self.alignment.setCurrentIndex(index if index >= 0 else 0)

    def init_properties(self):
        profil = self.profil_selector.resolve()
        return {"Profil": profil, "AlignmentId": self.alignment.currentText(),
                "Offset": read_vector(self.offset), "Angle": self.angle.value(),
                "ReferenceDirection": read_vector(self.reference)}


class CreateBodyPanel(InitFields, Panel):
    def __init__(self, paths, parent=None):
        super().__init__("FrameLab — Init")
        # Keep the single-LinkSub constructor usable by macros.
        self.paths = validate_base_paths([paths] if isinstance(paths, tuple) else paths)
        self.parent, self.doc = parent, self.paths[0][0].Document
        self.bodies = []
        summary = QtWidgets.QLabel("BasePath × " + str(len(self.paths)))
        summary.setToolTip("\n".join(source.Label + ("." + names[0] if names[0] else "")
                                     for source, names in self.paths))
        self.layout.addRow(summary)
        self.init_fields(reference=path_reference(self.paths, parent=parent))
        preview = QtWidgets.QPushButton("预览")
        preview.clicked.connect(self.preview)
        self.layout.addRow(preview)
        self.layout.addRow(self.message)
        self.doc.openTransaction("Create profile Bodies")

    def preview(self):
        try:
            props = self.init_properties()
            if not self.bodies:
                self.bodies = create_bodies(self.paths, props["Profil"], parent=self.parent,
                    alignment_id=props["AlignmentId"], offset=props["Offset"],
                    angle=props["Angle"], reference_direction=props["ReferenceDirection"])
            else:
                for body in self.bodies:
                    update_feature(body.Tip, recompute=False, **props)
                self.doc.recompute()
                for body in self.bodies:
                    if body.Tip.ErrorMsg:
                        raise ValueError(body.BasePath[0].Label + ": " + body.Tip.ErrorMsg)
            self.message.clear()
            return True
        except Exception as error:
            # Failed previews must leave neither partial batches nor imported
            # assets behind. Keep the typed asset ID for correction/retry.
            finish_transaction(self.doc, abort=True)
            self.bodies = []
            self.profil_selector.current = None
            self.doc.recompute()
            self.doc.openTransaction("Create profile Bodies")
            self.message.setText(str(error))
            return False

    def accept(self):
        if not self.preview():
            return False
        finish_transaction(self.doc)
        Gui.Selection.clearSelection()
        for body in self.bodies:
            Gui.Selection.addSelection(body)
        Gui.Control.closeDialog()
        return True

    def reject(self):
        finish_transaction(self.doc, abort=True)
        self.bodies = []
        self.doc.recompute()
        return super().reject()


class EditPanel(InitFields, Panel):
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
                self.init_fields(obj.Profil, alignment=obj.AlignmentId, offset=obj.Offset,
                                 angle=obj.Angle.Value, reference=obj.ReferenceDirection)
            preview = QtWidgets.QPushButton("预览")
            preview.clicked.connect(self.preview)
            self.layout.addRow(preview)
            self.layout.addRow(self.message)
        except Exception:
            finish_transaction(self.doc, abort=True)
            raise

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
                props = self.init_properties()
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
