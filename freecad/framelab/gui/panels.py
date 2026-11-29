"""Small task panels using exactly the same API as macros."""

import json

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore, QtGui as QtWidgets

from ..core import create_bodies, add_miter, update_feature
from ..core.api import validate_base_paths, path_reference, default_reference_direction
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
        self.form.setMaximumWidth(420)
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
        return {"Profil": profil, "AlignID": self.alignment.currentText(),
                "XYOffset": read_vector(self.offset), "Angle": self.angle.value(),
                "ReferenceDirection": read_vector(self.reference)}

    def init_preview(self):
        self._previewing = False
        self._preview_closed = False
        self.preview_enabled = QtWidgets.QCheckBox("预览")
        self.preview_enabled.setChecked(True)
        self.preview_timer = QtCore.QTimer(self.form)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.setInterval(180)
        self.preview_timer.timeout.connect(self.preview)
        self.preview_enabled.toggled.connect(self._schedule_preview)
        self.profil_selector.selected.connect(self._schedule_preview)
        self.alignment.currentIndexChanged.connect(self._schedule_preview)
        for field in [*self.offset, self.angle, *self.reference]:
            field.valueChanged.connect(self._schedule_preview)
        if hasattr(self, "auto_reference"):
            self.auto_reference.toggled.connect(self._schedule_preview)
        self.layout.addRow(self.preview_enabled)

    def _schedule_preview(self, *args):
        if self._preview_closed or self._previewing:
            return
        if self.preview_enabled.isChecked():
            self.preview_timer.start()
        else:
            self.preview_timer.stop()

    def _stop_preview(self, *, close=False):
        timer = getattr(self, "preview_timer", None)
        if timer is not None:
            timer.stop()
        if close:
            self._preview_closed = True


class CreateBodyPanel(InitFields, Panel):
    def __init__(self, paths, parent=None):
        super().__init__("FrameLab — Init")
        # Keep the single-LinkSub constructor usable by macros.
        self.paths = validate_base_paths([paths] if isinstance(paths, tuple) or hasattr(paths, 'Document') else paths)
        self.parent, self.doc = parent, self.paths[0][0].Document
        self.bodies = []
        summary = QtWidgets.QLabel("BasePath × " + str(len(self.paths)))
        summary.setToolTip("\n".join(source.Label + ("." + names[0] if names[0] else "")
                                     for source, names in self.paths))
        self.layout.addRow(summary)
        self.init_fields(reference=path_reference(self.paths[0], parent=parent))
        self.auto_reference = QtWidgets.QCheckBox("按每条路径使用默认值")
        self.auto_reference.setChecked(True)
        self.auto_reference.toggled.connect(self._reference_mode)
        self.layout.addRow("自动参考方向", self.auto_reference)
        self._reference_mode(True)
        self.init_preview()
        self.layout.addRow(self.message)
        self.doc.openTransaction("Create profile Bodies")

    def _reference_mode(self, automatic):
        for field in self.reference:
            field.setEnabled(not automatic)

    def preview(self):
        self._stop_preview()
        self._previewing = True
        try:
            props = self.init_properties()
            reference = None if self.auto_reference.isChecked() else props["ReferenceDirection"]
            if not self.bodies:
                self.bodies = create_bodies(self.paths, props["Profil"], parent=self.parent,
                    alignment_id=props["AlignID"], offset=props["XYOffset"],
                    angle=props["Angle"], reference_direction=reference)
            else:
                for body in self.bodies:
                    update_feature(body.Tip, recompute=False, **dict(props,
                        ReferenceDirection=default_reference_direction(body) if reference is None else reference))
                self.doc.recompute()
                for body in self.bodies:
                    if body.Tip.ErrorMsg:
                        raise ValueError(body.Label + ": " + body.Tip.ErrorMsg)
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
        finally:
            self._previewing = False

    def accept(self):
        if not self.preview():
            return False
        self._stop_preview(close=True)
        finish_transaction(self.doc)
        Gui.Selection.clearSelection()
        for body in self.bodies:
            Gui.Selection.addSelection(body)
        Gui.Control.closeDialog()
        return True

    def reject(self):
        self._stop_preview(close=True)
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
                self.init_fields(obj.Profil, alignment=obj.AlignID, offset=obj.XYOffset,
                                 angle=obj.Angle.Value, reference=obj.ReferenceDirection)
            if obj.FeatureType == "Init":
                self.init_preview()
            else:
                preview = QtWidgets.QPushButton("预览")
                preview.clicked.connect(self.preview)
                self.layout.addRow(preview)
            self.layout.addRow(self.message)
        except Exception:
            finish_transaction(self.doc, abort=True)
            raise

    def preview(self):
        self._stop_preview()
        self._previewing = True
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
        finally:
            self._previewing = False

    def accept(self):
        if not self.preview():
            return False
        self._stop_preview(close=True)
        finish_transaction(self.doc)
        Gui.Control.closeDialog()
        return True

    def reject(self):
        self._stop_preview(close=True)
        finish_transaction(self.doc, abort=True)
        self.doc.recompute()
        return super().reject()


