"""Preferences registration for the independent SlvSketch workbench."""
from PySide6 import QtWidgets as W

from .. import preferences, slvs
from ..i18n import tr


class SlvSketchPreferences:
    def __init__(self, parent=None):
        self.form = W.QWidget(parent)
        self.form.setWindowTitle(tr("General"))
        self.form.setObjectName("SlvSketchPreferences")
        layout = W.QVBoxLayout(self.form)
        group = W.QGroupBox(tr("Editing"))
        controls = W.QVBoxLayout(group)
        self.escape = W.QCheckBox(tr("Esc key can leave SlvSketch edit mode"))
        self.escape.setObjectName("LeaveSketchWithEscape")
        self.escape.setToolTip(tr("Esc cancels the current operation first. Press Esc again to leave the editor."))
        controls.addWidget(self.escape)
        layout.addWidget(group)
        axes = W.QGroupBox(tr("Sketch axes"))
        controls = W.QFormLayout(axes)
        self.axes = W.QCheckBox(tr("Show XYZ axes in edit mode"))
        self.axes.setObjectName("ShowAxes")
        controls.addRow(self.axes)
        self.line_type = W.QComboBox()
        self.line_type.setObjectName("AxisLineType")
        for name in preferences.AXIS_STYLES:
            self.line_type.addItem(tr(name), name)
        controls.addRow(tr("Line type"), self.line_type)
        self.axes.toggled.connect(self.line_type.setEnabled)

        def width_field(key, caption):
            field = W.QDoubleSpinBox()
            field.setObjectName(key)
            field.setRange(0.5, 8.)
            field.setSingleStep(0.5)
            field.setDecimals(1)
            field.setSuffix(" px")
            controls.addRow(caption, field)
            self.axes.toggled.connect(field.setEnabled)
            return field

        self.positive_width = width_field("AxisPositiveWidth", tr("Positive axis width (+)"))
        self.negative_width = width_field("AxisNegativeWidth", tr("Negative axis width (−)"))
        layout.addWidget(axes)
        solver = W.QGroupBox(tr("Solver"))
        controls = W.QVBoxLayout(solver)
        self.path = W.QLineEdit()
        self.path.setClearButtonEnabled(True)
        self.path.setObjectName("LibraryPath")
        self.path.setPlaceholderText(str(preferences.library_path("")))
        label = W.QLabel(tr("libslvs.dylib location"))
        label.setBuddy(self.path)
        controls.addWidget(label)
        row = W.QHBoxLayout()
        row.addWidget(self.path, 1)
        browse = W.QPushButton(tr("Browse…"))
        browse.clicked.connect(self.browse)
        row.addWidget(browse)
        controls.addLayout(row)
        hint = W.QLabel(tr("Clear the field to use SLVS_LIBRARY or the default location. "
                           "Changes apply to the next solve."))
        hint.setWordWrap(True)
        controls.addWidget(hint)
        layout.addWidget(solver)
        layout.addStretch()

    def browse(self):
        path, _ = W.QFileDialog.getOpenFileName(
            self.form, tr("Choose the libslvs library"), self.path.text() or self.path.placeholderText(),
            tr("Shared libraries (*.dylib *.so *.so.* *.dll);;All files (*)"))
        if path:
            self.path.setText(path)

    def loadSettings(self):
        self.escape.setChecked(preferences.leave_with_escape())
        self.path.setText(preferences.parameters().GetString("LibraryPath", ""))
        visible, style, positive, negative = preferences.axis_settings()
        self.axes.setChecked(visible)
        self.line_type.setCurrentIndex(self.line_type.findData(style))
        self.positive_width.setValue(positive)
        self.negative_width.setValue(negative)
        self.line_type.setEnabled(visible)
        self.positive_width.setEnabled(visible)
        self.negative_width.setEnabled(visible)

    def saveSettings(self):
        group = preferences.parameters()
        group.SetBool("LeaveSketchWithEscape", self.escape.isChecked())
        group.SetBool("ShowAxes", self.axes.isChecked())
        group.SetString("AxisLineType", self.line_type.currentData())
        group.SetFloat("AxisPositiveWidth", self.positive_width.value())
        group.SetFloat("AxisNegativeWidth", self.negative_width.value())
        from .editor import active
        edit = active()
        if edit is not None and edit.viewport.scene is not None:
            edit.viewport.labels.update()
        path = self.path.text().strip()
        if path != group.GetString("LibraryPath", ""):
            try:
                slvs.set_library_path(path)
            except (ValueError, RuntimeError, ImportError, OSError) as exc:
                W.QMessageBox.warning(self.form, tr("Library location unchanged"), str(exc))
                self.path.setText(group.GetString("LibraryPath", ""))

    def resetSettings(self):
        self.escape.setChecked(True)
        self.path.clear()
        self.axes.setChecked(True)
        self.line_type.setCurrentIndex(0)
        self.positive_width.setValue(preferences.DEFAULT_POSITIVE_WIDTH)
        self.negative_width.setValue(preferences.DEFAULT_NEGATIVE_WIDTH)
