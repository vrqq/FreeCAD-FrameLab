"""FreeCAD actions for libslvs constraints. The feature owns all document edits."""
from __future__ import annotations

from functools import partial
import math

import FreeCAD as App
import FreeCADGui as Gui
from PySide6 import QtWidgets as Qt

from .. import constraints as spec
from .. import slvs as s
from ..i18n import tr


# The resource keys follow Sketcher's CommandConstraints.cpp, independently
# of Sketcher command activation or its native sketch edit mode.
_ICONS = {
    s.SLVS_C_POINTS_COINCIDENT: 'Coincident',
    s.SLVS_C_PT_PT_DISTANCE: 'Length',
    s.SLVS_C_PT_PLANE_DISTANCE: 'Length',
    s.SLVS_C_PT_LINE_DISTANCE: 'Length',
    s.SLVS_C_PT_IN_PLANE: 'PointOnObject',
    s.SLVS_C_PT_ON_LINE: 'PointOnObject',
    s.SLVS_C_EQUAL_LENGTH_LINES: 'EqualLength',
    s.SLVS_C_EQ_LEN_PT_LINE_D: 'EqualLength',
    s.SLVS_C_EQ_PT_LN_DISTANCES: 'EqualLength',
    s.SLVS_C_EQUAL_ANGLE: 'InternalAngle',
    s.SLVS_C_EQUAL_LINE_ARC_LEN: 'EqualLength',
    s.SLVS_C_SYMMETRIC: 'Symmetric',
    s.SLVS_C_SYMMETRIC_HORIZ: 'Symmetric',
    s.SLVS_C_SYMMETRIC_VERT: 'Symmetric',
    s.SLVS_C_SYMMETRIC_LINE: 'Symmetric',
    s.SLVS_C_AT_MIDPOINT: 'PointOnMidPoint',
    s.SLVS_C_HORIZONTAL: 'Horizontal',
    s.SLVS_C_VERTICAL: 'Vertical',
    s.SLVS_C_DIAMETER: 'Diameter',
    s.SLVS_C_PT_ON_CIRCLE: 'PointOnObject',
    s.SLVS_C_SAME_ORIENTATION: 'Parallel',
    s.SLVS_C_ANGLE: 'InternalAngle',
    s.SLVS_C_PARALLEL: 'Parallel',
    s.SLVS_C_PERPENDICULAR: 'Perpendicular',
    s.SLVS_C_ARC_LINE_TANGENT: 'Tangent',
    s.SLVS_C_CUBIC_LINE_TANGENT: 'Tangent',
    s.SLVS_C_EQUAL_RADIUS: 'EqualLength',
    s.SLVS_C_PROJ_PT_DISTANCE: 'Length',
    s.SLVS_C_WHERE_DRAGGED: 'Lock',
    s.SLVS_C_CURVE_CURVE_TANGENT: 'Tangent',
    s.SLVS_C_CIRCLE_LINE_TANGENT: 'Tangent',
}
_SUFFIX = {v: k.removeprefix('SLVS_C_').title().replace('_', '')
           for k, v in vars(s).items() if k.startswith('SLVS_C_')}
_SUFFIX.update({s.SLVS_C_POINTS_COINCIDENT: 'Coincident', s.SLVS_C_PT_PT_DISTANCE: 'Distance'})
_PREFIX = "SlvSketch_Constrain"
TOOLBAR = [_PREFIX + name for name in (
    'Coincident', 'PtOnLine', 'Horizontal', 'Vertical', 'Parallel', 'Perpendicular',
    'EqualLengthLines', 'Distance', 'Diameter', 'Angle', 'WhereDragged', 'Select',
)]


def commands():
    return [(kind, _PREFIX + _SUFFIX[kind], title, 'Constraint_' + _ICONS.get(kind, 'Dimension'))
            for kind, title in spec.NAMES.items()]


