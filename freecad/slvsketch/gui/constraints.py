"""FreeCAD actions for libslvs constraints. The feature owns all document edits."""
from __future__ import annotations

from functools import partial
import math

import FreeCAD as App
import FreeCADGui as Gui
from PySide6 import QtCore, QtGui, QtWidgets as Qt

from .. import constraints as spec, dimensions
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
_DIMENSIONS = {
    "DistanceX": ("Horizontal Dimension", "HorizontalDistance", "x"),
    "DistanceY": ("Vertical Dimension", "VerticalDistance", "y"),
    "Distance": ("Distance Dimension", "Length", "distance"),
    "Radiam": ("Radius/Diameter Dimension", "Radiam", "radiam"),
    "Radius": ("Radius Dimension", "Radius", "radius"),
    "Diameter": ("Diameter Dimension", "Diameter", "diameter"),
    "Angle": ("Angle Dimension", "InternalAngle", "angle"),
    "Lock": ("Lock Position", "Lock", "lock"),
}
DIMENSION_COMMANDS = ("SlvSketch_Dimension", "Separator", *(_PREFIX + n for n in _DIMENSIONS))
HORVER_COMMANDS = tuple(_PREFIX + name for name in ("HorVer", "Horizontal", "Vertical"))
TOOLBAR = [_PREFIX + "Coincident", "SlvSketch_CompHorVer",
           *(_PREFIX + name for name in ("Parallel", "Perpendicular", "EqualLengthLines",
                                         "WhereDragged", "Select"))]


def commands():
    return [(kind, _PREFIX + _SUFFIX[kind], title, 'Constraint_' + _ICONS.get(kind, 'Dimension'))
            for kind, title in spec.NAMES.items()]


def register(get_editor):
    from .commands import Command

    def invoke(kind):
        editor = get_editor()
        if kind == "horver":
            return apply(editor, kind)
        if isinstance(kind, str):
            native, fields = spec.alignment(editor.data, editor.selection, kind)
            return _save(editor, native, fields, '', '')
        return apply(editor, kind)

    def add(name, title, icon, kind):
        shortcut = {s.SLVS_C_POINTS_COINCIDENT: "C", s.SLVS_C_HORIZONTAL: "H",
                    s.SLVS_C_VERTICAL: "V", "horver": "A"}.get(kind, "")
        command = Command(title, icon, partial(invoke, kind), shortcut=shortcut)
        Gui.addCommand(name, command)
        return name

    names = [add(_PREFIX + 'Select', 'Choose constraint…', 'Constraint_Group', None)]
    names.append(add(_PREFIX + "HorVer", "Horizontal/Vertical Constraint", "Constraint_HorVer", "horver"))
    names.extend(add('SlvSketch_ParallelTo' + reference, 'Parallel to ' + reference,
                     'Constraint_Parallel', reference)
                 for reference in ('X', 'Y', 'Z', 'XY', 'XZ', 'YZ'))
    names.extend(add(name, title, icon, kind) for kind, name, title, icon in commands()
                 if name not in DIMENSION_COMMANDS)
    for suffix, (title, icon, mode) in _DIMENSIONS.items():
        name = _PREFIX + suffix
        Gui.addCommand(name, Command(title, "Constraint_" + icon, partial(_dedicated, get_editor, mode)))
        names.append(name)
    return names


def _dedicated(get_editor, mode):
    from .dimension import dedicated
    dedicated(get_editor(), mode)


def _choose(editor):
    """Filter the chooser by the ordered selection and the active projection."""
    options = []
    data = editor.data
    for kind in spec.NAMES:
        try:
            if kind in (s.SLVS_C_HORIZONTAL, s.SLVS_C_VERTICAL):
                spec.horizontal_vertical(data, editor.selection, editor.viewport.plane, kind)
            else:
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
                if self.amount.text() == self.initial_text:
                    self.value = self.initial
            except Exception as exc:
                self.error.setText(tr("{0}  Previous value {1}.", tr(str(exc)), self.original))
                self.error.show()
                self.amount.setFocus()
                self.amount.selectAll()
                return
        super().accept()


