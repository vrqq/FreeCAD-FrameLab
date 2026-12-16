"""One transactional task panel for creating and editing ALUBoard Init."""

import json

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore, QtGui as QtWidgets

from .panels import Panel, number
from ..core.board_geometry import board_inputs, board_plans
from ..core.api import steps
from ..core.feature import body_of
from ..core.transaction import finish_transaction
from ..post_feature.alu_board import ALUBoardInit, create_alu_board, update_alu_board


class BoardPanel(Panel):
    def __init__(self, init=None, inputs=(), parent=None):
        super().__init__('FrameLab — ALUBoard')
        self.doc = init.Document if init else App.ActiveDocument
        self.init, self.body, self.parent = init, body_of(init) if init else None, parent
        self._original_name = init.Name if init else None
        self.plans = {}
        self.sources = QtWidgets.QListWidget()
        self.sources.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.sources.setMinimumHeight(130)
        self.layout.addRow('Perimeter profiles', self.sources)
        sources = init.Inputs if init else board_inputs(inputs) if inputs else []
        frozen = {body_of(obj).Name: obj for obj in sources}
        self.features = {}
        for body in self.doc.Objects:
            if not getattr(body, 'FrameLabBody', False) or getattr(body, 'FrameLabBoard', False):
                continue
            source = frozen.get(body.Name, body.Tip)
            history = steps(body)
            if source is None or not history or not hasattr(history[0], 'Profil'):
                continue
            category = json.loads(source.ProcessData).get('material_category', '').lower()
            if body.Name not in frozen and category not in ('aluminum', 'aluminium', 'alu'):
                continue
            item = QtWidgets.QListWidgetItem(body.Label+' · '+source.Label+' ('+source.Name+')')
            item.setData(QtCore.Qt.UserRole, body.Name)
            self.sources.addItem(item)
            item.setSelected(body.Name in frozen)
            self.features[body.Name] = source
        self.slots = QtWidgets.QComboBox()
        self.slots.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.slots.setMinimumContentsLength(18)
        self.layout.addRow('Slot combination', self.slots)
        self.thickness = number(init.Thickness.Value if init else 0, 0.000001)
        self.extension = number(init.Extension.Value if init else 0)
        self.layout.addRow('Thickness (mm)', self.thickness)
        self.layout.addRow('Boundary extension (mm)', self.extension)
        refresh = QtWidgets.QPushButton('Refresh slot combinations')
        refresh.clicked.connect(self.refresh)
        self.layout.addRow(refresh)
        self.obstacles = QtWidgets.QLabel('Other aluminium members in the source containers are cut around automatically.')
        self.obstacles.setWordWrap(True)
        self.layout.addRow(self.obstacles)
        preview = QtWidgets.QPushButton('Preview')
        preview.clicked.connect(self.preview)
        self.layout.addRow(preview)
        self.layout.addRow(self.message)
        self.slots.currentIndexChanged.connect(self._slot_changed)
        self.sources.itemSelectionChanged.connect(self.refresh)
        self.doc.openTransaction('Edit ALUBoard' if init else 'Create ALUBoard')
        self.refresh()
        if init:
            self.slots.setCurrentIndex(self.slots.findData(str(init.Slots)))
            if init.ErrorMsg:
                self.message.setText(init.ErrorMsg)

    def selected_sources(self):
        return board_inputs([self.features[item.data(QtCore.Qt.UserRole)] for item in self.sources.selectedItems()])

    def refresh(self, *args):
        current = self.slots.currentData()
        try:
            self.plans = board_plans(self.selected_sources())
            self.slots.blockSignals(True)
            self.slots.clear()
            for key, plan in self.plans.items():
                label = {'Inner': 'Inset', 'Side+': 'Side +', 'Side-': 'Side −'}[plan['mode']]
                summary = ', '.join(body_of(c['source']).Label+': '+c['slot'] for c in plan['choices'])
                self.slots.addItem(label+' — '+summary, key)
                self.slots.setItemData(self.slots.count()-1, summary, QtCore.Qt.ToolTipRole)
            self.slots.setCurrentIndex(max(0, self.slots.findData(current)))
            self.slots.blockSignals(False)
            self._slot_changed()
            self.message.clear()
            return True
        except Exception as error:
            self.plans = {}
            self.slots.clear()
            self.message.setText(str(error))
            return False

    def _slot_changed(self, *args):
        key = self.slots.currentData()
        if key in self.plans:
            default = self.plans[key]['thickness']
            previous = getattr(self, '_default_thickness', None)
            if self.thickness.value() <= 0.000001 or (previous is not None and abs(self.thickness.value()-previous) < 1e-6):
                self.thickness.setValue(default)
            self._default_thickness = default
            self.slots.setToolTip(self.slots.currentText())

    def preview(self):
        try:
            sources = self.selected_sources()
            slots = self.slots.currentData()
            if slots not in self.plans:
                raise ValueError('Choose a compatible slot combination')
            parameters = dict(slots=slots, thickness=self.thickness.value(), extension=self.extension.value())
            if self.body is None:
                self.body = create_alu_board(sources, parent=self.parent, **parameters)
                self.init = steps(self.body)[0]
            else:
                update_alu_board(self.init, inputs=sources, **parameters)
            self.message.clear()
            return True
        except Exception as error:
            finish_transaction(self.doc, abort=True)
            self.doc.recompute()
            self.init = self.doc.getObject(self._original_name) if self._original_name else None
            self.body = body_of(self.init) if self.init else None
            self.doc.openTransaction('Edit ALUBoard' if self.init else 'Create ALUBoard')
            self.message.setText(str(error))
            return False

    def accept(self):
        if not self.preview():
            return False
        finish_transaction(self.doc)
        Gui.Control.closeDialog()
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(self.body)
        return True

    def reject(self):
        finish_transaction(self.doc, abort=True)
        self.doc.recompute()
        return super().reject()


def edit_board(init):
    if not isinstance(getattr(init, 'Proxy', None), ALUBoardInit) or Gui.Control.activeDialog():
        return False
    Gui.Control.showDialog(BoardPanel(init))
    return True
