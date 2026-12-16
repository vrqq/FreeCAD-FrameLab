"""FreeCAD task panel for ordered selections and solver diagnostics."""

import FreeCADGui as Gui
from PySide6 import QtCore, QtGui, QtWidgets as W

from .. import constraints as definitions, slvs
from ..i18n import tr
from . import constraints, rendering, tool_icon

_ROLE = QtCore.Qt.ItemDataRole.UserRole
_TYPES = {
    slvs.SLVS_E_POINT_IN_3D: "Point",
    slvs.SLVS_E_POINT_IN_2D: "UV point",
    slvs.SLVS_E_LINE_SEGMENT: "Line",
    slvs.SLVS_E_CIRCLE: "Circle",
    slvs.SLVS_E_ARC_OF_CIRCLE: "Arc",
    slvs.SLVS_E_CUBIC: "Cubic",
    slvs.SLVS_E_NORMAL_IN_2D: "Plane normal",
    slvs.SLVS_E_NORMAL_IN_3D: "Normal",
    slvs.SLVS_E_DISTANCE: "Radius",
    slvs.SLVS_E_WORKPLANE: "Plane",
}
_ICONS = {
    slvs.SLVS_E_POINT_IN_3D: "Sketcher_CreatePoint",
    slvs.SLVS_E_POINT_IN_2D: "Sketcher_CreatePoint",
    slvs.SLVS_E_LINE_SEGMENT: "Sketcher_CreateLine",
    slvs.SLVS_E_CIRCLE: "Sketcher_CreateCircle",
    slvs.SLVS_E_ARC_OF_CIRCLE: "Sketcher_CreateArc",
    slvs.SLVS_E_CUBIC: "Sketcher_CreateBSpline",
    slvs.SLVS_E_WORKPLANE: "Sketcher_MapSketch",
}


def _label():
    label = W.QLabel()
    label.setWordWrap(True)
    label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    return label


class _SketchTree(W.QTreeWidget):
    """Handle deletion locally instead of invoking the document's Delete action."""
    deleteRequested = QtCore.Signal()

    def event(self, event):
        if (event.type() in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress)
                and not event.modifiers()
                and event.key() in (QtCore.Qt.Key_Delete, QtCore.Qt.Key_Backspace)):
            event.accept()
            if event.type() == QtCore.QEvent.KeyPress and not event.isAutoRepeat():
                self.deleteRequested.emit()
            return True
        return super().event(event)


class _PanelForm(W.QWidget):
    languageChanged = QtCore.Signal()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.LanguageChange:
            self.languageChanged.emit()


