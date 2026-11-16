# FrameLab 快速型材生成Workbench

> 本文描述目标设计，不代表相关功能已经实现。

## Introduction

用于快速搭建、加工GB、EN、ISO等标准型材，包括铝型材、方钢和木材。
GUI和无GUI共用同一套函数入口，FCMacro、Python脚本也可以载入自定义Profil和PostFeature。

**Glossary**

- Profil：型材截面定义，包含闭合截面、对齐点和槽位等接口。
- Body：一个`PartDesign::Body`，表示一根加工后的型材。
- BasePath：Line、Arc、BSpline或其他Body的边，Profil沿它sweep生成Body。
- PostFeature：Body内顺序执行的`PartDesign::FeaturePython`。首项固定为`Init`，后续步骤读取前一步的完整Shape。

**Model in GUI (ViewProvider)**

- FileCurrentFile.FCStd
    - Part
        - Sketch1（用户自定义sketch）
        - Group—Geometry（用户自定义分组）
        - ALU001_2020（`PartDesign::Body`）
            - Init（`PartDesign::FeaturePython`）
            - Drill（`PartDesign::FeaturePython`）
            - Chamfer（`PartDesign::FeaturePython`）
            - AutoMiterJoint（`PartDesign::FeaturePython`）
              `props.Controller = AutoMiterJointCtrl01`（`App::PropertyLink`）
        - ALU002_2040（`PartDesign::Body`）
            - Init
            - AutoMiterJoint
              `props.Controller = AutoMiterJointCtrl01`
            - Drill
            - ALUAutoMount
              `props.Controller = ALUAutoMountCtrl01`
        - ALU003_4040（`PartDesign::Body`）
            - Init
            - ALUAutoMount
              `props.Controller = ALUAutoMountCtrl01`
        - AutoMiterJointCtrl01（`App::FeaturePython`，保存接缝参数）
          `props.Inputs = [ALU001_2020.Chamfer, ALU002_2040.Init]`（`App::PropertyLinkListGlobal`）
        - ALUAutoMountCtrl01（`App::FeaturePython`，计算自动紧固连接参数）
          `props.Inputs = [ALU002_2040.Drill, ALU003_4040.Init]`（`App::PropertyLinkListGlobal`）
          `props.Connector = TPlate001.Init`（`App::PropertyLinkGlobal`）
          `props.FastenPositions = [AInner, AOuter]`（`App::PropertyLinkList`）
            - ConnectorPosition（`PartDesign::CoordinateSystem`）
            - AInner（`PartDesign::CoordinateSystem`）
            - AOuter（`PartDesign::CoordinateSystem`）
        - TPlate001（`PartDesign::Body`，带`Part::AttachExtensionPython`）
          `props.AttachmentSupport`指向ALUAutoMountCtrl01下的ConnectorPosition。
            - Init（`PartDesign::FeaturePython`）
              包含Shape、孔位、槽位等信息，几何来源为vendor库。
        - Bolt001（`PartDesign::Body`，带`Part::AttachExtensionPython`）
          `props.AttachmentSupport`指向ALUAutoMountCtrl01下的AInner。
            - Init（`PartDesign::FeaturePython`，几何来源为vendor库）
        - Nut001（`PartDesign::Body`，带`Part::AttachExtensionPython`）
          `props.AttachmentSupport`指向ALUAutoMountCtrl01下的AOuter。
            - Init（`PartDesign::FeaturePython`，几何来源为vendor库）

树中子对象表示实际Group成员，`props`行只说明属性，不表示子对象。附着使用原生`AttachmentSupport / MapMode / AttachmentOffset`属性，`AttachmentSupport`的类型为`App::PropertyLinkSubList`。

`Body.Group`顺序就是加工顺序和显示顺序。`Init`不能移动或删除；其他步骤可以调整顺序或删除，所有操作均使用Document transaction。

