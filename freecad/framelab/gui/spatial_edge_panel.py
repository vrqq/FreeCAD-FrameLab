"""Continuous selection task for independently committed spatial edges."""

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore, QtGui as QtWidgets
from Part import OCCError as PartError

from .panels import Panel
from ..core.spatial_edge import (MODES, SpatialEdge, apply_spatial_edges,
                                 input_links, normalize_inputs, mode_errors, is_container, spatial_edge_shape)
from ..core.feature import placement_key
from ..misc.resources import as_icon

_panel = None
_filter = None
DESCRIPTIONS = {
    'OffsetEdge': 'Copy one sketch edge to target planes, or sketch edges to one target plane, without rotation',
    'NewProjectedLine': 'Four sketch vertices: projection pair 1, then projection pair 2',
    'TrimEdgeB': 'Keep the edge segment between two vertices lying on it',
    'EdgeTranslateB': 'Copy the edge with its start at each selected vertex',
    'EdgeTranslateE': 'Copy the edge with its end at each selected vertex',
    'NewLine': 'Connect two vertices directly inside the active container',
}


class InputList(QtWidgets.QListWidget):
    reordered = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.dragging = False
        self._press = None
        self._drag_item = None

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self._press = event.pos()
            self._drag_item = self.itemAt(event.pos())
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_item is not None and event.buttons() & QtCore.Qt.LeftButton:
            if (event.pos()-self._press).manhattanLength() >= QtWidgets.QApplication.startDragDistance():
                self.dragging = True
                self.viewport().setCursor(QtCore.Qt.ClosedHandCursor)
            if self.dragging:
                target = self.itemAt(event.pos())
                row = self.row(target) if target else (0 if event.pos().y() < 0 else self.count()-1)
                source = self.row(self._drag_item)
                if source != row:
                    self.insertItem(row, self.takeItem(source))
                    self.setCurrentItem(self._drag_item)
                    self.scrollToItem(self._drag_item)
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        moved = self.dragging
        if event.button() == QtCore.Qt.LeftButton:
            self.dragging = False
            self._press = self._drag_item = None
            self.viewport().unsetCursor()
        super().mouseReleaseEvent(event)
        if moved:
            self.reordered.emit()


class ModeButton(QtWidgets.QPushButton):
    previewed = QtCore.Signal(str)

    def __init__(self, mode):
        super().__init__(mode)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)

    def enterEvent(self, event):
        self.previewed.emit(self.text())
        super().enterEvent(event)

    def focusInEvent(self, event):
        self.previewed.emit(self.text())
        super().focusInEvent(event)


class ShapePreview:
    """Unpickable scene-only geometry; never creates document objects or undo steps."""
    def __init__(self):
        self.root = self.scene = self.shape = None

    def clear(self):
        if self.scene is not None and self.root is not None:
            self.scene.removeChild(self.root)
        self.root = self.scene = self.shape = None

    def show(self, shape, view):
        from pivy import coin
        self.clear()
        source = coin.SoInput()
        # SoInput borrows its buffer; retain the Python string while parsing.
        inventor = shape.writeInventor(Mode=1)
        source.setBuffer(inventor)
        geometry = coin.SoDB.readAll(source)
        if geometry is None:
            raise ValueError('Cannot display the preview geometry')
        root = coin.SoSeparator()
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        root.addChild(pick)
        color = coin.SoMaterial()
        color.diffuseColor = (1.0, 0.65, 0.1)
        color.setOverride(True)
        root.addChild(color)
        style = coin.SoDrawStyle()
        style.lineWidth = 3
        style.linePattern = 0xF0F0
        style.setOverride(True)
        root.addChild(style)
        root.addChild(geometry)
        self.scene = view.getSceneGraph()
        self.scene.addChild(root)
        self.root, self.shape = root, shape


class InputPickFilter(QtCore.QObject):
    """Append viewport picks after native selection, preserving repeated clicks."""
    def __init__(self, panel):
        super().__init__(panel.form)
        self.panel = panel
        self.start = None

    def eventFilter(self, watched, event):
        if event.type() not in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease):
            return False
        panel = self.panel
        if (not panel._observing or App.ActiveDocument != panel.doc or
                not watched.inherits('QOpenGLWidget')):
            return False
        if event.button() != QtCore.Qt.LeftButton:
            self.start = None
            return False
        position = event.pos()
        if event.type() == QtCore.QEvent.MouseButtonPress:
            self.start = position
            return False
        start, self.start = self.start, None
        if (start is None or (position-start).manhattanLength() > 3 or
                event.modifiers() & (QtCore.Qt.AltModifier | QtCore.Qt.ShiftModifier)):
            return False
        view = Gui.activeDocument().activeView()
        hit = picked_input(view, (position.x(), watched.height()-position.y()-1))
        if not panel._hit_inputs(hit):
            return False
        # Let navigation receive the release, but ignore its replacement of
        # native selection until the task's ordered picks are re-highlighted.
        panel._changing_selection = True

        def append():
            try:
                if panel._observing and App.ActiveDocument == panel.doc:
                    panel._append_hit(hit)
            finally:
                panel._changing_selection = False

        QtCore.QTimer.singleShot(0, append)
        return False


