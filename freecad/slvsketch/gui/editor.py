"""One transient edit session per FreeCAD GUI, with per-operation undo."""

import math

import FreeCAD as App
import FreeCADGui as Gui
from PySide6 import QtCore, QtWidgets

from .. import preferences, shape
from ..i18n import tr
from . import constraints, curves
from .interaction import Viewport
from .task_panel import TaskPanel


_active = None
_STEPS = {
    "Point": ("point",),
    "Line": ("start", "end"),
    "Polyline": ("start", "next point"),
    "Rectangle": ("corner", "opposite corner"),
    "Circle": ("center", "radius point"),
    "Arc": ("center", "start", "end"),
    "Circle3": ("first point", "second point", "third point"),
    "Arc3": ("start", "end", "third point"),
    "Cubic": ("start", "first control point", "second control point", "end"),
}


def active():
    return _active


def begin(obj):
    global _active
    if _active is not None or Gui.Control.activeDialog():
        return None
    edit = _active = Editor(obj)
    try:
        edit.open()
    except Exception:
        edit.close()
        raise
    return edit


def _native_selection(doc):
    # Preserve App::Link and container paths through a non-resolving selection.
    return [(s.Object, list(s.SubElementNames))
            for s in Gui.Selection.getSelectionEx(doc.Name, 0)]