- PostFeature只能在同一`Body.Group`内移动，移动后按顺序重设`obj.BaseFeature`。
- 移动若导致循环引用，则拒绝此次移动。使用FreeCAD原生循环依赖检测，失败时回滚事务。
- 指向被移动PostFeature的固定Link保持不变；为维护加工顺序而自动创建的Link除外。
- 删除PostFeature后，引用它的Link会自动清空。直接引用者设置`ErrorMsg`，后续步骤重算时逐步传递错误。

PostFeature出错时设置`ErrorMsg`，不向外抛出异常。

- `ErrorMsg`为空表示正常。
- 若有错误则不显示Shape，并由`ViewProvider`设置warning图标。
- 上游`ErrorMsg`非空时，应设置当前`ErrorMsg`，使错误继续传到下游。
- 出错节点在Report view输出warning；若仅因上游`ErrorMsg`报错，则不重复输出消息。

## Source Code Structure

- `freecad/framelab/core/`：对象、依赖、重算和无GUI API。
- `freecad/framelab/post_feature/`：内置PostFeature。
- `freecad/framelab/gui/`：Command、Task Panel和ViewProvider。
- `freecad/framelab/dev/spike_*`：API probe和最小功能实验。
- `freecad/framelab/dev/temp/`：临时代码和产物。
- `test/`：unit test。
- `vendor/<package>/config.py`：vendor资产入口。

## Body和PostFeature

**Body `PartDesign::Body`**

- `BasePath`：`App::PropertyLinkSub`，指向一条连续路径。
- 应在Body下方的PostFeature中 使用`mustExecute()`监听Body属性变化，以保证后续依赖链正常处理。例如Body的位置变化时 其内部的PostFeaure不会收到更新。（Body依赖于PostFeature而非相反）
- `execute()`成功后更新快照，文档恢复时清空快照

**PostFeature通用规则**

- 每一步保存加工到当前步骤的完整加工参数（钻孔位置等）。
- 每类PostFeature声明支持的`Profil.MaterialCategory`，不满足时设置`ErrorMsg`。

使用外部controller的PostFeature（例如AutoMiterJoint）在各自Body内链接controller，并在`PostFeature.Proxy.execute()`中生成Shape。

- controller内的Link只能引用该PostFeature之前的步骤。
- Nut、Bolt、T-Plate等连接件是独立的Link或Body，不藏在PostFeature里。
- 外部controller引用Body内的PostFeature时，单个引用使用`App::PropertyLinkGlobal`，列表使用`App::PropertyLinkListGlobal`。

### Init

把Profil沿BasePath sweep成初始实体。

- `Profil`：截面资产或用户截面。
- Task Panel 的 Profil 仅保留文本输入框和“浏览…”按钮。输入逻辑资产ID（如`apas/ALU_P6_2020`）、文档对象Name或`VendorReference/对象Name`，按Enter载入；预览和确认也会解析输入。浏览器按供应商/类别及搜索选择vendor截面。切换Profil后保留仍有效的AlignmentId，否则选择新截面的首个对齐点；预览、确认和取消均参与当前事务。
- GUI属性编辑器直接修改`Init.Profil`后，在下一轮GUI事件中合并触发一次文档重算，更新Init及后续PostFeature/Body；遵循文档的冻结重算设置。无GUI脚本仍按FreeCAD惯例显式调用`doc.recompute()`。
- Task Panel标签置于字段上方，向量分量纵向排列，避免宽数值框横排撑大任务栏；标准按钮返回Qt5/Qt6兼容的整数位掩码。
- `AlignmentId`：Profil中的稳定对齐点ID。
- `Offset.x / Offset.y`：对齐后在Profil局部XY方向的偏移。
- `Angle`：截面绕路径切向旋转的角度。
- `ReferenceDirection`：路径起点的局部X参考方向。

截面先把`AlignmentId`移到路径原点，再按局部XY偏移、绕局部Z旋转，最后映射到路径坐标系。局部Z沿路径切向，X由`ReferenceDirection`投影得到，Y取`Z × X`；曲线路径沿前一截面平行传递方向，避免无故扭转。

### Drill

沿一条参考直线在当前Shape钻孔，可选攻丝。