def register(get_editor):
    from .commands import Command

    def invoke(kind):
        editor = get_editor()
        if isinstance(kind, str):
            native, fields = spec.alignment(editor.data, editor.selection, kind)
            return _save(editor, native, fields, '', '')
        return apply(editor, kind)

    def add(name, title, icon, kind):
        command = Command(title, icon, partial(invoke, kind))
        Gui.addCommand(name, command)
        return name

    names = [add(_PREFIX + 'Select', 'Choose constraint…', 'Constraint_Group', None)]
    names.extend(add('SlvSketch_ParallelTo' + reference, 'Parallel to ' + reference,
                     'Constraint_Parallel', reference)
                 for reference in ('X', 'Y', 'Z', 'XY', 'XZ', 'YZ'))
    names.extend(add(name, title, icon, kind) for kind, name, title, icon in commands())
    return names


def _choose(editor):
    """Filter the chooser by the ordered selection and the active projection."""
    options = []
    data = editor.data
    for kind in spec.NAMES:
        try:
            spec.prepare(data, kind, editor.selection, editor.constraint_plane, valA=1)
        except ValueError:
            continue
        options.append(kind)
    if not options:
        raise ValueError('Select geometry first. The task panel also lists axes, planes and normals.')
    titles = [spec.label(k) for k in options]
    choice, ok = Qt.QInputDialog.getItem(
        Gui.getMainWindow(), 'SlvSketch', tr('Constraint'), titles, 0, False)
    return options[titles.index(choice)] if ok else None


def _quantity(kind, text, plane=0):
    # Quantity("") returns DBL_MIN in this FreeCAD build.
    if not text.strip():
        raise ValueError("Enter a value.")
    quantity = App.Units.Quantity(text.strip())
    prop = spec.dimension_type(kind)
    unit = {'App::PropertyAngle': 'Angle', 'App::PropertyFloat': '1'}.get(prop, 'Length')
    if quantity.Unit.Type not in (unit, '1') or not math.isfinite(quantity.Value):
        raise ValueError(tr('Invalid {0} value', spec.label(kind)))
    if quantity.Value <= 0 and (prop in ('App::PropertyLength', 'App::PropertyFloat')
                                or kind == s.SLVS_C_PT_LINE_DISTANCE and not plane):
        raise ValueError("Enter a positive value.")
    return quantity.Value


class _OptionsDialog(Qt.QDialog):
    """Keep an invalid quantity editable, with the original value available."""

    def accept(self):
        if hasattr(self, "amount") and self.amount.isEnabled():
            try:
                self.value = _quantity(self.kind, self.amount.text(), self.plane)
            except Exception as exc:
                self.error.setText(tr("{0}  Previous value {1}.", tr(str(exc)), self.original))
                self.error.show()
                self.amount.setFocus()
                self.amount.selectAll()
                return
        super().accept()


