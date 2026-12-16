"""Context-sensitive Dimension tool. Only placement writes sketch records."""

from __future__ import annotations

from dataclasses import replace

import FreeCAD as App
from PySide6 import QtCore, QtGui

from .. import dimensions, external, slvs as s
from ..i18n import tr
from . import constraints

_PREFS = "User parameter:BaseApp/Preferences/Mod/Sketcher"
_SELECTABLE = (s.SLVS_E_POINT_IN_2D, s.SLVS_E_POINT_IN_3D, s.SLVS_E_LINE_SEGMENT,
               s.SLVS_E_CIRCLE, s.SLVS_E_ARC_OF_CIRCLE)


def _selection(data, handles):
    """Box selection can include multiple explicit endpoints at one junction."""
    from ..records import _components
    if len(handles) < 2:
        return list(handles)
    entities = {e["h"]: e for e in data["entities"]}
    connected = _components((c["ptA"], c["ptB"]) for c in data["constraints"]
                            if c["type"] == s.SLVS_C_POINTS_COINCIDENT
                            and (not c.get("wrkpl") or
                                 entities[c["ptA"]]["wrkpl"] == entities[c["ptB"]]["wrkpl"] == c["wrkpl"]))
    kept = {}
    for h in handles:
        kept.setdefault(connected.get(h, h), h)
    return list(kept.values())


def _choose(editor, handles, mode, cursor=None):
    return dimensions.choose(editor.viewport.data, handles, mode, editor.constraint_plane,
                             plane=editor.viewport.plane, cursor=cursor)


def _fixed(editor, handles):
    entities = editor.viewport.scene.geo.entities
    return bool(handles) and all(entities[h]["group"] == 1 for h in handles)


def _reference(proxy, candidate, offset, name=None):
    """Materialize direction helpers in the measurement's own undo step."""
    with proxy.batch(candidate.label):
        result = []
        for i, (kind, fields) in enumerate(dimensions.materialize(proxy, candidate)):
            mode = ("x", "y")[i % 2] if candidate.mode == "lock" else candidate.mode
            result.append(proxy.add_reference_dimension(
                kind, fields, name=name, mode=mode, offset=offset[i] if offset and i < len(offset) else None))
        return result


def _place(editor, candidate, offset=None):
    """Import pending external operands only after the user confirms the dialog."""
    def commit(choice, reference=False, **options):
        proxy = editor.obj.Proxy
        with proxy.batch(choice.label):
            if editor.dimension:
                editor.dimension.commit_external()
            if reference:
                return _reference(proxy, choice, offset, **options)
            return dimensions.commit(proxy, choice, offset=offset, **options)

    if _fixed(editor, editor.selection):
        return commit(candidate, reference=True)
    if candidate.value is None or not App.ParamGet(_PREFS).GetBool("ShowDialogOnDistanceConstraint", True):
        return commit(candidate)
    values, names, expressions = [], [], []
    mode = candidate.mode
    parts = list(candidate.parts)
    for i in reversed(range(len(candidate.parts))):
        kind, fields = candidate.parts[i]
        display_mode = ("x", "y")[i % 2] if mode == "lock" else mode
        options = constraints._options(editor, kind, dict(fields), mode=display_mode,
                                       allow_reference=len(parts) == 1)
        if options is None:
            return []
        edited, name, expression, chosen, reference = options
        if chosen != display_mode:
            candidate = _choose(editor, editor.selection, chosen)
            mode = chosen
            parts = list(candidate.parts)
        if "other" in edited:
            # The angle dialog permits reversing the selected direction.
            parts[i] = kind, dict(fields, other=edited["other"])
        if reference:
            return commit(replace(candidate, parts=tuple(parts)), reference=True, name=name or None)
        values.insert(0, dimensions.display_value(chosen, edited["valA"]))
        names.insert(0, name or None)
        expressions.insert(0, expression or None)
    return commit(replace(candidate, parts=tuple(parts)), value=values,
                  name=names, expression=expressions)