def picked_input(view, position):
    """Match native vertex/edge priority within the frontmost view provider."""
    from pivy import coin
    hits = view.getObjectsInfo(position) or []
    if not hits:
        return None
    first = best = hits[0]

    def owner(hit):
        return hit.get('Document'), hit.get('ParentObject', hit.get('Object'))

    def priority(hit):
        name = hit.get('Component', '')
        return 3 if name.startswith('Vertex') else 2 if name.startswith('Edge') else 1

    point = coin.SbVec3f(first['x'], first['y'], first['z'])
    for hit in hits[1:]:
        if owner(hit) != owner(first):
            break
        candidate = coin.SbVec3f(hit['x'], hit['y'], hit['z'])
        # SoFCUnifiedSelection uses the same priority and squared tolerance.
        if priority(hit) > priority(best) and point.equals(candidate, 0.2):
            best = hit
    return best


def active_container():
    if App.ActiveDocument is None or Gui.activeDocument() is None:
        return None
    view = Gui.activeDocument().activeView()
    for role in ('pdbody', 'part', 'assembly'):
        obj = view.getActiveObject(role)
        if is_container(obj) and obj.Document == App.ActiveDocument:
            return obj
    return None


def selected_inputs():
    # getSelectionEx groups by object and loses interleaved projection pairs.
    # getCompleteSelection retains the original selection-event order.
    result = []
    for selection in Gui.Selection.getCompleteSelection():
        for name in selection.SubElementNames or ['']:
            try:
                result.extend(normalize_inputs([(selection.Object, name)]))
            except (ValueError, RuntimeError, AttributeError, PartError):
                continue
    return result