def _datum_widgets(dialog, form, kind, fields, name, expression, mode, allow_reference):
    """Use FreeCAD's real quantity spin box and Sketcher's datum ordering."""
    prop_type = spec.dimension_type(kind)
    default_mode = "diameter" if kind == s.SLVS_C_DIAMETER else None
    dialog.mode = mode or default_mode
    prop = dialog.property_name = Qt.QLineEdit(name)
    prop.setObjectName('SlvSketchProperty')
    prop.setPlaceholderText(tr('Optional property name'))
    prop.setReadOnly(bool(name))
    formula = dialog.formula = Qt.QLineEdit(expression)
    formula.setObjectName('SlvSketchExpression')
    formula.setPlaceholderText(tr('Optional FreeCAD expression'))

    spin = Gui.UiLoader().createWidget("Gui::PrefQuantitySpinBox")
    spin.setObjectName("labelEdit")
    spin.setSizePolicy(Qt.QSizePolicy.MinimumExpanding, Qt.QSizePolicy.Preferred)
    unit = {"App::PropertyAngle": "°", "App::PropertyFloat": ""}.get(prop_type, "mm")
    if mode == "arc_length":
        unit = "mm"
    spin.setProperty("unit", unit)
    initial = fields.get('valA', 0.) / (2 if mode == "radius" else 1)
    spin.setProperty("rawValue", initial)
    amount = dialog.amount = spin.findChild(Qt.QLineEdit)
    amount.setObjectName("SlvSketchDimension")
    dialog.kind = kind if mode != "arc_length" else s.SLVS_C_PT_PT_DISTANCE
    dialog.plane = fields.get("wrkpl", 0)
    dialog.original = format(initial, ".15g") + (" " + unit if unit else "")
    dialog.initial_text, dialog.initial = amount.text(), initial
    label = Qt.QLabel()
    form.addRow(label, spin)
    dialog.error = Qt.QLabel()
    dialog.error.setObjectName('SlvSketchValueError')
    dialog.error.setWordWrap(True)
    dialog.error.hide()
    form.addRow(dialog.error)
    form.addRow(tr("Name"), prop)
    form.addRow(tr("Expression"), formula)
    form.setRowVisible(formula, bool(expression))

    def edit_formula():
        form.setRowVisible(formula, True)
        formula.setFocus()
        formula.selectAll()
        dialog.adjustSize()

    # The quantity is still a draft until OK. Reveal the expression field from
    # the spin box without binding a property or changing the document early.
    action = amount.addAction(Gui.getIcon("bound-expression-unset"), Qt.QLineEdit.TrailingPosition)
    action.setToolTip(tr("Expression"))
    action.triggered.connect(edit_formula)
    shortcut = QtGui.QShortcut(QtGui.QKeySequence("="), spin)
    shortcut.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
    shortcut.activated.connect(edit_formula)
    amount.textEdited.connect(dialog.error.hide)
    formula.textChanged.connect(dialog.error.hide)

    def update_title():
        if kind == s.SLVS_C_DIAMETER:
            caption, title = (("Radius", "Insert Radius") if dialog.mode == "radius"
                              else ("Diameter", "Insert Diameter"))
        elif unit == "°":
            caption, title = "Angle", "Insert Angle"
        elif unit == "mm":
            caption = {"x": "Horizontal distance", "y": "Vertical distance"}.get(mode, "Length")
            title = "Insert Length"
        else:
            caption, title = "Ratio", "Insert Ratio"
        label.setText(tr(caption))
        dialog.setWindowTitle(tr(title))

    if kind == s.SLVS_C_DIAMETER:
        radios = Qt.QHBoxLayout()
        radius, diameter = Qt.QRadioButton(tr("Radius")), Qt.QRadioButton(tr("Diameter"))
        radius.setObjectName("rbRadius")
        diameter.setObjectName("rbDiameter")
        for button in (radius, diameter):
            radios.addWidget(button)
            if name:
                button.setEnabled(False)
                button.setToolTip(tr("A named dimension keeps its property units and meaning."))
        (radius if dialog.mode == "radius" else diameter).setChecked(True)

        def switch(checked):
            # Sketcher changes the interpretation of the number on confirmation.
            dialog.mode = "radius" if checked else "diameter"
            update_title()

        radius.toggled.connect(switch)
        form.addRow(radios)
    update_title()
    reference = dialog.reference = Qt.QCheckBox(tr("Reference"))
    reference.setObjectName("cbDriving")
    reference.setEnabled(allow_reference)
    if not allow_reference:
        reference.setToolTip(tr("Create a new reference dimension to measure this geometry."))
    form.addRow(reference)

    def update_inputs():
        driven = reference.isChecked()
        if formula.text():
            form.setRowVisible(formula, True)
        spin.setEnabled(not driven and not formula.text().strip())
        formula.setEnabled(not driven)
        dialog.error.hide()

    formula.textChanged.connect(update_inputs)
    reference.toggled.connect(update_inputs)
    update_inputs()
    spin.setFocus()
    amount.selectAll()


