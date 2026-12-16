"""Selection and command registration; modelling stays in core.api."""

import FreeCAD as App
import FreeCADGui as Gui

from ..core.api import steps, move_feature, remove_feature
from ..core.feature import body_of
from ..core.context import is_part
from ..misc.resources import as_icon


class Command:
    def __init__(self, title, tooltip, action, icon="profile"):
        self.title, self.tooltip, self.action, self.icon = title, tooltip, action, icon

    def GetResources(self):
        return {"MenuText": self.title, "ToolTip": self.tooltip, "Pixmap": as_icon(self.icon)}

    def IsActive(self):
        return App.ActiveDocument is not None and not Gui.Control.activeDialog()

    def Activated(self):
        try:
            self.action()
        except Exception as error:
            App.Console.PrintWarning("FrameLab: " + str(error) + "\n")


def selected():
    selection = Gui.Selection.getSelection()
    if len(selection) != 1 or selection[0].Document != App.ActiveDocument:
        raise ValueError("Select one object in the active document")
    return selection[0]


def create():
    from .panels import CreateBodyPanel
    from ..core.api import validate_base_paths
    paths = []
    for selection in Gui.Selection.getSelectionEx():
        if selection.Object.Document != App.ActiveDocument:
            raise ValueError("Select BasePaths in the active document")
        paths.extend((selection.Object, [name]) for name in (selection.SubElementNames or [""]))
    paths = validate_base_paths(paths)
    Gui.Control.showDialog(CreateBodyPanel(paths[0] if len(paths) == 1 else paths))


def miter():
    from .panels import EditPanel
    obj = selected()
    body = obj if getattr(obj, "FrameLabBody", False) else body_of(obj)
    Gui.Control.showDialog(EditPanel(body, new_miter=True))


def _selected_bodies():
    bodies = []
    for obj in Gui.Selection.getSelection():
        if obj.Document != App.ActiveDocument:
            raise ValueError("Select Bodies in the active document")
        body = obj if getattr(obj, "FrameLabBody", False) else body_of(obj)
        if body not in bodies:
            bodies.append(body)
    return bodies


def _select(obj):
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(obj)


def auto_miter_joint():
    from ..core import add_auto_miter_joint, create_auto_miter_joint_controller
    from ..core.transaction import finish_transaction
    bodies = _selected_bodies()
    doc = App.ActiveDocument
    doc.openTransaction('Add AutoMiterJoint')
    try:
        ctrl = (add_auto_miter_joint(bodies) if bodies else
                create_auto_miter_joint_controller(doc))
        _select(ctrl)
        from .view_provider import edit_joint
        edit_joint(ctrl)
    except Exception:
        finish_transaction(doc, abort=True)
        doc.recompute()
        raise


def auto_trim():
    from ..core import add_auto_trim
    bodies = _selected_bodies()
    if len(bodies) != 2:
        raise ValueError("先选择待裁切型材，再选择目标型材（共两个 Body）")
    feature = add_auto_trim(bodies[0], bodies[1])
    _select(feature)


def alu_auto_mount():
    from .mount_panel import MountPanel, edit_mount
    from ..post_feature.alu_auto_mount import ALUAutoMountCtrl
    selection = Gui.Selection.getSelection()
    if len(selection) == 1:
        obj = selection[0]
        if isinstance(getattr(obj, 'Proxy', None), ALUAutoMountCtrl):
            return edit_mount(obj)
        if getattr(obj, 'FeatureType', '') == 'ALUAutoMount' and obj.JointCtrl:
            return edit_mount(obj.JointCtrl.Controller)
    bodies = _selected_bodies()
    Gui.Control.showDialog(MountPanel(bodies=bodies))


def line_from_points():
    from ..core import create_line
    points = []
    for selection in Gui.Selection.getSelectionEx():
        if selection.Object.Document != App.ActiveDocument:
            raise ValueError("Select points in the active document")
        points.extend((selection.Object, [name]) for name in (selection.SubElementNames or [""]))
    if len(points) != 2:
        raise ValueError("Select two point objects or two vertices")
    view = Gui.activeDocument().activeView()
    parent = view.getActiveObject('assembly') or view.getActiveObject('part')
    if parent is not None and not is_part(parent):
        raise ValueError("The active container must be a Part or Assembly")
    _select(create_line(*points, parent=parent))


def move(direction):
    obj = selected()
    move_feature(obj, steps(body_of(obj)).index(obj) + direction)


def revert_edge():
    from ..core import revert_edge as revert
    revert(selected())


def face_from_closed_edges():
    from ..core import create_face
    links = []
    for selection in Gui.Selection.getSelectionEx():
        if selection.Object.Document != App.ActiveDocument:
            raise ValueError("Select edges in the active document")
        links.append((selection.Object, list(selection.SubElementNames)))
    view = Gui.activeDocument().activeView()
    parent = view.getActiveObject('assembly') or view.getActiveObject('part')
    _select(create_face(links, parent=parent))


