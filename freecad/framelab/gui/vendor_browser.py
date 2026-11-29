"""Metadata-only catalogue browsing and a shared Profil link selector."""

from PySide import QtCore, QtGui as QtWidgets
import FreeCADGui as Gui

from ..core.vendor import asset_catalogue, is_profil, link_vendor_asset, resolve_asset


def thumbnail(label, path=''):
    label.clear()
    label.setText('无预览图')
    if path:
        reader = QtWidgets.QImageReader(path)
        size = reader.size()
        if size.isValid():
            reader.setScaledSize(size.scaled(QtCore.QSize(144, 112), QtCore.Qt.KeepAspectRatio))
            image = reader.read()
            if not image.isNull():
                label.setPixmap(QtWidgets.QPixmap.fromImage(image))


class AssetTableModel(QtCore.QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.records = []

    def replace(self, records):
        self.beginResetModel()
        self.records = list(records)
        self.endResetModel()

    def rowCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.records)

    def columnCount(self, parent=QtCore.QModelIndex()):
        return 3

    def headerData(self, section, orientation, role=QtCore.Qt.DisplayRole):
        if role == QtCore.Qt.DisplayRole and orientation == QtCore.Qt.Horizontal:
            return ("名称 / 型号", "资产 ID", "状态")[section]

    def data(self, index, role=QtCore.Qt.DisplayRole):
        if not index.isValid():
            return None
        asset = self.records[index.row()]
        if role == QtCore.Qt.DisplayRole:
            return (asset.label, asset.path, "可导入" if asset.available else "缺少可用几何")[index.column()]
        if role == QtCore.Qt.ToolTipRole:
            return asset.path + "\n" + asset.description
        if role == QtCore.Qt.ForegroundRole and not asset.available:
            return QtWidgets.QBrush(QtWidgets.QColor("#888888"))