class SpatialEdgePanel(Panel):
    def __init__(self, edge=None):
        super().__init__('FrameLab — SpatialEdgeMaker')
        self.doc = edge.Document if edge else App.ActiveDocument
        self.edge = None
        self.links = []
        self._observing = False
        self._changing_selection = False
        self._view = None
        self._pick_filter = InputPickFilter(self)
        self._preview_mode = str(edge.Mode) if edge else None
        self._preview_key = None
        self.preview_shape = ShapePreview()
        self.layout.setRowWrapPolicy(QtWidgets.QFormLayout.DontWrapRows)
        self.container_label, self.edge_label = QtWidgets.QLabel(), QtWidgets.QLabel()
        for label in (self.container_label, self.edge_label):
            label.setWordWrap(True)
        self.layout.addRow('Active container', self.container_label)
        self.layout.addRow('Active edge', self.edge_label)
        header = QtWidgets.QHBoxLayout()
        header.addWidget(QtWidgets.QLabel('Selected inputs'))
        header.addStretch()
        for label, action in (('Remove input', self.remove_input), ('Clear inputs', self.clear_inputs)):
            button = QtWidgets.QPushButton(label)
            button.clicked.connect(action)
            header.addWidget(button)
        self.layout.addRow(header)
        self.inputs = InputList()
        self.inputs.setMinimumHeight(125)
        self.inputs.setToolTip('Click edges or vertices in the 3D view to append inputs, including repeats. Drag rows to reorder.')
        self.inputs.reordered.connect(self._inputs_reordered)
        self.layout.addRow(self.inputs)
        self.preview = QtWidgets.QCheckBox('Preview')
        self.preview.setChecked(True)
        self.preview.setToolTip('Hover or focus an enabled mode button to preview that operation.')
        self.preview.toggled.connect(self.refresh)
        self.preview_label = QtWidgets.QLabel()
        preview_row = QtWidgets.QHBoxLayout()
        preview_row.addWidget(self.preview)
        preview_row.addWidget(self.preview_label, 1)
        self.layout.addRow(preview_row)
        self.buttons = {}
        for mode in MODES:
            button = ModeButton(mode)
            button.clicked.connect(lambda checked=False, value=mode: self.apply(value))
            button.previewed.connect(self._set_preview_mode)
            self.layout.addRow(button)
            self.buttons[mode] = button
        self.layout.addRow(self.message)
        self.form.destroyed.connect(self.dispose)
        self.timer = QtCore.QTimer(self.form)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.refresh)
        if edge:
            self.load_edge(edge)
        else:
            self.links = selected_inputs()
            self.refresh()
        Gui.Selection.addObserver(self)
        App.addDocumentObserver(self)
        self._observing = True
        QtWidgets.QApplication.instance().installEventFilter(self._pick_filter)
        self.timer.start()

    def getStandardButtons(self):
        close = QtWidgets.QDialogButtonBox.Close
        return int(getattr(close, 'value', close))

    def load_edge(self, edge):
        if not isinstance(getattr(edge, 'Proxy', None), SpatialEdge):
            raise ValueError('Select a SpatialEdgeMaker edge')
        if edge.Document != self.doc:
            raise ValueError('Finish the current document before editing an edge in another document')
        self.edge = edge
        parent = edge.getParentGeoFeatureGroup()
        if not is_container(parent):
            raise ValueError('Place the spatial edge in a Body or Part before editing')
        view = Gui.getDocument(self.doc.Name).activeView()
        body = parent if parent.isDerivedFrom('PartDesign::Body') else None
        view.setActiveObject('pdbody', body)
        view.setActiveObject('part', body.getParentGeoFeatureGroup() if body else parent)
        try:
            self.links = input_links(edge)
            self._reselect()
        except Exception as error:
            self.links = []
            self.message.setText(str(error))
        self.refresh()

    def _container(self):
        return self.edge.getParentGeoFeatureGroup() if self.edge else active_container()

    def refresh(self):
        if App.listDocuments().get(self.doc.Name) != self.doc:
            self.reject()
            return
        try:
            parent = self._container()
            self.container_label.setText(parent.Label+' ('+parent.Name+')' if parent else 'Activate a Body or Part')
            self.edge_label.setText(self.edge.Label+' ('+self.edge.Name+')' if self.edge else 'New edge')
            row = self.inputs.currentRow()
            from ..core.subelements import display_name
            labels = [str(i+1)+'. '+obj.Label+('.'+display_name(obj, name) if name else '')
                      for i, (obj, name) in enumerate(self.links)]
            if not self.inputs.dragging and labels != [self.inputs.item(i).text() for i in range(self.inputs.count())]:
                self.inputs.clear()
                for label, (obj, name) in zip(labels, self.links):
                    item = QtWidgets.QListWidgetItem(label)
                    item.setData(QtCore.Qt.UserRole, (obj.Name, name))
                    self.inputs.addItem(item)
                self.inputs.setCurrentRow(min(row, len(labels)-1))
            if App.ActiveDocument != self.doc:
                raise ValueError('Activate '+self.doc.Label+' to continue')
            errors = mode_errors(self.links, parent=parent, target=self.edge)
            for mode, button in self.buttons.items():
                button.setEnabled(not errors[mode])
                button.setToolTip(errors[mode] or DESCRIPTIONS[mode])
            view = Gui.getDocument(self.doc.Name).activeView()
            self._watch_view(view)
            self._refresh_preview(parent, errors, view)
        except Exception as error:
            self._clear_preview()
            for button in self.buttons.values():
                button.setEnabled(False)
            self.message.setText(str(error))

    def _set_preview_mode(self, mode):
        if self.buttons[mode].isEnabled() and self._preview_mode != mode:
            self._preview_mode = mode
            self.refresh()

    def _clear_preview(self):
        self.preview_shape.clear()
        self._preview_key = None
        self.preview_label.clear()

    def _refresh_preview(self, parent, errors, view):
        if not self.preview.isChecked():
            self._clear_preview()
            return
        if self._preview_mode not in errors or errors[self._preview_mode]:
            self._preview_mode = next((mode for mode in MODES if not errors[mode]), None)
        if self._preview_mode is None:
            self._clear_preview()
            return
        key = (parent.Name, self._preview_mode, tuple(
            (obj.Name, name, obj.Shape.hashCode(), placement_key(obj.getGlobalPlacement()))
            for obj, name in self.links))
        if key != self._preview_key:
            shape = spatial_edge_shape(self.links, self._preview_mode, parent=parent, target=self.edge)
            self.preview_shape.show(shape, view)
            self._preview_key = key
        self.preview_label.setText(self._preview_mode)

    def _watch_view(self, view):
        if self._view == view:
            return
        self._clear_preview()
        self._view = view

    def _hit_inputs(self, hit):
        if not hit or hit.get('Document') != self.doc.Name:
            return []
        try:
            obj = hit.get('ParentObject', hit.get('Object'))
            if isinstance(obj, str):
                obj = self.doc.getObject(obj)
            return normalize_inputs([(obj, hit.get('SubName', hit.get('Component', '')))])
        except (ValueError, RuntimeError, AttributeError, PartError):
            return []

    def _append_hit(self, hit):
        links = self._hit_inputs(hit)
        if not links:
            return False
        self.links.extend(links)
        self._reselect()
        self.message.clear()
        self.refresh()
        return True

    def _inputs_reordered(self):
        self.links = [(self.doc.getObject(name), sub) for name, sub in
                      (self.inputs.item(i).data(QtCore.Qt.UserRole) for i in range(self.inputs.count()))]
        self._reselect()
        self.refresh()

    def _selection_changed(self):
        if self._changing_selection:
            return
        self.links = selected_inputs()
        self.message.clear()
        self.refresh()

    def addSelection(self, doc, obj, sub, point):
        self._selection_changed()

    def removeSelection(self, doc, obj, sub):
        self._selection_changed()

    def setSelection(self, doc):
        self._selection_changed()

    def clearSelection(self, doc):
        self._selection_changed()

    def _reselect(self):
        self._changing_selection = True
        try:
            Gui.Selection.clearSelection()
            for obj, name in self.links:
                Gui.Selection.addSelection(obj, name)
        finally:
            self._changing_selection = False

    def clear_inputs(self):
        self.links = []
        self._reselect()
        self.message.clear()
        self.refresh()

    def remove_input(self):
        row = self.inputs.currentRow()
        if row >= 0:
            self.links.pop(row)
            self._reselect()
            self.refresh()

    def apply(self, mode):
        try:
            if App.ActiveDocument != self.doc:
                raise ValueError('Activate '+self.doc.Label+' to continue')
            parent = self._container()
            errors = mode_errors(self.links, parent=parent, target=self.edge)
            if errors[mode]:
                raise ValueError(errors[mode])
            apply_spatial_edges(self.links, mode, parent=parent, edge=self.edge)
            self.edge = None
            self.clear_inputs()
            return True
        except Exception as error:
            self.message.setText(str(error) or type(error).__name__)
            return False

    def slotDeletedDocument(self, doc):
        if doc == self.doc:
            self.reject()

    def dispose(self, *args):
        global _panel
        self._clear_preview()
        self._view = None
        if self._observing:
            QtWidgets.QApplication.instance().removeEventFilter(self._pick_filter)
            Gui.Selection.removeObserver(self)
            App.removeDocumentObserver(self)
            self._observing = False
        try:
            self.timer.stop()
        except (RuntimeError, AttributeError):
            pass
        if _panel is self:
            _panel = None

    def accept(self):
        return self.reject()

    def reject(self):
        self.dispose()
        Gui.Control.closeDialog()
        return True


