"""FreeCAD task panel for ordered selections and solver diagnostics."""

import FreeCADGui as Gui
from PySide6 import QtCore, QtGui, QtWidgets as W

from .. import constraints as definitions, slvs
from ..i18n import tr
from . import constraints, curves, inspection, rendering, tool_icon
from .properties import Properties
from .workplane import PlaneFields, plane_names

_ROLE = QtCore.Qt.ItemDataRole.UserRole
_TYPES = {
    slvs.SLVS_E_POINT_IN_3D: "Point",
    slvs.SLVS_E_POINT_IN_2D: "UV Point",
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
    escapePressed = QtCore.Signal()

    def event(self, event):
        if (event.type() in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease)
                and event.key() == QtCore.Qt.Key_Escape):
            event.accept()
            if event.type() == QtCore.QEvent.KeyPress and not event.isAutoRepeat():
                self.escapePressed.emit()
            return True
        return super().event(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.LanguageChange:
            self.languageChanged.emit()


class TaskPanel:
    def __init__(self, editor):
        self.editor = editor
        # TaskDialogPython creates a native, collapsible TaskBox for each form.
        self.main, self.details = _PanelForm(), _PanelForm()
        self.form = [self.main, self.details]
        for form in self.form:
            form.escapePressed.connect(editor.escape)
            form.setMaximumWidth(430)
        self.main.setWindowTitle(editor.obj.Label)
        self.details.setWindowTitle(tr("Properties"))
        layout = W.QVBoxLayout(self.main)
        layout.setContentsMargins(0, 0, 0, 0)
        self.status = _label()
        heading = self.status.font()
        heading.setBold(True)
        self.status.setFont(heading)
        self.hint = _label()
        self.construction = W.QCheckBox()
        self.construction.setChecked(editor.construction)
        self.construction.toggled.connect(self.set_construction)
        self.projected = W.QCheckBox()
        self.projected.checkStateChanged.connect(self.set_projection)
        self.import_button = W.QPushButton()
        self.import_button.clicked.connect(self.import_selection)
        self.import_button.setIcon(Gui.getIcon(tool_icon("Sketcher_Intersection")))
        self.tree = _SketchTree()
        self.tree.deleteRequested.connect(editor.delete)
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setIconSize(QtCore.QSize(16, 16))
        self.tree.setSelectionMode(W.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setMinimumHeight(230)
        self.tree.itemSelectionChanged.connect(self.selection_changed)
        self.tree.itemClicked.connect(self.log_pick)
        self.tree.itemDoubleClicked.connect(self.double_click)
        self.ordered = _label()
        self.curve_method = self._curve_selector()
        self.icons = {key: Gui.getIcon(tool_icon(icon)) for key, icon in _ICONS.items()}
        self.constraint_icons = {k: Gui.getIcon(tool_icon(icon)) for k, _, _, icon in constraints.commands()}
        for widget in (self.status, self.hint, self.curve_method, self.construction, self.projected,
                       self.import_button, self.tree):
            layout.addWidget(widget)
        buttons = W.QGridLayout()
        self.captions = {
            self.construction: "Draw construction geometry",
        }
        for i, (name, action) in enumerate((
            ("Constrain…", lambda: constraints.apply(editor)),
            ("Measure…", self.measure),
            ("Construction", editor.toggle_construction),
            ("Delete", editor.delete),
            ("Transform (G)", editor.start_transform),
            ("Workplane", self.new_plane),
        )):
            button = W.QPushButton()
            if action == editor.start_transform:
                button.setIcon(Gui.getIcon(tool_icon("Std_TransformManip")))
            self.captions[button] = name
            button.clicked.connect(lambda checked=False, fn=action: self.run(fn))
            buttons.addWidget(button, i // 2, i % 2)
        layout.addLayout(buttons)
        details = W.QVBoxLayout(self.details)
        details.setContentsMargins(0, 0, 0, 0)
        details.addWidget(self.ordered)
        self.properties = Properties(self)
        details.addWidget(self.properties)
        self.plane_fields = PlaneFields(self)
        details.addWidget(self.plane_fields)
        self.groups = {}
        for name in ("References", "External", "Workplanes", "Entities", "Constraints", "Parameters"):
            group = W.QTreeWidgetItem(self.tree, [name])
            group.setFont(0, heading)
            group.setFlags(group.flags() & ~QtCore.Qt.ItemFlag.ItemIsSelectable)
            group.setExpanded(name in ("External", "Entities", "Constraints"))
            self.groups[name] = group
        self.rows = {}
        self._captions()
        self.main.languageChanged.connect(self._retranslate)

    def _captions(self):
        for widget, source in self.captions.items():
            widget.setText(tr(source))
        self.sync_projection()
        self.sync_import()
        self.sync_curve()

    def _curve_selector(self):
        box = W.QComboBox()
        box.setFocusPolicy(QtCore.Qt.NoFocus)
        box.activated.connect(lambda index: self.run(lambda: self.editor.start_tool(box.itemData(index))))
        return box

    def sync_curve(self):
        tool = self.editor.tool
        box = self.curve_method
        box.setVisible(tool in curves.TOOLS)
        if tool not in curves.TOOLS:
            return
        base = tool.removesuffix("3")
        box.clear()
        box.addItem(Gui.getIcon(tool_icon("Sketcher_Create" + base)),
                    tr("Center and rim point") if base == "Circle" else tr("Center and endpoints"), base)
        box.addItem(Gui.getIcon(tool_icon("Sketcher_Create3Point" + base)),
                    tr("Three rim points"), base + "3")
        box.setCurrentIndex(box.findData(tool))
        box.setToolTip(tr("M: switch mode"))

    def sync_import(self):
        picking = self.editor.tool in ("External", "Project")
        self.import_button.setText(tr("Import selection") if picking else tr("Reference external geometry"))

    def _retranslate(self):
        self.details.setWindowTitle(tr("Properties"))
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
            self._explicit_close = True

    def reject(self):
        if getattr(self, "_explicit_close", False):
            self.editor.finish()
            return True
        self.editor.escape()
        return self.editor.viewport.scene is None

    def accept(self):
        if self.editor.transform:
            self.editor.transform.confirm()
            return False
        self.editor.finish()
        return True

    def run(self, action):
        try:
            self.editor.clear_trial()
            action()
        except (ValueError, RuntimeError, ArithmeticError, SyntaxError) as exc:
            self.editor.report_error(exc)

    def set_construction(self, checked):
        self.editor.construction = checked

    def sync_projection(self):
        state = QtCore.Qt.CheckState
        mode = self.editor.projected
        with QtCore.QSignalBlocker(self.projected):
            self.projected.setTristate(self.editor.viewport.mode == "In Workplane")
            self.projected.setCheckState({None: state.PartiallyChecked, True: state.Checked,
                                          False: state.Unchecked}[mode])
        self.projected.setText(tr("Auto projection · point on line in 3D") if mode is None
                               else tr("Project constraints onto drawing plane"))
        self.projected.setToolTip(tr(
            "Automatic keeps point-on-line contact in 3D. Check to constrain the projection only. "
            "Uncheck for spatial constraints."))

    def set_projection(self, state):
        self.editor.projected = None if state == QtCore.Qt.PartiallyChecked else state == QtCore.Qt.Checked
        self.sync_projection()

    def import_selection(self):
        self.run(lambda: self.editor.external(self.editor.tool == "Project"))

    def measure(self):
        name, ok = W.QInputDialog.getText(
            self.main, tr("Measure selected points"), tr("Output property name"))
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
        planes = plane_names(data)
        labels = {v: tr("{0} axis", k) for k, v in data["axes"].items()}
        labels[data["origin"]] = tr("Origin")
        labels.update(planes)
        entities = {e["h"]: e for e in data["entities"]}
        paths = {}
        self.constraint_paths = {}

        def describe(row, key, fields):
            operands = dict.fromkeys(fields.get(k) for k in
                                     ("ptA", "ptB", "entityA", "entityB", "entityC", "entityD"))
            if fields.get("type") == slvs.SLVS_C_POINTS_COINCIDENT:
                operands = sorted(h for h in operands if h)
            # A dimension may reference an invisible helper line. Show its
            # actual tree operands instead of an unreachable private handle.
            axes = data.get("dimension_axes", {})
            visible = dict.fromkeys(p for h in operands if h
                                    for p in axes.get(str(h), {}).get("refs", [h]))
            lines = [paths[h] for h in visible if h in paths]
            self.constraint_paths[key] = lines
            row.setToolTip(0, "\n".join([row.text(0), *lines]))

        def add_entity(parent, h, suffix="", owner=None):
            kind = entities[h]["type"]
            text = labels[h] if h in labels else tr(_TYPES[kind])
            paths[h] = (paths[owner] + " / " if owner else "") + f"E{h} {text}"
            wp = entities[h].get("wrkpl")
            related = f" [{planes[wp]} (E{wp} {tr('Plane')})]" if wp else ""
            row = self._add(parent, f"E{h} {text}{related}{suffix}", "E", h)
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
                if item["external"]:
                    group = "External"
                elif entities[h]["type"] == slvs.SLVS_E_WORKPLANE:
                    group = "Workplanes"
                else:
                    group = "Entities"
                suffix = " · " + tr("construction") if item["construction"] and group == "Entities" else ""
                if group == "External":
                    if item.get("frozen"):
                        suffix += " · " + tr("Frozen")
                    suffix += " · " + item.get("source", item.get("link", ""))
                row = add_entity(self.groups[group], h, suffix)
                if item.get("frozen"):
                    row.setToolTip(0, tr("Source unavailable. Using the last solved position."))
                    row.setForeground(0, QtGui.QBrush(QtGui.QColor("#d18823")))
                for child in item["owned"]:
                    if child != h:
                        add_entity(row, child, owner=h)
            helpers = {h for axis in data.get("dimension_axes", {}).values() for h in axis["owned"]}
            for h, entity in entities.items():
                if ("E", h) not in self.rows and h not in helpers:
                    group = "Workplanes" if h in planes else "References"
                    add_entity(self.groups[group], h)
            for c in data["constraints"]:
                h, kind, wp = c["h"], c["type"], c.get("wrkpl")
                mode = data.get("dimension_modes", {}).get(str(h))
                labels_by_mode = {"radius": "Radius", "x": "Horizontal distance",
                                  "y": "Vertical distance", "arc_length": "Arc length"}
                title = tr(labels_by_mode[mode]) if mode in labels_by_mode else definitions.label(kind)
                text = f"C{h}   {title}"
                if definitions.dimension_type(kind):
                    text += " = " + rendering.label_text(c, planes, mode)
                elif wp:
                    text += f" [{planes.get(wp, wp)}]"
                elif kind == slvs.SLVS_C_PT_ON_LINE:
                    text += " [3D]"
                row = self._add(self.groups["Constraints"], text, "C", h)
                describe(row, h, c)
                if kind in self.constraint_icons:
                    row.setIcon(0, self.constraint_icons[kind])
            for name, spec in data["measurements"].items():
                if spec["kind"] == "dimension":
                    c = dict(spec["fields"], type=spec["type"], valA=spec["value"])
                    value = rendering.label_text(c, planes, spec["mode"])
                    row = self._add(self.groups["Constraints"], f"{name}   ({value})", "C", name)
                    describe(row, name, c)
                    row.setIcon(0, Gui.getIcon(tool_icon("Constraint_Dimension_Driven")))
            for p in data["params"]:
                self._add(self.groups["Parameters"], f"P{p['h']}   {p['val']:.7g}", None, None)
            for name, group in self.groups.items():
                group.setText(0, f"{tr(name)} ({group.childCount()})")
            for key in expanded.intersection(self.rows):
                self.rows[key].setExpanded(True)
        self.show_status()

    def log_pick(self, item, column):
        key = item.data(0, _ROLE)
        if key:
            inspection.log_pick(self.editor, *key)

    def selection_changed(self):
        # Preserve click order for constraints with directional operands.
        self.editor.clear_trial()
        keys = [row.data(0, _ROLE) for row in self.tree.selectedItems()]
        for group, handles in (("E", self.editor.selection), ("C", self.editor.selected_constraints)):
            chosen = [h for k, h in keys if k == group]
            handles[:] = [h for h in handles if h in chosen]
            handles.extend(h for h in chosen if h not in handles)
        self.editor._sync_selection()
        if self.editor.dimension is not None:
            self.editor.dimension.camera_changed()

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
        lines = [" → ".join(f"E{h}" for h in self.editor.selection)] if self.editor.selection else []
        for h in self.editor.selected_constraints:
            lines.append(h if isinstance(h, str) else f"C{h}")
            lines.extend(self.constraint_paths.get(h, ()))
        text = "\n".join(lines)
        if keys and keys[-1][0] == "E" and self.editor.viewport.scene is not None:
            info = inspection.describe(self.editor.viewport.scene.geo, keys[-1][1])
            text = "\n".join((text, *info))
        self.ordered.setText(text)
        self.ordered.setVisible(bool(keys))
        self.sync_properties()

    def sync_properties(self):
        if self.editor.viewport.scene is None:
            return
        enabled = self.editor.transform is None
        for widget in (self.tree, self.import_button, *self.captions):
            widget.setEnabled(enabled)
        self.projected.setEnabled(enabled and not self.editor.viewport.temporary)
        self.editor.viewport.selector.setEnabled(enabled)
        self.plane_fields.hide()
        self.properties.sync()
        e = self.editor
        if not e.tool and not e.selected_constraints and len(e.selection) <= 1:
            h = e.selection[0] if e.selection else e.viewport.plane
            if not e.selection and e.viewport.temporary:
                return
            if h in e.viewport.data["planes"].values():
                self.plane_fields.load(handle=h)
            elif any(item["h"] == h and not item["external"] for item in e.viewport.data["items"]):
                if e.viewport.scene.geo.entities[h]["type"] == slvs.SLVS_E_WORKPLANE:
                    self.plane_fields.load(handle=h)

    def new_plane(self):
        self.editor.cancel()
        self.plane_fields.load()
        self.properties.hide()

    def sync_transform(self):
        self.properties.sync_transform()

    def double_click(self, item, column):
        key = item.data(0, _ROLE)
        if key and key[0] == "C":
            self.run(lambda: self.editor.edit_dimension(key[1]))
        elif key and self.editor.obj.Proxy.entity(key[1])["type"] == slvs.SLVS_E_WORKPLANE:
            self.editor.viewport.set_plane(key[1])