def _options(editor, kind, fields, handle=None, *, mode=None, allow_reference=True):
    """Edit native flags and the displayed quantity, returning native units."""
    dimension = spec.dimension_type(kind)
    if not dimension and kind not in spec.ENDPOINTS and kind not in spec.INVERTIBLE:
        if handle is not None:
            raise ValueError('This constraint has no editable value. Delete it to change its operands.')
        return fields, '', '', mode, False
    dialog = _OptionsDialog(Gui.getMainWindow())
    dialog.setWindowModality(QtCore.Qt.ApplicationModal)
    dialog.setMinimumWidth(254)
    dialog.setWindowTitle(spec.label(kind))
    form = Qt.QFormLayout(dialog)
    if fields.get('wrkpl'):
        plane = fields['wrkpl']
        from .workplane import plane_names
        title = plane_names(editor.data).get(plane, tr('Plane {0}', plane))
        form.addRow(tr('Workplane'), Qt.QLabel(title))

    name = editor.data['dimensions'].get(str(handle), '')
    expression = dict(editor.obj.ExpressionEngine).get(name, '')
    if dimension:
        _datum_widgets(dialog, form, kind, fields, name, expression, mode, allow_reference and handle is None)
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
    reference = False
    try:
        if dimension:
            dialog.adjustSize()
            pos = QtGui.QCursor.pos()
            area = Gui.getMainWindow().geometry().adjusted(10, 10, -10, -10)
            dialog.move(max(area.left(), min(pos.x(), area.right() - dialog.width())),
                        max(area.top(), min(pos.y(), area.bottom() - dialog.height())))
        if not dialog.exec():
            return None
        fields.update({key: int(box.isChecked()) for key, box in flags.items()})
        if dimension:
            mode, reference = dialog.mode, dialog.reference.isChecked()
            name = dialog.property_name.text().strip()
            expression = "" if reference else dialog.formula.text().strip()
            if not expression and not reference:
                fields['valA'] = dialog.value * (2 if mode == "radius" else 1)
        return fields, name, expression, mode, reference
    finally:
        dialog.deleteLater()


def _save(editor, kind, fields, name, expression, mode=None, reference=False, *, handle=None):
    proxy, obj = editor.obj.Proxy, editor.obj
    with proxy.batch(spec.label(kind)):
        if reference:
            proxy.add_reference_dimension(kind, fields, name=name or None, mode=mode)
        elif handle is None:
            handle = proxy.add_constraint(kind, **fields)
        else:
            old_name = editor.data['dimensions'].get(str(handle))
            if old_name and old_name in dict(obj.ExpressionEngine):
                if expression:
                    fields.pop('valA', None)
                else:
                    obj.setExpression(old_name, None)
            proxy.edit_constraint(handle, **fields)
        if not reference and mode in ("radius", "diameter"):
            proxy.set_dimension_mode(handle, mode)
        if not reference and (name or expression):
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
        if kind in ("horver", s.SLVS_C_HORIZONTAL, s.SLVS_C_VERTICAL,
                    s.SLVS_C_POINTS_COINCIDENT, s.SLVS_C_PT_ON_LINE):
            return _geometric(editor, kind)
        fields = spec.prepare(editor.data, kind, editor.selection, editor.constraint_plane)
        options = _options(editor, kind, fields)
        return _save(editor, kind, *options) if options else False
    except Exception as exc:
        editor.report_error(exc)
        return False


def _geometric(editor, kind):
    if kind == s.SLVS_C_POINTS_COINCIDENT:
        parts = spec.coincident(editor.data, editor.selection, editor.constraint_plane)
    elif kind == s.SLVS_C_PT_ON_LINE:
        parts = [(kind, spec.prepare(editor.data, kind, editor.selection, editor.constraint_plane))]
    else:
        # H/V are intrinsically planar, even while drawing unconstrained XYZ points.
        if editor.viewport.temporary:
            raise ValueError(tr("Choose a saved workplane for this tool."))
        parts = spec.horizontal_vertical(editor.data, editor.selection, editor.viewport.plane,
                                         None if kind == "horver" else kind)
    proxy = editor.obj.Proxy
    title = tr("Horizontal/Vertical Constraint") if kind == "horver" else spec.label(parts[0][0])
    with proxy.batch(title):
        for native, fields in parts:
            if native in (s.SLVS_C_HORIZONTAL, s.SLVS_C_VERTICAL):
                mode = "horizontal" if native == s.SLVS_C_HORIZONTAL else "vertical"
                # Share D's perpendicular-line seed to avoid collapsing the segment.
                dimensions.commit(proxy, dimensions.Candidate(mode, ((native, fields),)))
            else:
                if native == s.SLVS_C_PT_ON_LINE:
                    fields["wrkpl"] = editor.constraint_frame(native, fields)
                proxy.add_constraint(native, **fields)
    editor.selection.clear()
    editor.selected_constraints.clear()
    editor.refresh()
    return True


def edit(editor, handle):
    try:
        record = editor.obj.Proxy.constraint(handle)
        kind = record['type']
        fields = {key: record[key] for key in ('wrkpl', 'other', 'other2', 'valA') if key in record}
        mode = editor.data.get("dimension_modes", {}).get(str(handle))
        options = _options(editor, kind, fields, handle, mode=mode)
        return _save(editor, kind, *options, handle=handle) if options else False
    except Exception as exc:
        editor.report_error(exc)
        return False