def dedicated(editor, mode):
    """A preselected toolbar operation opens its datum dialog immediately."""
    selected = _selection(editor.data, editor.selection)
    editor.cancel()
    if not selected:
        editor.start_dimension(mode)
        return
    try:
        candidate = _choose(editor, selected, mode)
    except ValueError:
        editor.start_dimension(mode)
        return
    editor.selection[:] = selected
    if _place(editor, candidate):
        editor.select(0)
        editor.refresh()


class DimensionTool:
    """A staged Sketcher-like selection and a screen-space datum preview."""

    def __init__(self, editor, mode=None):
        self.editor, self.mode = editor, mode
        self.view = editor.viewport
        self.index = 0
        self.current = None
        self._selection = None
        self._last_hint = None
        self._preview = self._source = self._attempt = None
        self.picks = []
        self.staged = None
        self._pos = QtCore.QPointF(self.view.widget.mapFromGlobal(QtGui.QCursor.pos()))
        if not self.view.widget.rect().contains(self._pos.toPoint()):
            self._pos = QtCore.QPointF(self.view.widget.rect().center())
        selected = _selection(self.view.data, editor.selection)
        if not self._accepts(selected):
            selected = []
        self._set_selection(selected)
        self.hover(self._pos)

    def _discard_external(self):
        if self.staged is None:
            return
        transient = {h for item in self.staged["items"][-len(self.picks):] for h in item["owned"]}
        self.editor.selection[:] = [h for h in self.editor.selection if h not in transient]
        self.staged = None
        self.picks.clear()
        self.view.refresh()

    def pick_external(self, pos, hit):
        """Resolve a native getObjectInfo hit, retaining its assembly instance path."""
        if not hit or hit.get("Document") != self.editor.doc.Name:
            return False
        if not hit.get("Component", "").startswith(("Vertex", "Edge")):
            return False
        source = hit.get("ParentObject") or self.editor.doc.getObject(hit["Object"])
        if not source or hit["Object"] == self.editor.obj.Name:
            return False
        name = hit.get("SubName") or hit["Component"]
        self._restore()
        picks = [*self.picks, (source, name)]
        try:
            draft, handles = self.editor.obj.Proxy.preview_external(picks)
        except external.Unsupported:
            self._hint("This selection does not support the active dimension.")
            return True
        handle = handles[-1]
        self.view.refresh(draft)
        if not self._accepts([*self.editor.selection, handle]):
            self.view.refresh()
            self._hint("This selection does not support the active dimension.")
            return True
        self.picks, self.staged = picks, draft
        self.click(pos, handle)
        return True

    def commit_external(self):
        if self.staged is None:
            return
        proxy = self.editor.obj.Proxy
        for (source, name), item in zip(self.picks, self.staged["items"][-len(self.picks):]):
            if not set(item["owned"]).intersection(self.editor.selection):
                raise ValueError(tr("Reselect the external geometry."))
            if proxy.add_external(source, [name]) != [item["h"]]:
                raise ValueError(tr("Cannot apply a stale dimension preview"))

    def _accepts(self, handles):
        if not handles:
            return True
        entities = self.view.scene.geo.entities
        if any(h not in entities or entities[h]["type"] not in _SELECTABLE for h in handles):
            return False
        if len(handles) == 1:
            # An origin or a reference axis can still be the first operand.
            return True
        if self.mode == "angle" and len(handles) == 2 and all(
            entities[h]["type"] in (s.SLVS_E_POINT_IN_3D, s.SLVS_E_POINT_IN_2D)
            for h in handles
        ):
            # The next point completes a three-point angle.
            return True
        try:
            return bool(self._choices(handles, None))
        except ValueError:
            return False

    def _choices(self, handles, cursor):
        if not handles:
            return []
        if self.mode:
            return [_choose(self.editor, handles, self.mode, cursor)]
        data = self._source if self.view.data is self._preview else self.view.data
        choices = dimensions.candidates(data, handles, self.editor.constraint_plane,
                                        plane=self.view.plane, cursor=cursor)
        if _fixed(self.editor, handles):
            return [c for c in choices if c.value is not None]
        return choices

    def _restore(self):
        if self._preview is not None and self.view.data is self._preview:
            self.view.refresh(self._source)
        self._preview = self._source = self._attempt = None

    def _preview_shape(self):
        # Only solve on a change of operands or M mode. Moving the label
        # reuses that same solution. Selection and Undo can replace view.data.
        if self.current.value is not None:
            self._restore()
            return
        if self.view.data is self._preview and self.current == self._attempt:
            return
        self._restore()
        self._source = self.view.data
        self._attempt = self.current
        self._preview = dimensions.preview(self._source, self.current)
        self.view.refresh(self._preview)

    def camera_changed(self):
        self.hover(self._pos)

    def _set_selection(self, handles):
        self.editor.selection[:] = handles
        self.editor.selected_constraints.clear()
        self.editor._sync_selection()

    def _hint(self, *hint):
        if hint != self._last_hint:
            self.editor.message(*hint)
            self._last_hint = hint

    def hover(self, pos, handle=0):
        """Hover is preselection only. The existing operands own the preview."""
        self._pos = QtCore.QPointF(pos)
        selection = tuple(self.editor.selection)
        if self._selection != selection:
            self.index = 0
            self._selection = selection
        self.view._highlight(handle)
        try:
            choices = self._choices(selection, self.view._position(pos) if selection else None)
        except ValueError:
            choices = []
        if not choices:
            self._restore()
            self.current = None
            self.view.labels.clear_dimension()
            if self.mode:
                self._hint("Select geometry for {0}.", dimensions.LABELS[self.mode])
            else:
                self._hint("Pick the next point or edge." if selection else "Pick a point or edge.")
            return
        self.index %= len(choices)
        self.current = choices[self.index]
        try:
            self._preview_shape()
        except (ValueError, RuntimeError, ArithmeticError) as error:
            self._restore()
            self.view.labels.clear_dimension()
            self._hint("Cannot preview {0}. {1}", self.current.label, str(error))
            return
        self.view.labels.preview_dimension(self.current, self._pos, self.view.drawing_frame,
                                           reference=_fixed(self.editor, selection))
        if len(choices) > 1:
            other = choices[(self.index + 1) % len(choices)]
            self._hint("{0} · Pick another point or edge, or click empty space to finish. M switches to {1}.",
                       self.current.label, other.label)
        else:
            self._hint("{0} · Click empty space to finish.", self.current.label)

    def cycle(self):
        if not self.mode and self.current is not None:
            self.index += 1
            self.hover(self._pos)

    def click(self, pos, handle=0):
        self.editor.clear_trial()
        self._last_hint = None
        if handle:
            handles = list(self.editor.selection)
            if handle in handles:
                if self.staged and any(handle in item["owned"] for item in self.staged["items"][-len(self.picks):]):
                    self._reset()
                    return
                handles.remove(handle)
            else:
                handles.append(handle)
                if not self._accepts(handles):
                    self._hint("This selection does not support the active dimension.")
                    return
            self._set_selection(handles)
            self.hover(pos, handle)
            return
        self.hover(pos)
        if self.current is None:
            return
        offsets = self.view.labels.preview_offsets()
        self._restore()
        try:
            _place(self.editor, self.current, offsets)
        except (ValueError, RuntimeError, ArithmeticError) as error:
            self.editor.report_error(error)
            return
        self._reset()
        self.editor.refresh()
        if not App.ParamGet(_PREFS).GetBool("ContinuousCreationMode", True):
            self.editor.cancel()

    def _reset(self):
        self._restore()
        self._discard_external()
        self.current = self._selection = None
        self.index = 0
        self._set_selection([])
        self.hover(self._pos)

    def escape(self):
        if not self.editor.selection:
            return False
        self._reset()
        return True

    def close(self):
        if self.view.scene is not None:
            self._restore()
            self._discard_external()
            self.view.labels.clear_dimension()
            self.view._highlight(0)
        self.current = None