- `Axis`：`App::PropertyLinkSub`，支持直线边或DatumLine。
- `DrillMode`：`Forward / Reverse / ThroughAll`，分别表示正向、反向和通孔。
- `Depth`：钻孔深度；0表示钻通。选择`ThroughAll`时禁用此项。
- `Diameter`：孔径。
- `ThreadMode`：`None / Vendor / Custom`，攻丝配置。
- `ThreadSpec`：vendor螺纹ID或自定义规格。
- `Pitch / ThreadDepth / ToleranceClass`：Custom模式使用。

几何始终按`Diameter`切除。选择螺纹后，用vendor推荐底孔校验孔径；缺少数据或尺寸不匹配只记录warning，不私自改值，也不把该孔标成已验证加工参数。

### Miter

先沿BasePath端点切线定位切割平面的原点，再按法向量建立平面；将端头材料沿同一切线延长补齐至整个切割平面，切除平面外侧的多余材料。

- `Side`：`Start / End`。
- `Extension`：控制切割平面原点沿端点外向切线的位移，正数向外、负数向内，支持FreeCAD表达式。它不是材料补齐长度的上限。
- `PlaneNormal`：切割平面的非零法向量，以端点局部坐标系表示；平面原点为延长后的端点对齐点。

计算顺序：

1. 由BasePath端点及前序加工记录确定当前端点，按`Side`沿外向切线移动`Extension`，得到切割平面原点。
2. 将端点局部坐标系中的`PlaneNormal`转换到Body坐标系，建立切割平面。法向量取反不改变结果；平面与路径切线平行时写入`ErrorMsg`。
3. 读取前一步完整Shape，计算当前端面各处沿端点外向切线到切割平面的所需距离，延长端头材料以覆盖整个切面。截面孔洞、槽位和另一端已有加工应保留。即使`Extension = 0`或为负，斜面远侧需要的材料也必须补齐。
4. 按该平面切除多余材料，保留型材内部一侧。最终整个端面落在指定平面上，不能因只延长`Extension`而留下缺角或残余平端面。

例如：20×20 mm的居中截面沿Z方向从0延伸至100 mm，`Side = End`、`Extension = 10 mm`、`PlaneNormal = (1, 0, 1)`时，切面为`x + z = 110`；最终端面覆盖`z = 100…120 mm`，材料须补齐到120 mm。

补齐端头不明确或计算后不是有效Solid时，写入`ErrorMsg`。

### AutoTrim

用目标Shape自动裁掉当前型材的重叠部分。

- `Target`：目标PostFeature。
- `Clearance`：预留间隙，可以为负数，默认0。
- `PlanarCut`：`True / False`，是否使用平面切割，默认为`True`。
- `KeepEnd`：`Start / End`，平面切割时保留的路径端，默认为`Start`。

先对Target应用`Clearance`，再判断与输入Shape是否相交；不相交时原样返回，偏置计算失败时设置`ErrorMsg`。切割后若剩余部分被分成多块，则全部保留。

- `PlanarCut = False`：从输入Shape中cut 目标Shape，预留间隙。
- `PlanarCut = True`：从`KeepEnd`沿BasePath向另一端查找首个满足Clearance的交点，过该点建立垂直于路径切向的平面，保留`KeepEnd`所在半空间内的材料。
- 若切割过程中出现多个可能，设置`ErrorMsg`，不继续切割。
具体算法见源码

### AutoMiterJoint

至少2个型材的BasePath端点在同一点相交时，自动生成对角接缝。各路径从公共端点指向内部的单位切向量记为`t_i`，两两夹角须满足`10° < angle < 170°`，支持非共面、曲线路径。

controller属性：
- `Inputs`：各Body中位于AutoMiterJoint之前的PostFeature列表。
- `JointPoint`：公共端点。
- `Tolerance`：端点和布尔运算容差。
- `Clearance`：接缝预留间隙，默认为0，可以为负数，切面向各自保留侧偏移`Clearance / 2`，若为负数则为重叠（显示为重叠即可）。
- `JointMode`：接缝规则
  - Equal: 所有型材平分
  - FirstPriority: Inputs[1] 占用最大空间，其余构件在剩余空间内平分。
  - FirstTwoPriority: Inputs[1]和Inputs[2]平分，其余构件在剩余空间内平分。

