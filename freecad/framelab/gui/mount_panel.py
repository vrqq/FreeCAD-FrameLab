"""One transaction-backed ALUAutoMount panel for creation and editing."""
import json

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtGui as QtWidgets

from .panels import Panel, number
from .vendor_browser import AssetBrowser
from ..core.mount_geometry import mount_data, mounting_plans
from ..core.api import steps
from ..core.vendor import asset_catalogue, link_vendor_asset
from ..core.transaction import finish_transaction
from ..post_feature.alu_auto_mount import add_alu_auto_mount, update_alu_auto_mount


class MountPanel(Panel):
    def __init__(self, ctrl=None, bodies=()):
        super().__init__("FrameLab — ALUAutoMount")
        self.ctrl, self.doc = ctrl, ctrl.Document if ctrl else App.ActiveDocument
        self.doc.openTransaction("Edit ALUAutoMount" if ctrl else "Add ALUAutoMount")
        self.crossbar, self.stem, self.connector = (QtWidgets.QComboBox() for _ in range(3))
        profiles = [b for b in self.doc.Objects if b.isDerivedFrom("PartDesign::Body")
                    and getattr(b, "FrameLabBody", False)
                    and steps(b) and hasattr(steps(b)[0], "Profil")]
        for combo in (self.crossbar, self.stem):
            for body in profiles:
                combo.addItem(body.Label+" ("+body.Name+")", body.Name)
        self.connector.addItem("端面攻丝（无连接件）", "")
        for body in self.doc.Objects:
            if body.isDerivedFrom("PartDesign::Body") and mount_data(body).get("kind") == "connector":
                self.connector.addItem("已有："+body.Label+" ("+body.Name+")", body.Name)
        self.layout.addRow("型材 1 / Profile 1", self.crossbar)
        self.layout.addRow("型材 2 / Profile 2", self.stem)
        self.layout.addRow("Connector", self.connector)
        browse = QtWidgets.QPushButton("从库中选择 Connector…")
        browse.clicked.connect(self.browse_connector)
        self.layout.addRow(browse)
        self.position = QtWidgets.QComboBox()
        self.layout.addRow("装配位置", self.position)
        self.clearance, self.tap_diameter, self.tap_depth = number(6.6, .01), number(5, .01), number(25, .01)
        self.layout.addRow("贯穿孔径 (mm)", self.clearance)
        self.layout.addRow("攻丝底孔径 (mm)", self.tap_diameter)
        self.layout.addRow("攻丝深度 (mm)", self.tap_depth)
        self.thread = QtWidgets.QLineEdit("M6")
        self.layout.addRow("螺纹", self.thread)
        refresh = QtWidgets.QPushButton("显示可装配槽位")
        refresh.clicked.connect(self.refresh)
        self.layout.addRow(refresh)
        self.table = QtWidgets.QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Slot", "螺栓", "螺母"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().hide()
        self.table.setColumnWidth(0, 65)
        self.table.setColumnWidth(1, 145)
        self.table.setMinimumHeight(150)
        self.layout.addRow(self.table)
        self.details = QtWidgets.QLabel()
        self.details.setWordWrap(True)
        self.layout.addRow(self.details)
        self.layout.addRow(self.message)
        self.rows, self.plans = {}, {}
        self.position.currentIndexChanged.connect(self.show_slots)
        if ctrl:
            cfg = json.loads(ctrl.Arg.Config)
            bodies = [f.getParentGeoFeatureGroup() for f in ctrl.Arg.Inputs]
            if ctrl.Arg.Connector:
                self.connector.setCurrentIndex(self.connector.findData(ctrl.Arg.Connector.getParentGeoFeatureGroup().Name))
            machining = cfg["machining"]
            for field, key in ((self.clearance, "clearance"), (self.tap_diameter, "tap_diameter"), (self.tap_depth, "tap_depth")):
                if key in machining:
                    field.setValue(machining[key])
            self.thread.setText(machining.get("thread", "M6"))
        for combo, body in zip((self.crossbar, self.stem), bodies):
            combo.setCurrentIndex(combo.findData(body.Name))
        if len(bodies) < 2 and len(profiles) > 1:
            self.stem.setCurrentIndex(1)
        self.refresh()
        if ctrl:
            self.position.setCurrentIndex(self.position.findText(cfg["position"]))
            self.show_slots()

    def machining(self):
        return dict(clearance=self.clearance.value(), tap_diameter=self.tap_diameter.value(),
                    tap_depth=self.tap_depth.value(), thread=self.thread.text().strip())

    def selected_sources(self):
        bodies = [self.doc.getObject(c.currentData()) for c in (self.crossbar, self.stem)]
        if any(b is None for b in bodies):
            raise ValueError("请选择两个不同的型材")
        sources = []
        for body in bodies:
            own = next((f for f in body.Group if getattr(f, "JointCtrl", None) == (self.ctrl.Arg if self.ctrl else None)
                        and getattr(f, "FeatureType", "") == "ALUAutoMount"), None)
            sources.append(own.BaseFeature if own else body.Tip)
        return sources

    def connector_value(self):
        value = self.connector.currentData() or ""
        return value[4:] if value.startswith("new:") else self.doc.getObject(value)

    def connector_feature(self):
        value = self.connector_value()
        if isinstance(value, str):
            return link_vendor_asset(value, self.doc)
        if value:
            own = next((f for f in value.Group if getattr(f, "JointCtrl", None) == (self.ctrl.Arg if self.ctrl else None)
                        and getattr(f, "FeatureType", "") == "ALUAutoMount"), None)
            return own.BaseFeature if own else value.Tip

    def browse_connector(self):
        browser = AssetBrowser(self.form, kind="connector")
        if browser.exec_() and browser.asset_path:
            value = "new:"+browser.asset_path
            if self.connector.findData(value) < 0:
                self.connector.addItem("新增："+browser.asset_path, value)
            self.connector.setCurrentIndex(self.connector.findData(value))
            self.refresh()

    def refresh(self):
        for widget in (self.clearance, self.tap_diameter, self.tap_depth, self.thread):
            visible = not bool(self.connector.currentData())
            widget.setVisible(visible)
            self.layout.labelForField(widget).setVisible(visible)
        try:
            self.plans = mounting_plans(self.selected_sources(), self.connector_feature(), **self.machining())
            current = self.position.currentText()
            self.position.blockSignals(True)
            self.position.clear()
            self.position.addItems(list(self.plans))
            self.position.setCurrentIndex(max(0, self.position.findText(current)))
            self.position.blockSignals(False)
            self.show_slots()
            self.message.clear()
            return True
        except Exception as error:
            self.plans = {}
            self.details.clear()
            self.table.setRowCount(0)
            self.rows = {}
            self.message.setText(str(error))
            return False

    def show_slots(self, *args):
        selected = {key: [c.currentData() for c in combos] for key, combos in self.rows.items()}
        if self.ctrl:
            for key, names in json.loads(self.ctrl.Arg.Config)["bindings"].items():
                selected.setdefault(key, names)
        self.rows = {}
        plan = self.plans.get(self.position.currentText(), {})
        slots = plan.get("slots", [])
        machining = plan.get("machining", [])
        self.details.setText("\n".join(
            f"{op['source_rule']}：Ø{op['diameter']:g} × {op['depth']:g} mm，距端面 {op['distance_from_end']:g} mm"
            for op in machining) if machining else
            "随件紧固；无需额外紧固件" if plan.get("mode") == "integral" else "")
        self.table.setRowCount(len(slots))
        for row, slot in enumerate(slots):
            self.table.setItem(row, 0, QtWidgets.QTableWidgetItem(slot["id"]))
            target = self.doc.getObject(slot["target"])
            self.table.item(row, 0).setToolTip(
                target.getParentGeoFeatureGroup().Label+" · "+slot.get("slot", {}).get("id", "端面连接"))
            if slot.get("fastening") == "integral":
                self.table.setCellWidget(row, 1, None)
                self.table.setCellWidget(row, 2, None)
                self.table.setItem(row, 1, QtWidgets.QTableWidgetItem("随件紧固"))
                self.table.setItem(row, 2, QtWidgets.QTableWidgetItem("已包含"))
                self.rows[slot["id"]] = []
                continue
            combos = []
            for col, kind in enumerate(("bolt", "nut"), 1):
                combo = QtWidgets.QComboBox()
                combo.addItem("暂不安装", "")
                if col == 2 and plan["mode"] == "end_tap":
                    combo.setEnabled(False)
                    self.table.setCellWidget(row, col, combo)
                    continue
                for body in self.doc.Objects:
                    if body.isDerivedFrom("PartDesign::Body") and mount_data(body).get("kind") == kind:
                        combo.addItem("已有："+body.Label+" ("+body.Name+")", body.Name)
                for asset in asset_catalogue():
                    if asset.kind == kind and asset.available:
                        combo.addItem("新增："+asset.label, "new:"+asset.path)
                previous = selected.get(slot["id"], [])
                if len(previous) >= col:
                    combo.setCurrentIndex(max(0, combo.findData(previous[col-1])))
                self.table.setCellWidget(row, col, combo)
                combos.append(combo)
            self.rows[slot["id"]] = combos

    def accept(self):
        if not self.refresh():
            return False
        try:
            fasteners = {}
            for key, combos in self.rows.items():
                values = [c.currentData() for c in combos]
                if any(values):
                    if not all(values):
                        raise ValueError(key+"：请选择完整的螺栓和螺母组合")
                    fasteners[key] = [v[4:] if v.startswith("new:") else self.doc.getObject(v) for v in values]
            sources, connector = self.selected_sources(), self.connector_value()
            if self.ctrl:
                update_alu_auto_mount(self.ctrl, items=sources, connector=connector,
                                     position=self.position.currentText(), fasteners=fasteners, **self.machining())
            else:
                self.ctrl = add_alu_auto_mount(sources, connector, position=self.position.currentText(),
                                               fasteners=fasteners, **self.machining())
            finish_transaction(self.doc)
            Gui.Control.closeDialog()
            Gui.Selection.clearSelection()
            Gui.Selection.addSelection(self.ctrl)
            return True
        except Exception as error:
            # Failed API calls inside a panel share its transaction. Roll back
            # the complete attempt, then let the user correct their selection.
            finish_transaction(self.doc, abort=True)
            self.doc.recompute()
            self.doc.openTransaction("Edit ALUAutoMount" if self.ctrl else "Add ALUAutoMount")
            self.message.setText(str(error))
            return False

    def reject(self):
        finish_transaction(self.doc, abort=True)
        self.doc.recompute()
        return super().reject()


def edit_mount(ctrl):
    if ctrl is None or Gui.Control.activeDialog():
        return False
    Gui.Control.showDialog(MountPanel(ctrl))
    return True


class MountViewProvider:
    def __init__(self, view):
        self.Object = view.Object
        view.Proxy = self

    def attach(self, view):
        self.Object = view.Object

    def getIcon(self):
        from ..misc.resources import as_icon
        return as_icon("warning" if self.Object.ErrorMsg else "joint")

    def claimChildren(self):
        return [o for o in (self.Object.Arg, self.Object.JointListener) if o]

    def doubleClicked(self, view):
        return edit_mount(view.Object)

    def updateData(self, obj, prop):
        if prop == "ErrorMsg":
            obj.ViewObject.signalChangeIcon()

    def dumps(self):
        return None

    def loads(self, state):
        pass