class TaskPanel:
    def __init__(self, editor):
        self.editor = editor
        self.form = _PanelForm()
        self.form.setWindowTitle(editor.obj.Label)
        self.form.setMaximumWidth(430)
        layout = W.QVBoxLayout(self.form)
        layout.setContentsMargins(0, 0, 0, 0)
        self.status = _label()
        heading = self.status.font()
        heading.setBold(True)
        self.status.setFont(heading)
        self.hint = _label()
        self.construction = W.QCheckBox()
        self.construction.toggled.connect(self.set_construction)
        self.projected = W.QCheckBox()
        self.import_button = W.QPushButton()
        self.import_button.clicked.connect(self.import_selection)
        self.import_button.hide()
        self.tree = _SketchTree()
        self.tree.deleteRequested.connect(editor.delete)
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setIconSize(QtCore.QSize(16, 16))
        self.tree.setSelectionMode(W.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setMinimumHeight(230)
        self.tree.itemSelectionChanged.connect(self.selection_changed)
        self.tree.itemDoubleClicked.connect(self.double_click)
        self.ordered = _label()
        self.icons = {key: Gui.getIcon(tool_icon(icon)) for key, icon in _ICONS.items()}
        self.constraint_icons = {k: Gui.getIcon(tool_icon(icon)) for k, _, _, icon in constraints.commands()}
        for widget in (self.status, self.hint, self.construction, self.projected,
                       self.import_button, self.tree, self.ordered):
            layout.addWidget(widget)
        buttons = W.QGridLayout()
        self.captions = {
            self.construction: "Draw construction geometry",
            self.projected: "Project constraints onto drawing plane",
            self.import_button: "Import selection",
        }
        for i, (name, action) in enumerate((
            ("Constrain…", lambda: constraints.apply(editor)),
            ("Measure…", self.measure),
            ("Construction", editor.toggle_construction),
            ("Delete", editor.delete),
        )):
            button = W.QPushButton()
            self.captions[button] = name
            button.clicked.connect(lambda checked=False, fn=action: self.run(fn))
            buttons.addWidget(button, i // 2, i % 2)
        layout.addLayout(buttons)
        self.groups = {}
        for name in ("References", "Workplanes", "Entities", "Constraints", "Parameters"):
            group = W.QTreeWidgetItem(self.tree, [name])
            group.setFont(0, heading)
            group.setFlags(group.flags() & ~QtCore.Qt.ItemFlag.ItemIsSelectable)
            group.setExpanded(name in ("Entities", "Constraints"))
            self.groups[name] = group
        self.rows = {}
        self._captions()
        self.form.languageChanged.connect(self._retranslate)

    def _captions(self):
        for widget, source in self.captions.items():
            widget.setText(tr(source))

    def _retranslate(self):
        self._captions()
        if self.editor.viewport.scene is not None:
            self.editor.refresh()
            self.editor.refresh_hint()

    def getStandardButtons(self):
        return W.QDialogButtonBox.StandardButton.Close.value

    def isAllowedAlterSelection(self):
        return True

    def isAllowedAlterView(self):
        return True

    def isAllowedAlterDocument(self):
        return True

    def clicked(self, button):
        if button == W.QDialogButtonBox.StandardButton.Close:
            self.editor.cancel()

    def reject(self):
        if self.editor.tool:
            self.editor.cancel()
            return False
        self.editor.finish()
        return True

    def accept(self):
        self.editor.finish()
        return True

    def run(self, action):
        try:
            self.editor.clear_trial()
            action()
        except (ValueError, RuntimeError, ArithmeticError) as exc:
            self.editor.report_error(exc)

    def set_construction(self, checked):
        self.editor.construction = checked

    def import_selection(self):
        self.run(lambda: self.editor.external(self.editor.tool == "Project"))

    def measure(self):
        name, ok = W.QInputDialog.getText(
            self.form, tr("Measure selected points"), tr("Output property name"))
        if ok:
            self.editor.obj.Proxy.measure(name.strip(), *self.editor.selection)
            self.editor.refresh()

    def _add(self, parent, text, group, handle):
        row = W.QTreeWidgetItem(parent, [text])
        row.setToolTip(0, text)
        if group:
            key = (group, handle)
            self.rows[key] = row
            row.setData(0, _ROLE, key)
        else:
            row.setFlags(row.flags() & ~QtCore.Qt.ItemFlag.ItemIsSelectable)
        return row

    def show_status(self):
        obj = self.editor.obj
        failed = self.editor.failed_constraints
        status = tr(obj.SolverStatus)
        if obj.DOF >= 0:
            status += " · " + tr("{0} DOF", obj.DOF)
        if failed:
            status += " · " + tr("Check {0}", ", ".join(f"C{h}" for h in sorted(failed)))
        if obj.ErrorMsg:
            status += "\n" + tr(obj.ErrorMsg)
        self.status.setText(status)
        highlight = QtGui.QBrush(QtGui.QColor("#dc4848"))
        for (section, h), row in self.rows.items():
            if section == "C":
                row.setForeground(0, highlight if h in failed else QtGui.QBrush())
        if failed:
            self.groups["Constraints"].setExpanded(True)
            for h in sorted(failed):
                if ("C", h) in self.rows:
                    self.tree.scrollToItem(self.rows["C", h])
                    break

    def refresh(self, data):
        planes = {v: k for k, v in data["planes"].items()}
        labels = {v: tr("{0} axis", k) for k, v in data["axes"].items()}
        labels[data["origin"]] = tr("Origin")
        labels.update({h: tr("{0} plane", name) for h, name in planes.items()})
        entities = {e["h"]: e for e in data["entities"]}

        def add_entity(parent, h, suffix=""):
            kind = entities[h]["type"]
            text = labels[h] if h in labels else tr(_TYPES[kind])
            row = self._add(parent, f"E{h}   {text}{suffix}", "E", h)
            if kind in self.icons:
                row.setIcon(0, self.icons[kind])
            return row

        with QtCore.QSignalBlocker(self.tree):
            expanded = {key for key, row in self.rows.items() if row.isExpanded()}
            self.rows.clear()
            for group in self.groups.values():
                group.takeChildren()
            for item in data["items"]:
                h = item["h"]
                if entities[h]["type"] == slvs.SLVS_E_WORKPLANE:
                    group = "Workplanes"
                elif item["external"]:
                    group = "References"
                else:
                    group = "Entities"
                suffix = " · " + tr("construction") if item["construction"] and group == "Entities" else ""
                row = add_entity(self.groups[group], h, suffix)
                for child in item["owned"]:
                    if child != h:
                        add_entity(row, child)
            for h, entity in entities.items():
                if ("E", h) not in self.rows:
                    group = "Workplanes" if h in planes else "References"
                    add_entity(self.groups[group], h)
            for c in data["constraints"]:
                h, kind, wp = c["h"], c["type"], c.get("wrkpl")
                text = f"C{h}   {definitions.label(kind)}"
                if definitions.dimension_type(kind):
                    text += " = " + rendering.label_text(c, planes)
                elif wp:
                    text += f" [{planes.get(wp, wp)}]"
                row = self._add(self.groups["Constraints"], text, "C", h)
                if kind in self.constraint_icons:
                    row.setIcon(0, self.constraint_icons[kind])
            for p in data["params"]:
                self._add(self.groups["Parameters"], f"P{p['h']}   {p['val']:.7g}", None, None)
            for name, group in self.groups.items():
                group.setText(0, f"{tr(name)} ({group.childCount()})")
            for key in expanded.intersection(self.rows):
                self.rows[key].setExpanded(True)
        self.show_status()

    def selection_changed(self):
        # Preserve click order for constraints with directional operands.
        self.editor.clear_trial()
        keys = [row.data(0, _ROLE) for row in self.tree.selectedItems()]
        for group, handles in (("E", self.editor.selection), ("C", self.editor.selected_constraints)):
            chosen = [h for k, h in keys if k == group]
            handles[:] = [h for h in handles if h in chosen]
            handles.extend(h for h in chosen if h not in handles)
        self.editor._sync_selection()

    def sync_selection(self):
        keys = [("E", h) for h in self.editor.selection]
        keys += [("C", h) for h in self.editor.selected_constraints]
        with QtCore.QSignalBlocker(self.tree):
            self.tree.clearSelection()
            for key in keys:
                if key in self.rows:
                    row = self.rows[key]
                    row.setSelected(True)
                    parent = row.parent()
                    while parent is not None:
                        parent.setExpanded(True)
                        parent = parent.parent()
            if keys and keys[-1] in self.rows:
                self.tree.scrollToItem(self.rows[keys[-1]])
        self.ordered.setText(" → ".join(f"{kind}{h}" for kind, h in keys))
        self.ordered.setVisible(bool(keys))

    def double_click(self, item, column):
        key = item.data(0, _ROLE)
        if key and key[0] == "C":
            self.run(lambda: self.editor.edit_dimension(key[1]))
        elif key and self.editor.obj.Proxy.entity(key[1])["type"] == slvs.SLVS_E_WORKPLANE:
            self.editor.viewport.set_plane(key[1])