class Editor:
    def __init__(self, obj):
        self.obj, self.doc = obj, obj.Document
        self.gui_doc = Gui.getDocument(self.doc.Name)
        self.tool = self.viewport = self.panel = None
        self.dimension = None
        self.points = []
        self._snaps = []
        self.selection, self.selected_constraints = [], []
        self.construction = False
        self.projected = False
        self._selection = _native_selection(self.doc)
        self._observing = False
        self._pending = False
        self._display = None
        self._mdi = None
        self._rejected_records = None
        self._rejected_handles = set()
        self._hint = ("", ())

    @property
    def data(self):
        return self.obj.Proxy.data()

    @property
    def constraint_plane(self):
        return self.viewport.plane if self.projected is not False else 0

    def constraint_frame(self, kind, fields):
        """Keep actual point/line contact unless projection was explicitly selected."""
        from .. import slvs
        if kind != slvs.SLVS_C_PT_ON_LINE or self.projected is not None:
            return self.constraint_plane
        entities = self.viewport.scene.geo.entities
        line = entities[fields["entityA"]]
        pts = (fields["ptA"], *line["point"][:2])
        plane = entities[pts[0]].get("wrkpl", 0)
        return plane if all(entities[h].get("wrkpl", 0) == plane for h in pts) else 0

    @property
    def failed_constraints(self):
        return set(self.obj.FailedConstraints) | self._rejected_handles

    def clear_trial(self):
        if self._rejected_records is None:
            return
        self._rejected_records = None
        self._rejected_handles.clear()
        self.message("")
        if self.ensure_panel():
            self.panel.show_status()
        self.viewport.refresh()

    def report_error(self, error):
        """Keep rejected operations out of the document and its undo history."""
        if not self.ensure_panel():
            return
        self.clear_trial()
        self._rejected_records = self.obj.Records
        reported = set(getattr(error, "failed", ()))
        if reported:
            self._rejected_handles = reported.intersection(c["h"] for c in self.data["constraints"])
            self.viewport.refresh()
            self.panel.show_status()
        self.message("Edit rejected. {0}", str(error))

    def open(self):
        Gui.Selection.clearSelection()
        # Hide the committed shape while Coin displays the working copy. Setting
        # the Visibility property here would persist a hidden object on save.
        switch = self.obj.ViewObject.SwitchNode
        self._display = switch.whichChild.getValue()
        switch.whichChild.setValue(-1)
        self.viewport = Viewport(self)
        self.viewport.start()
        self._show_panel()
        App.addDocumentObserver(self)
        self._observing = True
        self._mdi = Gui.getMainWindow().findChild(QtWidgets.QMdiArea)
        if self._mdi is not None:
            self._mdi.subWindowActivated.connect(self._view_activated)
        self.refresh()
        self.message("Choose a drawing tool or select geometry. Ctrl-click to add an operand.")

    def _show_panel(self):
        self.panel = TaskPanel(self)
        self.panel.form.destroyed.connect(self._panel_destroyed)
        Gui.Control.showDialog(self.panel, self.gui_doc)

    def _panel_destroyed(self, *_):
        # FreeCAD can close the task dialog independently of the 3D edit.
        # Let its native teardown finish before asking for another dialog.
        if active() is self:
            QtCore.QTimer.singleShot(0, self.ensure_panel)

    def ensure_panel(self):
        if self.panel is not None and self.panel.form is not None:
            return True
        if (active() is not self or self.doc != App.ActiveDocument
                or Gui.Control.activeDialog(self.gui_doc)):
            return False
        editing = self.gui_doc.getInEdit()
        if editing is None or editing.Object != self.obj:
            return False
        self._show_panel()
        self.panel.refresh(self.data)
        self.panel.sync_selection()
        self.refresh_hint()
        return True

    def finish(self):
        if active() is self:
            self.gui_doc.resetEdit()

    def _view_activated(self, window):
        if window is not None and not window.isAncestorOf(self.viewport.graphics):
            self.finish()

    def slotActivateDocument(self, doc):
        if doc != self.doc:
            self.finish()

    def close(self):
        global _active
        if _active is not self:
            return
        _active = None
        if self._observing:
            App.removeDocumentObserver(self)
        if self._mdi is not None:
            self._mdi.subWindowActivated.disconnect(self._view_activated)
        try:
            if self.dimension is not None:
                self.dimension.close()
                self.dimension = None
            if self.viewport is not None:
                self.viewport.close()
        finally:
            if self.panel and self.panel.form and Gui.Control.activeDialog(self.gui_doc):
                Gui.Control.closeDialog(self.gui_doc)
            if self._display is not None:
                try:
                    self.obj.ViewObject.SwitchNode.whichChild.setValue(self._display)
                except (ReferenceError, RuntimeError, AttributeError):
                    pass  # FreeCAD may have already destroyed the view provider.
            if self.doc == App.ActiveDocument:
                Gui.Selection.clearSelection()
                for obj, names in self._selection:
                    try:
                        for name in names or [""]:
                            Gui.Selection.addSelection(obj, name)
                    except (ReferenceError, RuntimeError):
                        pass  # The selected object may have been removed during editing.

    def slotRecomputedDocument(self, doc):
        if doc == self.doc and not self._pending and active() is self:
            self._pending = True
            QtCore.QTimer.singleShot(0, self._sync)

    slotUndoDocument = slotRecomputedDocument
    slotRedoDocument = slotRecomputedDocument

    def _sync(self):
        if active() is self and self._pending:
            self.refresh()

    def slotDeletedDocument(self, doc):
        if doc == self.doc:
            self.close()

    def slotDeletedObject(self, obj):
        if obj == self.obj:
            self.close()

    def refresh(self):
        self._pending = False
        if self._rejected_records is not None and self.obj.Records != self._rejected_records:
            self.clear_trial()
        if self.dimension is not None and self.dimension.staged is not None:
            # A recompute may have changed a picked source or reassigned handles.
            self.dimension.escape()
        data = self.data
        for selected, field in ((self.selection, "entities"), (self.selected_constraints, "constraints")):
            current = {record["h"] for record in data[field]}
            if field == "constraints":
                current.update(data["measurements"])
            selected[:] = [h for h in selected if h in current]
            if field == "entities" and any(h and h not in current for h in self._snaps):
                self.cancel()
        self.obj.ViewObject.SwitchNode.whichChild.setValue(-1)
        self.viewport.refresh(data)
        if self.ensure_panel():
            self.panel.refresh(data)
        self._sync_selection()
        if self.dimension is not None:
            self.dimension.camera_changed()

    def _sync_selection(self):
        self.viewport.set_selection(self.selection, self.selected_constraints)
        if self.ensure_panel():
            self.panel.sync_selection()

    def _select(self, target, handle, ctrl):
        self.clear_trial()
        if not ctrl or not handle:
            self.selection.clear()
            self.selected_constraints.clear()
        if handle:
            if handle in target:
                target.remove(handle)
            else:
                target.append(handle)
        self._sync_selection()

    def select(self, handle, ctrl=False):
        self._select(self.selection, handle, ctrl)

    def select_constraint(self, handle, ctrl=False):
        self._select(self.selected_constraints, handle, ctrl)

    def edit_dimension(self, handle):
        self.clear_trial()
        if isinstance(handle, str):
            self.message("Reference dimensions are read-only.")
            return False
        return constraints.edit(self, handle)

    def message(self, text, *args):
        self._hint = text, args
        self.refresh_hint()

    def refresh_hint(self):
        if self.panel and self.panel.form:
            text, args = self._hint
            values = [tr(arg) if isinstance(arg, str) else arg for arg in args]
            self.panel.hint.setText(tr(text, *values))

    def mode_changed(self):
        # None is automatic. A drawing plane alone does not request projected contact.
        self.projected = None if self.viewport.mode == "In Workplane" else False
        if self.ensure_panel():
            self.panel.sync_projection()
        self.cancel()

    def start_dimension(self, mode=None):
        from .dimension import DimensionTool
        self.cancel()
        self.selected_constraints.clear()
        self.tool = "Dimension"
        self.viewport.set_tool(self.tool)
        try:
            self.dimension = DimensionTool(self, mode)
        except Exception:
            self.cancel()
            raise

    def escape(self):
        """Cancel a pick/operation first. Only an idle Esc may leave editing."""
        if self.dimension is not None and self.dimension.escape():
            return
        if self.tool or self.viewport.axis:
            self.cancel()
        elif preferences.leave_with_escape():
            self.finish()
        else:
            self.select(0)

    def start_tool(self, tool):
        self.cancel()
        self.select(0)
        self.tool = tool
        self.viewport.set_tool(tool)
        self.panel.sync_curve()
        self._prompt()

    def cancel(self):
        self.clear_trial()
        if self.dimension is not None:
            self.dimension.close()
            self.dimension = None
        if self.tool in ("External", "Project"):
            # A canceled import must not become a preselection for the next command.
            Gui.Selection.clearSelection(self.doc.Name)
        self.tool = None
        self.points.clear()
        self._snaps.clear()
        self.viewport.clear_axis()
        self.viewport.set_preview()
        self.viewport.set_tool(None)
        if self.ensure_panel():
            self.panel.sync_import()
            self.panel.sync_curve()
        self.message("Select geometry or start a drawing tool.")

    def _prompt(self):
        stage = _STEPS[self.tool][len(self.points)]
        self.message("{0} · Choose {1}. X/Y/Z locks direction. Esc ends the tool.",
                     self.tool.removesuffix("3"), stage)

    def moved(self, point, snap=None):
        if self.tool in _STEPS:
            self.viewport.preview(self.tool, self.points, point)

    def clicked(self, point, snap=None):
        if self.tool not in _STEPS:
            return
        self.clear_trial()
        if self.tool in curves.TOOLS and len(self.points) == 1 and math.dist(point, self.points[0]) < 1e-7:
            self.message("Choose a point away from the first point.")
            return
        self.points.append(tuple(point))
        self._snaps.append(snap)
        if self.tool == "Polyline" and snap and self.viewport.mode == "Free 3D":
            self.viewport.translate_plane(point)
        if len(self.points) < len(_STEPS[self.tool]):
            self._prompt()
            return
        try:
            result = self._draw()
        except (ValueError, RuntimeError, ArithmeticError) as exc:
            self.points.pop()
            self._snaps.pop()
            self.report_error(exc)
            return
        self.points.clear()
        self._snaps.clear()
        if self.tool == "Polyline":
            # Connect each segment by a native coincidence, retaining separate IDs.
            last = self.obj.Proxy.endpoints(result)[1]
            self.points.append(shape.point(self.data, last))
            self._snaps.append(last)
        self.viewport.set_preview()
        self.refresh()
        if self.tool in curves.TOOLS and not App.ParamGet(
                "User parameter:BaseApp/Preferences/Mod/Sketcher").GetBool("ContinuousCreationMode", True):
            self.cancel()
            return
        self._prompt()

    def _draw(self):
        proxy = self.obj.Proxy
        args = [h or pt for pt, h in zip(self.points, self._snaps)]
        plane = self.viewport.plane if self.viewport.mode == "In Workplane" else 0
        with proxy.batch("SlvSketch " + tr(self.tool.removesuffix("3"))):
            if self.tool in ("Arc", "Arc3", "Rectangle"):
                plane = self.viewport.plane
            options = dict(wrkpl=plane, construction=self.construction)
            if self.tool in ("Line", "Polyline"):
                line = proxy.add_line(*args, **options)
                self.viewport.hints.apply_line(proxy, line)
                return line
            if self.tool == "Point":
                result = proxy.add_point(*args, **options)
            elif self.tool == "Rectangle":
                result = proxy.add_rectangle(*args, **options)
            elif self.tool in curves.TOOLS:
                result = curves.add(self, args, options)
            elif self.tool == "Cubic":
                return proxy.add_cubic(args, **options)
            else:
                raise ValueError("Unknown drawing tool")
            self.viewport.hints.apply_shape(proxy, result)
            return result

    def intersection(self):
        if len(self.selection) != 2:
            raise ValueError("Select two crossing lines.")
        h = self.obj.Proxy.add_intersection(*self.selection, construction=self.construction)
        self.refresh()
        self.select(h)

    def split(self):
        if len(self.selection) != 2:
            raise ValueError("Select a line followed by a point on the line.")
        h = self.obj.Proxy.split_line(*self.selection)
        self.refresh()
        self.select(h)

    def delete(self):
        self.clear_trial()
        if not (self.selection or self.selected_constraints):
            self.message("Select the geometry or constraints to delete.")
            return
        try:
            self.obj.Proxy.delete(self.selection, constraints=self.selected_constraints)
        except (ValueError, RuntimeError) as exc:
            self.report_error(exc)
            return
        self.refresh()

    def toggle_construction(self):
        if self.selection:
            selected = [i for i in self.data["items"] if set(self.selection).intersection(i["owned"])]
            if not selected:
                raise ValueError("Select editable sketch geometry.")
            self.obj.Proxy.set_construction([i["h"] for i in selected],
                                            not all(i["construction"] for i in selected))
            self.refresh()
        else:
            self.panel.construction.toggle()

    def external(self, project=False):
        """Allow native subelement selection while the preview is active."""
        selected = []
        for source, names in _native_selection(self.doc):
            if source == self.obj:
                continue
            if not names:
                # Tree selection of a standalone Part point or edge supplies
                # only the object. Never guess a subelement of a compound.
                part = getattr(source, "Shape", None)
                if part is None or part.isNull() or part.ShapeType not in ("Vertex", "Edge"):
                    continue
                names = [part.ShapeType + "1"]
            selected.append((source, names))
        if not selected:
            self.start_external(project)
            return
        plane = self.viewport.plane if project else 0
        count = 0
        with self.obj.Proxy.batch("Project geometry" if project else "Reference geometry"):
            for source, names in selected:
                count += len(self.obj.Proxy.add_external(source, names, project=plane))
        if self.tool not in ("External", "Project"):
            Gui.Selection.clearSelection(self.doc.Name)
        self.cancel()
        self.refresh()
        skipped = sum(len(names) for _, names in selected) - count
        if skipped:
            self.message("Imported {0}. Skipped {1} unsupported selections.", count, skipped)
        elif count == 1:
            self.message("Imported 1 external reference.")
        else:
            self.message("Imported {0} external references.", count)

    def start_external(self, project):
        self.cancel()
        self.select(0)
        self.tool = "Project" if project else "External"
        self.viewport.set_tool(self.tool)
        self.panel.sync_import()
        self.message("Select external vertices, edges or a planar face, then click Import selection.")