class JointPanel(Panel):
    def __init__(self, ctrl):
        super().__init__('FrameLab — AutoMiterJoint')
        from ..post_feature.auto_miter_joint import MODES
        self.obj, self.doc = ctrl, ctrl.Document
        if App.getActiveTransaction() is None:
            self.doc.openTransaction('Edit AutoMiterJoint')
        self.mode = QtWidgets.QComboBox()
        self.mode.addItems(MODES)
        self.mode.setCurrentText(str(ctrl.JointMode))
        self.layout.addRow('Joint mode', self.mode)
        self.clearance = number(ctrl.Clearance.Value)
        self.layout.addRow('Clearance (mm)', self.clearance)
        self.tolerance = number(ctrl.Tolerance, 1e-7)
        self.tolerance.setDecimals(9)
        self.tolerance.setValue(ctrl.Tolerance)
        self.layout.addRow('Tolerance (mm)', self.tolerance)
        self.automatic = QtWidgets.QCheckBox('Follow member ends')
        self.automatic.setChecked(ctrl.AutoJointPoint)
        self.layout.addRow(self.automatic)
        self.point = vector_fields(self.layout, 'Joint point (container coordinates)', ctrl.JointPoint)
        self.automatic.toggled.connect(self._point_mode)
        self._point_mode(ctrl.AutoJointPoint)
        self.members = QtWidgets.QListWidget()
        self.members.setMaximumHeight(140)
        self.members.setDragDropMode(QtWidgets.QAbstractItemView.InternalMove)
        if ctrl.Inputs:
            records = [(f, next(m.Name for m in ctrl.DeleteListner if m.BaseFeature == f))
                       for f in ctrl.Inputs]
        else:
            records = [(body.Tip, body.Tip.Name) for body in self.doc.Objects
                       if getattr(body, 'FrameLabBody', False) and body.Tip is not None]
        for feature, name in records:
            item = QtWidgets.QListWidgetItem(feature.getParentGeoFeatureGroup().Label, self.members)
            item.setData(QtCore.Qt.UserRole, name)
            if not ctrl.Inputs:
                item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
                item.setCheckState(QtCore.Qt.Unchecked)
        self.layout.addRow('Members (drag to set priority)', self.members)
        preview = QtWidgets.QPushButton('Preview')
        preview.clicked.connect(self.preview)
        self.layout.addRow(preview)
        self.layout.addRow(self.message)

    def _point_mode(self, automatic):
        for field in self.point:
            field.setEnabled(not automatic)

    def preview(self):
        ctrl = self.obj
        if not ctrl.Inputs:
            from ..post_feature.auto_miter_joint import append_members
            inputs = [self.doc.getObject(self.members.item(i).data(QtCore.Qt.UserRole))
                      for i in range(self.members.count())
                      if self.members.item(i).checkState() == QtCore.Qt.Checked]
            if inputs:
                try:
                    append_members(ctrl, inputs)
                except Exception as error:
                    self.message.setText(str(error))
                    return False
                self.members.clear()
                for feature, name in zip(ctrl.Inputs, ctrl.MemberOrder):
                    item = QtWidgets.QListWidgetItem(feature.getParentGeoFeatureGroup().Label, self.members)
                    item.setData(QtCore.Qt.UserRole, name)
        if ctrl.Inputs:
            ctrl.MemberOrder = [self.members.item(i).data(QtCore.Qt.UserRole)
                                for i in range(self.members.count())]
        ctrl.AutoJointPoint = self.automatic.isChecked()
        if not ctrl.AutoJointPoint:
            ctrl.JointPoint = read_vector(self.point)
        ctrl.JointMode, ctrl.Clearance = self.mode.currentText(), self.clearance.value()
        ctrl.Tolerance = self.tolerance.value()
        self.doc.recompute()
        self.message.setText(ctrl.ErrorMsg)
        return not ctrl.ErrorMsg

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