处理顺序：
1. 检查端点在`Tolerance`内重合、路径类别和夹角满足要求。
2. 把各输入实体沿公共端点向外延长，覆盖整个接头区域，然后再按规则切割。
具体算法见源码

### ALUAutoMount

使用连接件和紧固件连接铝型材，支持外置连板、内置连板和角码。

- Body内的ALUAutoMount完成开孔、开槽或局部裁切等Shape编辑。
- `Controller`：指向ALUAutoMountCtrl的Link。

**ALUAutoMountCtrl**

记录选型并计算安装坐标。

- `Inputs`：只读，待连接型材中位于ALUAutoMount之前的PostFeature，在设置各`ALUAutoMount.BaseFeature`时更新。
- `Connector`：只读，指向连接板的`TPlate.PostFeature`。
- `Clearance`：安装间隙。
- `ConnectorPosition`：连接件的安装Datum。
- `InstallationOffset`：用户设置的安装偏移，类型为`App::PropertyPlacement`，以计算得到的安装坐标系表示。
- `Slots`：各型材使用的稳定槽位ID列表。
- `FastenPositions`：紧固件安装Datum列表，使用稳定ID区分各位置。
- `WarningMsg / ErrorMsg`：恢复Datum等可修复情况记录warning，无法完成计算或恢复时记录错误。

**ALUAutoMountCtrlPanel**

双击 'ALUAutoMountCtrl' 或 'ALUAutoMount PostFeature' 打开 Task Panel。

- 可选择已有型材、槽位、连接件和紧固件，也可以从vendor库指定型号新增。
- `Preview`：实时显示计算结果。
- `Group all connectors`：在controller所在Part下建立`App::DocumentObjectGroup`，收纳连板和紧固件；若已在同一个Group则跳过。
- Cancel回滚本次事务，OK一次提交。

算法：
1. 从Profil接口读取槽位坐标系，检查连接件孔位、螺母、螺栓和槽腔能否贴合。
2. 为每个连接件和紧固件生成可直接附着的安装Datum，未安装紧固件的槽位也生成安装位置。
3. 按vendor工艺，在型材上开孔、槽和必要的局部裁切；资料不足时停止自动加工，并写明缺少的字段。
4. 创建或更新连接件、Nut和Bolt对象及其vendor引用。
5. 通过`Part::AttachExtensionPython`将连接件附着到ALUAutoMountCtrl下的对应Datum。

具体连接算法见源码

controller通过`App::GroupExtensionPython`管理由其生成的多个Datum
 - Datum仅用于标注连板和螺栓的Attach位置, 由controller的`execute()`直接更新, 不能修改
 - 用户若执意修改 应在controller上触发监听后 恢复原始数值，若失败则设置`ErrorMsg`

每次修改操作均使用Document transaction。

**依赖说明**

ALUAutoMountCtrl根据型材位置和连板参数计算螺丝孔位及连接方式。

- `Inputs`引用型材的前序PostFeature，`Connector`引用连接板的PostFeature。
- `ALUAutoMountCtrl.Proxy.onChanged()`监听`Connector`变化，设置或清空对应Body的原生附着。
- `TPlate.Init.Proxy.mustExecute()`检测Body的附着变化，在重算时触发`Init.execute()`。
- 更换已挂接Body的附着目标时，先清空旧controller的`Connector`，再建立新关联。
- 原来未挂接的Body附着到controller的Datum后，由`Init.execute()`设置该controller的`Connector`。
- controller侧通过`onChanged()`更新附着，Body侧通过`Init.execute()`反向同步引用。

暂时跳过螺栓。
若内部错误导致双向同步失败，则回滚本次事务。

## Vendor

所有vendor包从`config.py`加载，至少提供稳定资产ID、版本、单位、截面、对齐点、槽位和来源。缺少加工依据的字段保持未知，不能从相近型号猜值。

**VendorReference**