class AssetBrowser(QtWidgets.QDialog):
    PAGE_SIZE = 100

    def __init__(self, parent=None, *, kind=None, query="", records=None):
        super().__init__(parent or Gui.getMainWindow())
        self.setWindowTitle("选择型材截面" if kind == "profil" else "VendorReference — 资产库")
        self.resize(940, 570)
        self.asset_path = None
        self.records = tuple(a for a in (asset_catalogue() if records is None else records)
                             if kind is None or a.kind == kind)
        self.search_index = [(a, (a.vendor,) + a.category,
                              ' '.join((a.path, a.label, a.vendor, a.description,
                                        *a.category, *a.aliases)).casefold()) for a in self.records]
        self.page, self.matches = 0, []
        layout = QtWidgets.QVBoxLayout(self)
        search_row = QtWidgets.QHBoxLayout()
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("搜索型号、名称、料号或资产 ID，例如 apas/ALU_P6_2020")
        self.available = QtWidgets.QCheckBox("仅可导入")
        search_row.addWidget(self.search, 1)
        search_row.addWidget(self.available)
        layout.addLayout(search_row)
        splitter = QtWidgets.QSplitter()
        self.categories = QtWidgets.QTreeWidget()
        self.categories.setHeaderLabel("供应商 / 类别")
        root = QtWidgets.QTreeWidgetItem(["全部类别"])
        root.setData(0, QtCore.Qt.UserRole, ())
        self.categories.addTopLevelItem(root)
        nodes = {(): root}
        for asset in self.records:
            parts = (asset.vendor,) + asset.category
            for length in range(1, len(parts) + 1):
                key = parts[:length]
                if key not in nodes:
                    item = QtWidgets.QTreeWidgetItem([key[-1]])
                    item.setData(0, QtCore.Qt.UserRole, key)
                    nodes[key[:-1]].addChild(item)
                    nodes[key] = item
        self.categories.expandToDepth(1)
        self.categories.setCurrentItem(root)
        splitter.addWidget(self.categories)
        self.table = QtWidgets.QTableView()
        self.model = AssetTableModel(self.table)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 235)
        self.table.setColumnWidth(1, 210)
        splitter.addWidget(self.table)
        splitter.setSizes([230, 650])
        layout.addWidget(splitter, 1)
        footer = QtWidgets.QHBoxLayout()
        self.thumbnail = QtWidgets.QLabel("无预览图")
        self.thumbnail.setFixedSize(144, 112)
        self.thumbnail.setAlignment(QtCore.Qt.AlignCenter)
        self.details = QtWidgets.QLabel("选择一项查看详情。浏览目录不会生成模型。")
        self.details.setWordWrap(True)
        self.details.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        footer.addWidget(self.thumbnail)
        footer.addWidget(self.details, 1)
        layout.addLayout(footer)
        pagination = QtWidgets.QHBoxLayout()
        self.count = QtWidgets.QLabel()
        self.previous = QtWidgets.QPushButton("上一页")
        self.next = QtWidgets.QPushButton("下一页")
        pagination.addWidget(self.count, 1)
        pagination.addWidget(self.previous)
        pagination.addWidget(self.next)
        layout.addLayout(pagination)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText("选择")
        self.buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText("取消")
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(180)
        self.timer.timeout.connect(self.filter)
        self.search.textChanged.connect(lambda: self.timer.start())
        self.available.toggled.connect(self.filter)
        self.categories.currentItemChanged.connect(self.filter)
        self.previous.clicked.connect(lambda: self.change_page(-1))
        self.next.clicked.connect(lambda: self.change_page(1))
        self.table.selectionModel().currentRowChanged.connect(self.show_details)
        self.table.doubleClicked.connect(self.accept)
        self.search.setText(query)
        self.filter()

    def filter(self, *args):
        self.timer.stop()
        terms = self.search.text().casefold().split()
        item = self.categories.currentItem()
        category = tuple(item.data(0, QtCore.Qt.UserRole) or ()) if item else ()
        self.matches = []
        for asset, path, haystack in self.search_index:
            if path[:len(category)] != category or (self.available.isChecked() and not asset.available):
                continue
            if all(term in haystack for term in terms):
                self.matches.append(asset)
        self.page = 0
        self.show_page()

    def change_page(self, delta):
        self.page += delta
        self.show_page()

    def show_page(self):
        pages = max(1, (len(self.matches) + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        self.page = min(max(0, self.page), pages - 1)
        start = self.page * self.PAGE_SIZE
        self.model.replace(self.matches[start:start + self.PAGE_SIZE])
        self.count.setText(f"{len(self.matches)} 项 · 第 {self.page + 1} / {pages} 页")
        self.previous.setEnabled(self.page > 0)
        self.next.setEnabled(self.page + 1 < pages)
        self.asset_path = None
        self.thumbnail.clear()
        self.thumbnail.setText("无预览图")
        self.details.setText("选择一项查看详情。浏览目录不会生成模型。")
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)

    def show_details(self, current, previous=None):
        if not current.isValid() or current.row() >= len(self.model.records):
            return
        asset = self.model.records[current.row()]
        self.asset_path = asset.path if asset.available else None
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(asset.available)
        self.details.setText(asset.label + "\n" + asset.path + "\n" +
                             " / ".join(asset.category) + "\n" + asset.description)
        thumbnail(self.thumbnail, asset.preview)

    def accept(self, *args):
        if self.asset_path:
            super().accept()


class ProfilSelector(QtWidgets.QWidget):
    selected = QtCore.Signal(object)

    def __init__(self, doc, current=None, parent=None):
        super().__init__(parent)
        self.doc, self.current = doc, current
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QtWidgets.QHBoxLayout()
        self.path = QtWidgets.QLineEdit()
        self.path.setPlaceholderText("资产 ID，例如 apas/ALU_P6_2020")
        browse = QtWidgets.QPushButton("浏览…")
        self.path.setMinimumWidth(0)
        self.path.setToolTip("输入资产 ID，或文档中的 Profil 对象名称；按 Enter 载入")
        row.addWidget(self.path, 1)
        row.addWidget(browse)
        layout.addLayout(row)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.thumbnail = QtWidgets.QLabel()
        self.thumbnail.setFixedSize(144, 112)
        self.thumbnail.setAlignment(QtCore.Qt.AlignCenter)
        layout.addWidget(self.thumbnail)
        self.refresh(current)
        self.path.textEdited.connect(self.edit_path)
        self.path.returnPressed.connect(self.load)
        browse.clicked.connect(self.browse)

    def refresh(self, current=None):
        self.current = current
        self.path.setText(getattr(current, "AssetPath", current.Name) if current else "")
        try:
            path = resolve_asset(current.AssetPath).preview if current else ''
        except (AttributeError, ValueError):
            path = ''
        thumbnail(self.thumbnail, path)

    def edit_path(self, text):
        self.current = None

    def resolve(self):
        path = self.path.text().strip()
        if self.current is not None and path in (self.current.Name, getattr(self.current, 'AssetPath', '')):
            return self.current
        if path.startswith("VendorReference/"):
            path = path[len("VendorReference/"):]
        obj = self.doc.getObject(path) if path else None
        if obj is None and path:
            obj = link_vendor_asset(path, self.doc, kind="profil")
        if not is_profil(obj):
            raise ValueError("请选择文档中的 Profil，或输入型材资产 ID")
        self.refresh(obj)
        self.selected.emit(obj)
        self.message.clear()
        return obj

    def load(self):
        try:
            self.resolve()
        except Exception as error:
            self.message.setText(str(error))

    def browse(self):
        dialog = AssetBrowser(self, kind="profil")
        try:
            if dialog.exec_() == QtWidgets.QDialog.Accepted:
                self.path.setText(dialog.asset_path)
                self.load()
        finally:
            dialog.deleteLater()