def alu_board():
    from .board_panel import BoardPanel, edit_board
    selection = Gui.Selection.getSelection()
    if any(obj.Document != App.ActiveDocument for obj in selection):
        raise ValueError("Select aluminium profiles in the active document")
    if len(selection) == 1:
        obj = selection[0]
        if getattr(obj, 'FrameLabBoard', False):
            return edit_board(steps(obj)[0])
        if getattr(obj.getParentGeoFeatureGroup(), 'FrameLabBoard', False):
            return edit_board(steps(obj.getParentGeoFeatureGroup())[0])
    from ..core.board_geometry import board_inputs
    inputs = board_inputs(selection) if selection else []
    view = Gui.activeDocument().activeView()
    parent = view.getActiveObject('assembly') or view.getActiveObject('part')
    Gui.Control.showDialog(BoardPanel(inputs=inputs, parent=parent))


def spatial_edge_maker():
    from .spatial_edge_panel import open_panel
    from ..core.spatial_edge import SpatialEdge
    selection = Gui.Selection.getSelectionEx()
    edge = None
    if len(selection) == 1 and not selection[0].SubElementNames:
        candidate = selection[0].Object
        if isinstance(getattr(candidate, 'Proxy', None), SpatialEdge):
            edge = candidate
    return open_panel(edge)


COMMANDS = ["FrameLab_CreateBody", "FrameLab_Miter", "FrameLab_MoveUp",
            "FrameLab_MoveDown", "FrameLab_RemoveFeature", "FrameLab_ImportAsset",
            "FrameLab_AutoMiterJoint", "FrameLab_AutoTrim", "FrameLab_LineFromPoints", "FrameLab_RevertEdge", "FrameLab_ALUAutoMount",
            "FrameLab_FaceFromClosedEdges", "FrameLab_ALUBoard", "FrameLab_SpatialEdgeMaker"]
VENDOR_COMMANDS = ["FrameLab_BrowseAssets", "FrameLab_HideUnusedAssets"]


def register():
    from .rendering import enable_acceleration
    enable_acceleration()
    from .body_activation import install
    install()
    from .vendor_reference import browse_assets
    specs = [
        ("创建型材", "选择 Line、Arc 或 BSpline 边，以相同 Init 参数批量创建型材 Body", create, "profile"),
        ("Miter 端头切割", "选择型材 Body，延长或缩短并进行平面切割", miter, "miter"),
        ("加工步骤上移", "将选中的 PostFeature 上移一步", lambda: move(-1), "up"),
        ("加工步骤下移", "将选中的 PostFeature 下移一步", lambda: move(1), "down"),
        ("删除加工步骤", "删除 PostFeature；Init 固定不可删除", lambda: remove_feature(selected()), "remove"),
        ("导入资产", "按供应商、类别和型号选择资产并导入 VendorReference", browse_assets, "import"),
        ("AutoMiterJoint 自动接缝", "选择多个型材 Body 创建接缝；无选择时创建空控制器", auto_miter_joint, "joint"),
        ("AutoTrim 自动裁切", "先选择待裁切 Body，再选择目标 Body；参数可在属性编辑器中修改", auto_trim, "trim"),
        ("两点创建 Line", "选择两个点或顶点，在当前激活的 Part 中创建关联直线", line_from_points, "line"),
        ("RevertEdge", "Swap StartPoint and EndPoint of a selected Line created by LineFromPoint",
         revert_edge, "revert_edge"),
        ("ALUAutoMount 自动装配", "选择水平、垂直型材，通过连板或端面攻丝安装紧固件", alu_auto_mount, "joint"),
        ("Create Face from Selected Closed Edges",
         "Select edges or Line/Wire objects forming a closed boundary to create a linked planar or curved face",
         face_from_closed_edges, "face"),
        ("ALUBoard 面板", "选择围成闭环的铝型材，用连续槽位创建面板或夹层板", alu_board, "board"),
        ("SpatialEdgeMaker", "在活动 Body 或 Part 中，从草图投影、顶点或已有边创建关联空间边",
         spatial_edge_maker, "spatial_edge"),
    ]
    for name, spec in zip(COMMANDS, specs):
        Gui.addCommand(name, Command(*spec))
    from ..core.vendor import hide_unused_assets
    Gui.addCommand(VENDOR_COMMANDS[0], Command("Browse assets…", "按供应商、类别和型号查找资产", browse_assets))
    Gui.addCommand(VENDOR_COMMANDS[1], Command("Hide all unused", "隐藏未被引用的资产，保留缓存供复用", hide_unused_assets))