def open_panel(edge=None):
    global _panel
    if _panel is not None and _panel._observing and Gui.Control.activeDialog():
        if edge:
            _panel.load_edge(edge)
        return True
    if Gui.Control.activeDialog():
        return False
    panel = SpatialEdgePanel(edge)
    try:
        Gui.Control.showDialog(panel)
    except Exception:
        panel.dispose()
        raise
    _panel = panel
    return True


class SpatialEdgeActivationFilter(QtCore.QObject):
    def eventFilter(self, watched, event):
        if event.type() != QtCore.QEvent.MouseButtonDblClick or event.button() != QtCore.Qt.LeftButton:
            return False
        tree = watched.parent()
        if not isinstance(tree, QtWidgets.QTreeWidget) or tree.metaObject().className() != 'Gui::TreeWidget':
            return False
        item = tree.itemAt(event.pos())
        if item is None:
            return False
        edges = [obj for obj in Gui.Selection.getSelection()
                 if isinstance(getattr(obj, 'Proxy', None), SpatialEdge) and obj.Name == item.text(2)]
        if len(edges) != 1:
            return False
        open_panel(edges[0])
        event.accept()
        return True


def install():
    global _filter
    if _filter is None:
        application = QtWidgets.QApplication.instance()
        _filter = SpatialEdgeActivationFilter(application)
        application.installEventFilter(_filter)


def restore_visibility(obj, visible=None):
    # A solid's native provider hides other PartDesign features while the GUI
    # document is restored. Reapply saved reference visibility afterwards.
    doc, doc_name, name = obj.Document, obj.Document.Name, obj.Name
    visible = obj.Visibility if visible is None else visible

    def restore():
        if App.listDocuments().get(doc_name) == doc and doc.getObject(name) == obj:
            obj.Visibility = visible

    QtCore.QTimer.singleShot(0, restore)


class SpatialEdgeViewProvider:
    def __init__(self, view):
        self.Object = view.Object
        view.Proxy = self
        view.LineColor = (0.2, 0.6, 0.85)
        view.LineWidth = 2.0

    def attach(self, view):
        self.Object = view.Object

    def getIcon(self):
        return as_icon('warning' if self.Object.ErrorMsg else 'spatial_edge')

    def updateData(self, obj, prop):
        if prop == 'ErrorMsg':
            obj.ViewObject.signalChangeIcon()

    def doubleClicked(self, view):
        return open_panel(view.Object)

    def dumps(self):
        return None

    def loads(self, state):
        pass