def _options(editor, kind, fields, handle=None):
    """Edit the native flags and quantity. Return None on cancellation."""
    dimension = spec.dimension_type(kind)
    if not dimension and kind not in spec.ENDPOINTS and kind not in spec.INVERTIBLE:
        if handle is not None:
            raise ValueError('This constraint has no editable value. Delete it to change its operands.')
        return fields, '', ''
    dialog = _OptionsDialog(Gui.getMainWindow())
    dialog.setWindowTitle(spec.label(kind))
    form = Qt.QFormLayout(dialog)
    if fields.get('wrkpl'):
        plane = fields['wrkpl']
        title = next((k for k, v in editor.data['planes'].items() if v == plane), tr('Plane {0}', plane))
        form.addRow(tr('Workplane'), Qt.QLabel(title))

    name = editor.data['dimensions'].get(str(handle), '')
    expression = dict(editor.obj.ExpressionEngine).get(name, '')
    if dimension:
        units = {'App::PropertyAngle': '°', 'App::PropertyFloat': ''}.get(dimension, 'mm')
        amount = Qt.QLineEdit(format(fields.get('valA', 0), '.15g'))
        dialog.amount, dialog.kind, dialog.plane = amount, kind, fields.get('wrkpl', 0)
        dialog.original = (amount.text() + ' ' + units).strip()
        amount.setObjectName('SlvSketchDimension')
        amount.selectAll()
        form.addRow(tr('Value ({0})', units) if units else tr('Ratio'), amount)
        dialog.error = Qt.QLabel()
        dialog.error.setObjectName('SlvSketchValueError')
        dialog.error.setWordWrap(True)
        dialog.error.hide()
        form.addRow(dialog.error)
        amount.textEdited.connect(dialog.error.hide)
        prop = Qt.QLineEdit(name)
        prop.setObjectName('SlvSketchProperty')
        prop.setPlaceholderText(tr('Optional property name'))
        prop.setReadOnly(bool(name))
        form.addRow(tr('Property'), prop)
        formula = Qt.QLineEdit(expression)
        formula.setObjectName('SlvSketchExpression')
        formula.setPlaceholderText(tr('Optional FreeCAD expression'))
        formula.textChanged.connect(lambda value: amount.setEnabled(not value.strip()))
        formula.textChanged.connect(dialog.error.hide)
        amount.setEnabled(not expression)
        form.addRow(tr('Expression'), formula)
    flags = {}
    if kind in spec.INVERTIBLE:
        flags['other'] = Qt.QCheckBox(tr('Reverse first direction'))
    if kind in spec.ENDPOINTS:
        flags['other'] = Qt.QCheckBox(tr('Use end of first curve instead of start'))
        if kind == s.SLVS_C_CURVE_CURVE_TANGENT:
            flags['other2'] = Qt.QCheckBox(tr('Use end of second curve instead of start'))
    for key, box in flags.items():
        box.setChecked(bool(fields.get(key)))
        form.addRow(box)
    buttons = Qt.QDialogButtonBox(Qt.QDialogButtonBox.StandardButton.Ok |
                                  Qt.QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    try:
        if not dialog.exec():
            return None
        fields.update({key: int(box.isChecked()) for key, box in flags.items()})
        if dimension:
            name, expression = prop.text().strip(), formula.text().strip()
            if not expression:
                fields['valA'] = dialog.value
        return fields, name, expression
    finally:
        dialog.deleteLater()


def _save(editor, kind, fields, name, expression, handle=None):
    proxy, obj = editor.obj.Proxy, editor.obj
    with proxy.batch(spec.label(kind)):
        if handle is None:
            handle = proxy.add_constraint(kind, **fields)
        else:
            old_name = editor.data['dimensions'].get(str(handle))
            if old_name and old_name in dict(obj.ExpressionEngine):
                if expression:
                    fields.pop('valA', None)
                else:
                    obj.setExpression(old_name, None)
            proxy.edit_constraint(handle, **fields)
        if name or expression:
            prop = proxy.expose_dimension(handle, name or None)
            if expression:
                obj.setExpression(prop, expression)
    editor.selection.clear()
    editor.selected_constraints.clear()
    editor.refresh()
    return True


def apply(editor, kind=None):
    """Run a selection-first constraint action from the toolbar or task panel."""
    try:
        if kind is None:
            kind = _choose(editor)
            if kind is None:
                return False
        fields = spec.prepare(editor.data, kind, editor.selection, editor.constraint_plane)
        options = _options(editor, kind, fields)
        return _save(editor, kind, *options) if options else False
    except Exception as exc:
        editor.report_error(exc)
        return False


def edit(editor, handle):
    try:
        record = editor.obj.Proxy.constraint(handle)
        kind = record['type']
        fields = {key: record[key] for key in ('wrkpl', 'other', 'other2', 'valA') if key in record}
        options = _options(editor, kind, fields, handle)
        return _save(editor, kind, *options, handle=handle) if options else False
    except Exception as exc:
        editor.report_error(exc)
        return False
