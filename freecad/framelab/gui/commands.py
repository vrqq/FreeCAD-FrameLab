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
    bodies = _selected_bodies()
    ctrl = (add_auto_miter_joint(bodies) if bodies else
            create_auto_miter_joint_controller(App.ActiveDocument))
    _select(ctrl)


def auto_trim():
    from ..core import add_auto_trim
    bodies = _selected_bodies()
    if len(bodies) != 2:
        raise ValueError("先选择待裁切型材，再选择目标型材（共两个 Body）")
    feature = add_auto_trim(bodies[0], bodies[1])
    _select(feature)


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


COMMANDS = ["FrameLab_CreateBody", "FrameLab_Miter", "FrameLab_MoveUp",
            "FrameLab_MoveDown", "FrameLab_RemoveFeature", "FrameLab_ImportAsset",
            "FrameLab_AutoMiterJoint", "FrameLab_AutoTrim", "FrameLab_LineFromPoints"]
VENDOR_COMMANDS = ["FrameLab_BrowseAssets", "FrameLab_HideUnusedAssets"]


def register():
    from .rendering import enable_acceleration
    enable_acceleration()
    from .body_activation import install
    install()
    from .vendor_reference import browse_assets
    specs = [
        ("从 Line 创建型材", "选择一条或多条直线／直边，以相同 Init 参数批量创建型材 Body", create, "profile"),
        ("Miter 端头切割", "选择型材 Body，延长或缩短并进行平面切割", miter, "miter"),
        ("加工步骤上移", "将选中的 PostFeature 上移一步", lambda: move(-1), "up"),
        ("加工步骤下移", "将选中的 PostFeature 下移一步", lambda: move(1), "down"),
        ("删除加工步骤", "删除 PostFeature；Init 固定不可删除", lambda: remove_feature(selected()), "remove"),
        ("导入资产", "按供应商、类别和型号选择资产并导入 VendorReference", browse_assets, "import"),
        ("AutoMiterJoint 自动接缝", "选择多个型材 Body 创建接缝；无选择时创建空控制器", auto_miter_joint, "joint"),
        ("AutoTrim 自动裁切", "先选择待裁切 Body，再选择目标 Body；参数可在属性编辑器中修改", auto_trim, "trim"),
        ("两点创建 Line", "选择两个点或顶点，在当前激活的 Part 中创建关联直线", line_from_points, "line"),
    ]
    for name, spec in zip(COMMANDS, specs):
        Gui.addCommand(name, Command(*spec))
    from ..core.vendor import hide_unused_assets
    Gui.addCommand(VENDOR_COMMANDS[0], Command("Browse assets…", "按供应商、类别和型号查找资产", browse_assets))
    Gui.addCommand(VENDOR_COMMANDS[1], Command("Hide all unused", "隐藏未被引用的资产，保留缓存供复用", hide_unused_assets))