- 每个文档以`VendorReference`分组收纳已导入的资产引用，例如`apas/ALU_P6_2020`。逻辑资产ID不是物理路径。
- `link_vendor_asset(asset_pathstr, doc=None, kind=None, listed=True)`返回该文档中已有资产；不存在时调用vendor的`config.py:create_asset(doc, key)`生成，并加入分组。省略doc时使用当前文档。Init.Profil直接链接这个对象。
- 首次导入默认列在树中；本次窗口已载入或预览使用过的资产保留在列表中。引用几何默认在三维视图中隐藏，树中显示与三维Visibility独立。
- 分组右键菜单及工作台`VendorReference`子菜单提供`Hide all unused`：隐藏没有被外部对象引用的条目，保留缓存对象和已有Link。再次定位或被对象引用时恢复显示。显式传入`listed=False`可在导入时不列出未使用的资产；列表状态随文档保存。
- Init修改Profil与资产导入共同参与Task Panel事务，Cancel撤销本次修改与导入。旧版本导入的vendor Profil可归入分组，固定Link保持原对象身份。
- 工具栏“导入资产”复用Init的资产浏览器组件，支持全部资产类型；确认后导入并选中VendorReference内的对象。
- APAS `apas/ALU_P6_2060`提供三个孔中心对齐点：`center`=(0,0,0)、`centre_bore_1_1`=(-20,0,0)、`centre_bore_3_1`=(20,0,0)，单位mm，局部截面坐标。保留原`center` ID以兼容现有Init；版本更新为2026-11-16。
- vendor可提供`upgrade_asset_metadata(obj)`做明确的旧版本元数据迁移；重开Profil文档或再次定位资产时调用。P6-2060仅升级2026-11-13版本的原始单中心点配置，保留自定义对齐点、几何和已有Link。

**大型资产库选择器**

- 元数据由`FRAMELAB_VENDOR_ID / FRAMELAB_VENDOR_NAME / FRAMELAB_ASSETS`提供；条目声明名称、类型、分类路径、别名、可用状态、说明和可选缩略图。只在确定导入时生成几何。
- GUI按供应商和多级类别组织，支持型号/名称/料号/逻辑ID搜索，使用每页100项的列表模型，不为整个库创建文档对象或加载全部图片。
- 缩略图按需加载，仅显示当前选中项，尺寸不超过144×112像素；无图资产直接按型号选择。
- Init选择器限定为型材截面。通用资产浏览器支持连接件、紧固件、脚轮等类别，具体内容由当前vendor包提供。没有可生成几何的目录项显示原因并禁用导入，不用相近型号代替。

- APAS：[导入和字段契约](import_apas_dwg.md)
- Bosch：[源材料目录](sources_bosch_framforge/README.md) / [HTML](sources_bosch_framforge/catalog.html) / [Markdown](sources_bosch_framforge/catalog.md) / [vendor示例](../vendor/bosch_rexroth/README.md)

## Spike-Dev-Record

**execute()调用链**

手动删除被Link引用的PostFeature时，FreeCAD会清空直接下游的Link并调用其`execute()`。实验中若该`execute()`抛异常，当前对象变成Invalid，更下游不会继续重算，仍可能显示`Up-to-date`。因此正式实现不依赖异常传播，而是用`ErrorMsg`显式传递状态。

测试记录：[spike_PostFeatureInvalid](../freecad/framelab/dev/spike_PostFeatureInvalid/README.md)

**Attachment和Link双向同步**
验证ALUAutoMountCtrl和TPlate的双向同步方式，通过FeaturePython回调更新prop.Attachment和Link，未针对效率优化。
测试记录：[spike_AttachmentSync](../freecad/framelab/dev/spike_AttachmentSync/README.md)

**Body Position与只读Datum**
通过PostFeature的全局位姿快照驱动Inputs下游重算；controller直接维护Group内的Datum，并恢复脚本修改及保存重开后的只读状态。FreeCAD 1.1.4实测8项通过。
测试记录：[spike_PlacementDatum](../freecad/framelab/dev/spike_PlacementDatum/README.md)
