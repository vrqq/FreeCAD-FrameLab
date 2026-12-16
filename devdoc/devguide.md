# FrameLab 快速型材生成Workbench

> 本文描述目标设计，不代表相关功能已经实现。
> 效率优先，不考虑向前兼容。
> 除 Spike-Dev-Record 除非明确说明 否则不要修改该文件的其他Section
> 代码中的注释使用英文

## Introduction

用于快速搭建、加工GB、EN、ISO等标准型材，包括铝型材、方钢和木材。
GUI和无GUI共用同一套函数入口，FCMacro、Python脚本也可以载入自定义Profil和PostFeature。

**Glossary**

- Profil: 型材截面定义，包含闭合截面、对齐点和槽位等接口。
- Body: 一个`PartDesign::Body`，表示一根加工后的型材。
- BasePath: Line、Arc、BSpline或其他Body的边，Profil沿它sweep生成Body。
- PostFeature: Body内顺序执行的`PartDesign::FeaturePython`。首项固定为`Init`，后续步骤读取前一步的完整Shape。
- Mount Port: ALUAutoMount PostFeature 发布的具名装配坐标系，包含原点和旋转。稳定身份为 `(MountFeature, MountPort)`；Shape中的临时`VertexN`只供原生Joint选取，不属于稳定身份。
- XXCtrl: 跨Body加工时 关联若干个`Body.PostFeature`的 controller 提供各自的加工参数。

**Model in GUI (ViewProvider)**

- FileCurrentFile.FCStd
    - Assembly
        - Sketch1（用户自定义sketch）
        - Group—Geometry（用户自定义分组）
        - ALU001_2020（`PartDesign::Body`）
            - BasePath (`SubShapeBinder`)
            - Init（`PartDesign::FeaturePython`）
            - Drill（`PartDesign::FeaturePython`）
            - Chamfer（`PartDesign::FeaturePython`）
            - AutoMiterJoint（`PartDesign::FeaturePython`）
              `props.Controller = AutoMiterJointCtrl01`（`App::PropertyLink`）
        - ALU002_2040（`PartDesign::Body`）
            - BasePath (`SubShapeBinder`)
            - Init
            - AutoMiterJoint
              `props.Controller = AutoMiterJointCtrl01`
            - Drill
            - ALUAutoMount
              `props.Controller = ALUAutoMountCtrl01.Args`
        - ALU003_4040（`PartDesign::Body`）
            - BasePath (`SubShapeBinder`)
            - Init
            - ALUAutoMount
              `props.Controller = ALUAutoMountCtrl01.Args`
        - AutoMiterJointCtrl01（`App::FeaturePython`，保存接缝参数）
          `props.Inputs = [ALU001_2020.Chamfer, ALU002_2040.Init]`（`App::PropertyLinkListGlobal`）
          `props.DeleteListner = [ALU001_2020.AutoMiterJoint, ALU002_2040.AutoMiterJoint]`（`App::PropertyLinkListGlobalHidden`）
        - ALUAutoMountCtrl01 `App::FeaturePython`
          `props.JointListener` 监听约束关系是否发生变化 若无对应约束关系 suppress current Ctrl
          - Args (`App::FeaturePython`，计算自动紧固连接参数)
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

树中子对象表示实际Group成员（`props`表示属性而非Group成员）。Body定位 使用原生`AttachmentSupport / MapMode / AttachmentOffset`属性，`AttachmentSupport`的类型为`App::PropertyLinkSubList`。

**Edge / Vertex 引用（FreeCAD 1.1.4）**

- 对象引用用 `App::PropertyLink` / `PropertyLinkList`；子元素输入用 `App::PropertyLinkSub` / `PropertyLinkSubList`，跨容器依赖用对应的 `Global` 类型。`App::Link` 也能实例化选中的顶点、边或面，其 `LinkedObject` 实际为 `App::PropertyXLink`，与 LinkSub 共用原生映射更新，不提供另一套更强的拓扑身份算法。`Std_LinkMakeRelative` 选择子元素并设置 `LinkTransform=True`，解决相对放置，不保证缺失拓扑的身份恢复。
- `EdgeN` / `VertexN` 是当前公开 Shape 的编号，不能作为持久身份。草图新增线、切换 construction、删除线，均可能重排公开 Wire 和顶点。
- 保存草图选中子元素时，经 `core.subelements.tracked_link` 将公开映射 `;g<ID>[v<pos>];SKT.EdgeN/VertexN` 转为 Sketcher 原生内部几何引用 `;g<ID>[v<pos>].edgeN/vertexN`；由 LinkSub 保存映射、跟踪内部编号和恢复。`ID` 是原生 geometry ID，不是 Geometry 列表下标。不得按坐标猜测或退回原来的公开编号。圆/椭圆的 seam 顶点在编辑模式没有等价的内部点，保留其原生公开映射。
- 公开顶点可能由本地线与 defining external geometry 共用。捕获顶点时沿有效的 `Coincident` 约束图查找外部端点，优先绑定该原生 `;e<ID>v<pos>` 身份，而不是临时本地线的 `;g<ID>v<pos>`。删除本地线后仍跟踪存活的外部端点；不搜索坐标相近的无关点。仅由本地线拥有且无存活外部锚点的顶点，删除后仍保持 missing。
- `core.subelements.subelement_shape` 解析引用。construction 几何暂时不可用，保留引用并设置 `ErrorMsg`、清空输出；恢复 normal 后自动重算恢复。被引用几何删除后保持错误，不把邻边当作原对象。删除其他几何时跟踪原几何的新内部编号。
  - 原生属性 getter 返回的 `ExternalEdgeN` 必须先解析为 `;e<ID>.ExternalEdgeN` 再交给 `getSubObject`，不能直接按公开 Shape 编号读取。外部 `e` 身份与本地 `g` 身份均参与显示/缓存解析；顶点缓存比较实际点坐标，避免内部 `getSubObject` 每次生成新 BRep 导致反复重算。该坐标比较只用于缓存，不用于选择或修复引用。
- 工厂入口和原生 Property editor 编辑必须采用同一捕获规则。Line 的 `StartPoint/EndPoint`、Face 的 `Edges`、SpatialEdge 的 `Input` 和路径适配器的 `BasePath` 在 `onChanged` 调用 `capture_link_property`；跳过文件恢复，仅在映射身份改变时重写，并防止递归。不能只在 `create_*` 中转换，否则 GUI 重新选择会退回公开拓扑跟踪。
- 属性中小写 `vertexN` 是内部索引，大写 `VertexN` 是公开 Shape 索引，两者的数字没有对应关系。例如当前 `Line030.EndPoint` 的内部 `vertex8` 对应公开 `AluminumXY.Vertex16`。身份由原生映射保存，不得仅按属性显示数字重新构造引用。
- FreeCAD 1.1.4 的 `PropertyLinkSubList` 只合并相邻同对象项，按返回顺序展开即可保留交替选择及重复项。不要另存对象列表与 `VertexN` 字符串作为引用。

`Body.Group`顺序就是加工顺序和显示顺序。`Init`不能移动或删除；其他步骤可以调整顺序或删除，所有操作均使用Document transaction。
- PostFeature只能在同一`Body.Group`内移动，移动后按顺序重设`obj.BaseFeature`。
  - `obj.BaseFeature` 为`PartDesign::FeaturePython` 自带的加工顺序管理变量，首个应当设置`BaseFeature=None`，且该变量不能指向所属Body
- 移动若导致循环引用，FreeCAD自带的循环依赖检测会提示错误，此时回滚整个transaction。
- 指向被移动PostFeature的固定Link保持不变。（删除PostFeature后，引用它的Link会自动清空。）
- PostFeature出错时设置`prop.ErrorMsg`，而非`raise Exception`，后续步骤重算时 依靠`ErrorMsg`逐步传递错误。
  - `ErrorMsg`为空表示正常，此时并由`ViewProvider`设置warning图标。
  - 上游`ErrorMsg`非空时，应设置当前`ErrorMsg`，使错误继续传到下游。
  - 出错节点在Report view中输出warning；（若仅因上游`ErrorMsg`原因报错，则不在ReportView中输出错误）

**GUI**
- Panel应控制宽度
- 标准按钮返回Qt5/Qt6兼容的整数位掩码。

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
- using `Part::AttachExtensionPython` to enable 'Attachment', then attach placement to 'BasePath' by MapMode='NormalToEdge'
  - 后续PostFeature 应使用局部位置
- prop `BasePath`: 该property通过Attachment计算得出 
  - 此处只输出 source 对象；实际 Edge 引用保存在 sibling `BasePathReference.BasePath`（`App::PropertyLinkSubGlobal`），不从该对象的固定 Edge 编号重建引用。
  - `obj.setEditorMode("BasePath", 1)` 1 -- read-only
  - `obj.addProperty("App::PropertyLinkGlobal", 1+2+8)` 1Prop_ReadOnly + 2Prop_Transient + 8Prop_Output

在ModelTree 和 ObjectGroup层级 中: Body应放置在 BasePath同级的位置 (若失败 则放到Document级别)
- Function: `create_body`

**PostFeature通用规则**

- 每一步保存加工到当前步骤的完整加工参数（如钻孔位置等），到`obj.ProcessData`，后续步骤续写该值 逐级保留。
- 每类PostFeature 有其支持的`Profil.MaterialCategory`，不满足时设置`ErrorMsg`。
- PostFeature被引用时 通常为`App::PropertyLinkGlobal` / `App::PropertyLinkListGlobal`。
- 有外部controller的PostFeature（例如AutoMiterJoint），在`execute()`中 各自修改各自的Shape，依赖关系参见后续章节

### PostFeature: Init
从 Body.Attachment 获取BasePath，并修改 `Body.BasePath` 变量，把Profil按XY偏移(XYOffset) 绕局部Z旋转(Angle)，沿BasePath sweep成初始实体。Init支持单条非零、开放边（Line、Arc、BSpline），闭合路径和多边连续路径暂不支持。曲线使用OCCT corrected Frenet扫掠，保留截面孔。

- prop `Profil` : `App::PropertyLinkGlobal` 截面asset
- prop `AlignID` : `App::PropertyEnumeration` 当前坐标轴 Align到截面的哪个点 (根据所选asset 其内容不同)
- prop `Angle`：`App::PropertyAngle` 截面绕路径切向旋转的角度。
- prop `XYOffset` : `App::PropertyVectorDistance` 在Profil根据AlignID对齐后 在XY方向的偏移。
- 曲线路径沿前一截面平行传递方向，避免无故扭转。

**TaskPanel GUI**
内容和Init 上述properties相同
- Profil: 文本输入框和“Browser”按钮, 值为AssetID（如`apas/ALU_P6_2020`）
  - Browser打开浏览器，按供应商/类别及搜索选择vendor截面。
  - 若输入文本 则需按Enter 载入相关Asset
  - 载入成功显示预览 (有的Profil有预览图)
- 切换Profil后AlignID 应联动更新
- Task Panel标签置于字段上方，向量分量纵向排列，
- `AlignmentId`：Profil中的稳定对齐点ID。
- `Offset.x / Offset.y`：
- 双击PostFeature: Init 应打开该面板编辑

### Button: CreateBody
Button in Toolbox 一键创建Body，支持选择多条BasePath后 按相同参数批量创建。
点击该Button后 弹出 Init相通的TaskPanel 完成创建Init PostFeature。

### Drill (SKIP IN THIS VERSION)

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
手动单型材的角落裁切，先沿BasePath端点切线定位切割平面的原点，再按法向量建立平面；将端头材料沿同一切线延长补齐至整个切割平面，切除平面外侧的多余材料，保留型材内部一侧。
延长时，按法相量方向延长直线（而非曲线）。

- `Side`：enum(`Start / End`)。
- `Extension`：控制切割平面原点，正数时 沿端点外向切线方向延长，负数时向回缩，支持FreeCAD表达式。
  - 该变量控制"切割面原点"位置 而非材料补齐长度的上限。（不能留下缺角或残余平端面。）
  - 例如：20×20 mm的居中截面沿Z方向从0延伸至100 mm，`Side = End`、`Extension = 10 mm`、`PlaneNormal = (1, 0, 1)`时，切面为`x + z = 110`；最终端面覆盖`z = 100…120 mm`，材料须补齐到120 mm。
- `PlaneNormal`：切割平面的非零法向量，以端点局部坐标系表示；平面原点为延长后的端点对齐点。
  - 截面法相量 和 端点切线 夹角范围为 0~80度，避免材料延长过长
- 补齐端头不明确或计算后不是有效Solid时，写入`ErrorMsg`。

### AutoTrim
用目标Body自动裁掉当前型材的端头重叠部分，要求"当前Body的BasePath"的端点 位于 "目标Body的BasePath"上。
仅切割端头，不切割Body内部。
- `Target`：目标PostFeature。
- `Clearance`：预留间隙，可以为负数，默认0。
- `PlanarCut`：`True / False`，是否使用平面切割，默认为`True`。
  - `PlanarCut = False`: 按 target's convex hull 切割self Shape
  - `PlanarCut = True`: 找到两Shape相交的第一个点，过该点以BasePath对应位置的切线方向建立平面，以该平面切割self Shape。
- `KeepEnd`：enum(None默认 / `Start / End`)，在哪个端头切割，若 仅有一个端头在target BasePath 上则该值无意义
- 若切割过程中出现多个可能，设置`ErrorMsg`，不继续切割。
具体算法见源码

### AutoMiterJoint
至少2个型材的BasePath端点在同一点相交时，自动生成对角接缝。各路径从公共端点指向内部的单位切向量记为`t_i`，两两夹角须满足`10° < angle < 170°`，支持非共面、曲线路径。
- prop `Controller`: `App::PropertyLinkGlobal`

**(App::FeaturePython) controller**
- prop `Inputs`: `App::PropertyLinkListGlobal` 各Body中位于 当前AutoMiterJoint之前的 "那一条PostFeature"。
  - 1Prop_ReadOnly + 2Prop_Transient + 8Prop_Output
- prop `DeleteListner`: `App::PropertyLinkListGlobalHidden` 指向各Body中的AutoMiterJoint 监听delete。
  - 1Prop_ReadOnly + 2Prop_Transient + 8Prop_Output
- prop `JointMode`: enum接缝规则
  - Equal: 所有型材平分
  - FirstPriority: Inputs[1] 占用最大空间，其余构件在剩余空间内平分。
  - FirstTwoPriority: Inputs[1]和Inputs[2]平分，其余构件在剩余空间内平分。
- prop `Clearance`: 接缝预留间隙，默认为0，可以为负数，切面向各自保留侧偏移`Clearance / 2`，若为负数则为重叠（显示为重叠即可）。
- prop `AutoJointPoint`: 默认开启，每次重算从Inputs的原始路径端点计算唯一公共端点，随Sketch和容器位姿变化更新。旧文档controller恢复时默认升级为自动模式；路径断开或公共端点不唯一时设置ErrorMsg。
- prop `JointPoint`：BasePath坐标系下的Joint端点
  - AutoJointPoint==True: 1Prop_ReadOnly + 2Prop_Transient + 8Prop_Output
  - AutoJointPoint==False: 可指定固定坐标
- prop `Tolerance`：端点和布尔运算容差。

处理顺序：
1. 检查端点在`Tolerance`内重合、路径类别和夹角满足要求。
2. 把各输入实体沿公共端点向外延长，覆盖整个接头区域，然后再按规则切割。
具体算法见源码

**AutoMiterJoint Panel**
双击PostFeature / Controller, 或点击工具栏中的按钮 打开GUI属性编辑器，修改上述值

**更新通知**
更新通知全部依赖FreeCAD内部机制，具体细节如下：
- `Body.AutoMiterJoint` 删除时， `Ctrl.DeleteListner` 对应值会自动删除，此时自动触发`Ctrl.execute()` 进而重算剩余Body
- "`Body.AutoMiterJoint`的前序PostFeaure" 更新时， `Ctrl.execute()` 会被自动触发 进而重算
- Ctrl 删除时，`Body.AutoMiterJoint` 因 `prop.Controller`变化 从而`PostFeature.execue()`会被自动触发
  - 当 无关联Ctrl时，应设置ErrorMsg，但保留当前PostFeature。（可能有其他Link仍然指向它）

### ALUAutoMount

使用连接件和紧固件连接铝型材，支持外置连板、内置连板和角码。

- Body内的ALUAutoMount完成开孔、开槽或局部裁切等Shape编辑。
- `Controller`：指向ALUAutoMountCtrl的Link。

**ALUAutoMountCtrl**
ALUAutoMountCtrl根据型材位置和连板参数计算螺丝孔位及连接方式。
记录选型，计算加工位置等。

**ALUAutoMountCtrlPanel**
当前PostFeature / Ctrl 的编辑器。

**Note**
仅允许使用编辑器和特定函数编辑，不允许通过修改属性编辑内容

## ALUBoard
仅限铝型材
选择一组连续的铝型材Body，用这些线生成一个贴在铝型材框上面的“面板/夹层板”。（可以为曲面）
- 要求其BasePath为闭合的线
- 要求其slot必须连续（可能Align和Offset导致不连续）
  - A. 围起来部分内侧slot 例如嵌入式层间隔板 生成的平面位置到slot边缘 无需进入slot
  - B. 围起来部分的侧面slot 例如桌面、侧板等 生成的平面位置到slot的中心线，无需覆盖slot
- 在实际的Shape中可能出现
  - 两型材固定在另一个垂直型材的两端，面板需绕过垂直型材
  - 两型材对接时可能有Clarance，将Clarance连线跳过组成一个完整的面

生成的Body如下格式
- Body (面板板材)
  - (`FeaturePython` ALUBoardInit) Init
    prop.inputs = `App::PropertyLinkListGlobal` 指向关联铝型材Body内部的PostFeature
    prop.slots = enum 动态属性 可选的Slots组合 按inputs动态匹配
    prop.thickness 默认为slot宽度（即使为侧面时）
    prop.extension 边延展范围 默认为0

**Toolbox Button**
点击按钮快速创建board

**Panel: ALUBoard**
快速修改Task，新建board 和 修改已有board时，共用这个Panel，双击Init弹出

## Other Tools

### SpatialEdgeMaker
在当前 Actived Body or Part中，对两个垂直的平面，快速从 sketch中的 Vertex Edge 新建 "三维空间中的 Edge"
- ToolBox Button: SpatialEdgeMaker 点击打开如下Panel (Task)
  - Active container: (hint only) 当前活动的 Body或Part
  - Active Edge: (hint only) 当前要编辑的Edge
  - Selected Input List: 当前已选择的Edge或Vertex
  - Buttons: 每个Button一行 功能见下文 若上述list支持该操作 则该Button可点击 否则变灰
    - 对应 Edge prop.Mode
    - 点击Buttons中的任意按钮 提交改动或新增Edge，随后上述内容清空，但Panel不关闭

在当前Active container中有Sketch，支持选择如下的组合 每一条都对应新增单个FeaturePython
* (OffsetEdge 平移创建边) SketchA.Edge + Vertex1 + Vertex2 + ... + VertexN : 绘制多个Edge, Link to SketchA.Edge (可以为直线、B-Spline), 沿着SketchA的法相量方向 平移至 SketchB.Vertex1 2 ... N 各个平面. (不旋转 Input=边+点点点)
* (OffsetEdge 平移创建边) SketchB.Vertex1 + SketchA.Edge1 + SketchA.Edge2 + ... + Sketch.EdgeN 绘制一组Edge, Link to SketchA.Edge1 ... N (可以为直线、B-Spline) 沿着SketchA的法相量方向, 平移至 SketchB.Vertex1 平面. (不旋转 Input=点+边边边)
* (NewProjectedLine 按投影创建Line) Vertex1 + Vertex2 + Vertex3 + Vertex4 : 在空间中找到一个点，其在两个平面产生的投影为(Vertex1, Vertex2), 另一个点的投影为(Vertex3, Vertex4), 将两个点连接为一条直线 Line. (要求Vertex均在Sketch中)
* (TrimEdgeB 裁切创建Edge) Edge + Vertex1 + Vertex2 : Vertex1和Vertex2两点在Edge上，新增Edge 仅保留所选Edge其中间的部分（通常用于裁切B-spline）
* 以下2个 要求Edge和Vertex 均在当前container.group范围内 可以在3D空间中也可以在sketch中)
  * (EdgeTranslateB 创建Edge起点对齐)ge1 + Vertex1 + ... + VertexN : Shadow Edge1 将其起点移动到 Vertex1 ... N 各个点 与之重合
  * (EdgeTranslateE 创建Edge终点对齐) Edge1 + Vertex1 + ... + VertexN : Shadow Edge1 将其终点移动到 Vertex1 ... N 各个点 与之重合
  * (NewLine 两点创建Line) Vertex1 + Vertex2 : 直接将 Vertex1 + Vertex2 连接成一条Line

`FeaturePython` Edge
- prop.Input `App::PropertyLinkSubListGlobal`: 按选择顺序保存 Vertex / Edge 原生子元素引用，包含重复选择；草图使用上述内部几何映射。
- prop.InputCount `App::PropertyInteger`: 隐藏的预期输入数量。原生 LinkSubList 删除源对象时移除相应项，数量不符须报错，不能悄悄减少批量输出。
- prop.Mode `enum`: 以哪种方式跟踪边 (OffsetEdge, NewLine, ...)

双击Edge打开Panel 进入编辑模式 并将其Input填入 Selected Input List
If Active container is `PartDesign::Body`: Using `PartDesign::FeaturePython Edge` 并且 `BaseFeature` 为空 (不存在先后加工顺序)
If Active container is `Part`: Using `Part::FeaturePython Edge`

注意: 两种OffsetEdge，均为沿着法相量平移，没有侧移，也没有旋转。

### Toolbox: 从两个vertex创建Edge
工具栏上的按钮，从选择的两个vertex创建直线Edge

### Toolbox: 从闭合的Edge创建面
工具栏上按钮，从选择的闭合 Edge/Line 创建平面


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
- Bosch：[XML 字段参考](sources_bosch_framepro/XML_Field_Reference.md) / [vendor config](../vendor/bosch_framepro/config.py)

**铝型材Profile要求**
- AlignID一般包括如下内容:
  - middle, 以及 middle 在XY方向型材最外侧点（用于靠墙）
  - 每个槽Slot中间 靠近型材外缘的点，以及两个相邻点的中间部分
    - If a corner is near the 'B' and 'C' slots, name that AlignID = cornerBC.
    - If it is on the same line as adjacent points, AlignID = midBC.
  - 每个 center 例如 2040有两个center

## Idea

### 多Feature联动调用链的几种可能
**By HiddenLink AutoRemove**
Body A
    - PartDesign::FeaturePython InitA
    - PartDesign::FeaturePython A1
        prop.LinkArg = App::PropertyLinkGlobal(XXCtrl)
Body B
    - PartDesign::FeaturePython InitB
    - PartDesign::FeaturePython B1
        prop.LinkArg = App::PropertyLinkGlobal(XXCtrl)
Part::FeaturePython XXCtrl
    - prop.InputStep = App::PropertyLinkGlobal(InitA, InitB)
    - prop.DeleteListener = App::PropertyLinkGlobalHidden(A1, B1)

其中
- `XXCtrl.prop.InputStep` 例如A的前序变化时，可以通知B
- `XXCtrl.prop.DeleteListener`当A1删除时，其DeleteListener对应的值会消失，从而触发`XXCtrl.execute()`重算，进而`B.execute()`被触发

**By 2-step Feature**
Body A
    - PartDesign::FeaturePython InitA
    - PartDesign::FeaturePython A1Prev
    - PartDesign::FeaturePython A1Draw
        prop.LinkArg = App::PropertyLinkGlobal(XXCtrl)
Body B
    - PartDesign::FeaturePython InitB
    - PartDesign::FeaturePython B1Prev
    - PartDesign::FeaturePython B1Draw
        prop.LinkArg = App::PropertyLinkGlobal(XXCtrl)
Part::FeaturePython XXCtrl
    - prop.InputStep = App::PropertyLinkGlobal(A1Prev, B1Prev)

其中
- "A1Prev和A1Draw" 是一体，通过内部脚本控制 两个同时删除，以此保证 "删除A1Draw时 联动删除A1Prev"，然后被动触发`XXCtrl.execute()`



## Spike-Dev-Record

**Mount Port 与 SubShapeBinder 定位实验（2026-12-02）**

将紧固件定位语义定名为 **Mount Port**：它是带稳定名称的完整坐标系，不是只有位置的 Mount Point，也不是具体实现对象 SubShapeBinder。当前 `ALUAutoMount` 由 PostFeature 同时发布具名 `App::PropertyPlacement` 和 Ports 映射；原生 Joint 保存 `MountFeature / MountPort`，`Placement1`表达式读取具名坐标系，`repair_ports()`仅刷新临时`VertexN`引用。

FreeCAD 1.1.4生产夹具实测：同步 SubShapeBinder 可复制端口顶点位置，但不携带端口旋转；放入移动中的TPlate Body后坐标还会被Body位姿再次变换。QuickMatch移到新增Miter之后，端口从`Vertex217`变为`Vertex209`，受管Joint变化会先抑制Ctrl供复核，`update_alu_auto_mount()`再按当前端口重建；binder则丢失子元素并退化为整Compound，必须显式重绑。以binder顶点驱动Body时仅Translate/MidPoint可用，前者保留旧旋转、后者变为单位旋转，均不能恢复Mount Port坐标系；同时会与Assembly Joint形成第二个位姿驱动。修改型材AttachmentOffset会经现有依赖使方案失效并清空Joint子元素，恢复后具名端口和Joint可自动恢复，不需要binder。

结论：SubShapeBinder不能作为Nut/Bolt/TPlate的定位契约，也不能替代PostFeature移动/删除监听或Attachment状态跟踪。移动由成员`BaseFeature`重接和`MountArg.DeleteListener`保持身份，删除由DeleteListener数量/链接校验报错；AttachmentSupport、MapMode、AttachmentOffset经Body位姿及PostFeature依赖键传播。若以后必须区分“用户手工改过属性”而不只判断结果位姿，应新增 **Attachment State** 签名/observer，而不是binder。保留`Mount Port Placement + MountFeature/MountPort + MountArg.DeleteListener + repair_ports + native Joint`。binder仅可作为按当前Mount Port重新生成的可选显示几何，不拥有语义身份，不参与硬件Body定位。复现和边界见 [spike_MountPortBinder](../freecad/framelab/dev/spike_MountPortBinder/README.md)。

**AutoMiterJoint：旋转截面的外墙边界（2026-11-30）**

修复当前 Sink 接头中 ALU-SinkUser 越过 ALU-SinkWndWall / ALU-SinkWndV 共用外墙平面的问题。ALU-SinkWndV 的 Init.Angle 为 9°，原 `_member` 却按未旋转的路径坐标系计算 cap_bounds、延长包络和对角分割平面；该包围盒把实际截面外的空间当作可用 stock，FirstPriority 因此延长出多余材料。现将 ProcessData.angle 合入端点截面坐标系，再计算边界和分割平面；不移动 Body/BasePath，也不改变接缝优先级。

当前 AutoMiterJointCtrl 已按修复后的算法重算，ALU-SinkUser 越界体积由 1264.8036507 mm³ 降为 0；三个输出均为有效单实体、互相重叠体积为 0、ErrorMsg 为空。Body 位姿、输入路径、FirstPriority 参数及三根型材远端材料保持不变。仅运行该案例新增回归与当前文档定向检查，不运行其他测试。结果：`freecad/framelab/dev/temp/sink_wall_miter_fix.json`。

**Body 内部引用的 Child scope（2026-11-30）**

Body.BasePathReference 使用 `App::PropertyLinkChild`，与内部 binder 的父子关系一致。原 `PropertyLink` 的 Local scope 会令 Body 原生范围检查失败；FreeCAD 的警告列表收集对 GeoFeatureGroup 使用另一种范围解释，因此显示 N/A。当前 ProfileBody 已替换该动态属性类型，连续三次强制重算无新增范围警告，几何与位姿不变。12 项 attachment / assembly 检查通过，包括保存恢复后的属性类型、跨容器移动和内部辅助对象删除。报告：`freecad/framelab/dev/temp/body_child_link_scope_checks.json`。

**Body 内部路径引用与已导入 Bosch 对齐点刷新（2026-11-30）**

BasePathReference 改为 Body 内隐藏的 `PartDesign::SubShapeBinderPython`，不再创建同级辅助对象。Python 代理维护原生 LinkSub 跟踪；辅助几何保持在 Body 父坐标系，避免随 Body Placement 产生反馈。非实体 binder 不参与 BaseFeature / Tip 历史，随整个 Body 删除；容器移动、路径变更和保存恢复保持有效。此实现替代上文的 sibling 路径引用设计。

Bosch vendor 新增保存资产复用/恢复时的 AlignmentPoints 刷新入口，保留资产对象和使用者链接。当前 ktcn/ProfileBody 已替换为内部 binder，几何和位姿不变；2040 截面使用 `middle`、`center0/center1`、槽位外点、`corner*` 和同墙槽位的 `midBC/midEF`。与这些点重合的 `middleX* / middleY*` 不重复显示。

FreeCAD 1.1.4 定向检查 53 项，51 项通过。两个失败在原始 attachment.py 下同样复现：草图端点引用在 redo/保存后偏移，以及 unsafe-parent 测试的 Undo 边界包含先前创建的容器。未改变这些断言。报告：`freecad/framelab/dev/temp/internal_path_checks.json`；原始代码对照：`internal_path_baseline.log`。运行时保留用户当前 Task panel，未保存用户文件。

**其余子元素输入审查与全量测试（2026-11-29）**

审查 SpatialEdge、Face、Body 路径的工厂、Property editor / Python 直接赋值及重算读取路径，均使用共享捕获与解析。修复两处外部几何遗漏：ExternalEdgeN 读取先恢复原生 mapped name；显示/缓存支持 `e` 身份，顶点缓存不依赖临时 BRep hash。新增 SpatialEdge NewLine / EdgeTranslateB 在删除临时本地边后继续跟踪外部共享顶点，以及 Face / Body 路径外部边在增删本地边后的几何与空闲缓存检查。装配生成的 Ports 由现有语义名称及 repair_ports 刷新，不改为固定 Vertex 编号输入。

运行标准 `test/run_freecad.py`：292 个测试方法，285 个通过，7 个方法未通过；unittest 报告 7 failure entries（包括同一测试的 3 个 clearance subtests）和 2 errors，无 skip。20 个子元素跟踪回归全部通过。剩余项均在斜接：正 Clearance 仍接触、端面角平分面及对称体积断言、角度错误文本不匹配、两个曲线路径连接被判定 disconnected，以及先前已记录的 10 mm 位移未报错断言。未修改斜接算法或放宽这些断言。

用户文档对象列表、SinkSurface geometry IDs、Line029 / Line030 端点及长度在全量运行前后相同；没有遗留测试文档，两条 Line 均保持有效、880 mm、无错误。结果与 traceback：`freecad/framelab/dev/temp/full_tests.json` / `full_tests.log`；保留检查：`full_tests_user_model.json`。

**SinkSurface 删除 Edge2 / Edge3 后保留 Line 顶点引用（2026-11-29）**

本次仅验证用户指定的当前文档案例，不运行其他测试。Line029 的 SinkSurface 端点原为 `;g29v1`，通过 Coincident 约束关联外部端点 `;e28v2`；Line030 原为 `;g30v2`，关联 `;e26v1`。原捕获选择临时本地边的身份，删除边会失效，即使共享的外部顶点仍存在。新增沿有效 Coincident 约束图优先捕获 defining external endpoint 的规则。

先在不移动端点的前提下将这两个引用捕获为外部身份，再实际删除当前 Sketch019.Edge2（g29）和 Edge3（g30）。两条 Line 均自动更新为有效、Up-to-date、ErrorMsg 为空，长度均为 880 mm，端点坐标不变；内部索引分别从 vertex7 / vertex10 自动更新为 vertex3 / vertex6，外部身份不变。删除操作保留在当前文档中，可 Undo。记录：`freecad/framelab/dev/temp/sinksurface_delete_case_result.json`。

**Property editor 重新选点与 App::Link 对比（2026-11-29）**

检查 Line029/Line030 发现 GUI 编辑后的公开 `VertexN` 与工厂捕获的内部 `vertexN` 混用。补齐原生属性变更入口的捕获，复用 geometry ID / PointPos；保留原生重命名通知的 shadow map，不反复重设。新增直接属性编辑、Undo/Redo/保存恢复、路径和 SpatialEdge 重新选择回归，Face 同时验证原生 Edges 属性编辑；80 项定向检查通过。当前两条线已规范化其现有引用，端点坐标及长度均不变（880 mm、1184.762744 mm）。

核对官方 Std_LinkMake/Std_LinkMakeRelative 文档与 FreeCAD 1.1.4 的 Link.h、Link.cpp、CommandLink.cpp、PropertyLinks.cpp。App::Link 的 PropertyXLink 和 PropertyLinkSub 均调用 updateLinkReference；在独立矩形草图的同一 construction/恢复操作中，两者均发生公开边引用错绑，使用显式公开 mapped names 也复现。Relative 仅额外启用 LinkTransform。因此当前 Mod 保留直接 LinkSub 输入，补齐捕获入口，不用额外 Link 包装对象替代输入属性。研究记录见 spike_SubelementTracking。

**Line 创建：带 history 的草图顶点（2026-11-29）**

修复选择 `AluminumXY.Vertex14` 与 `SinkSurface.Vertex3` 时错误提示 geometry deleted。前者的有效公开映射为 `;g1v1;SKT;:H,V;:H,V.Vertex14`，原解析错误地要求 `;SKT` 后立即出现点号，将带 history 后缀的公开映射当作内部引用。改为遵循 SketchObject::hasSketchMarker 的 `;SKT` 检测，并允许捕获映射中的原生 history；公开编号显示及缓存支持这些别名。新增真实 ElementMap history 别名和 defining external vertex 回归；77 项定向测试通过。当前文档成功创建 `Line029`，长度 880 mm，两个端点保持原生几何引用。

**草图子元素稳定引用（2026-11-29）**

在线查阅 FreeCAD 1.1.4 源码，并在当前 1.1.4（4fd3bf320，OCCT 7.8.1）运行独立文档验证。普通 LinkSub 能跟踪多数公开编号变化，但闭合矩形增加一条前导线后，将第一条边切换 construction，可触发公开拓扑缺失时的几何缓存回退，使引用错误地改到邻边；恢复 normal 后仍错误。改用 SketchObject 原生内部 geometry ID / PointPos 映射，避免公开 Wire 排序及该缺失回退。SpatialEdge 的 Input 改为单个 LinkSubListGlobal，移除 InputElements 和隐藏 References；Line、Face、Body 路径统一捕获/解析草图引用。保留 Body.BasePath 等真正的对象引用。

研究依据、最小重现和验证入口见 `freecad/framelab/dev/spike_SubelementTracking/README.md`。旧 FCStd 无迁移逻辑，需重新创建。

当前定向验证共运行 90 项，89 项通过，包含新增的 13 项子元素跟踪回归；另 1 项既有 `test_joint_setting_and_member_motion_invalidate` 期望移动 10 mm 后斜接报错，但当前斜接仍允许该位置。将路径引用恢复为修改前的公开编号方式后，该断言同样失败，未修改无关斜接实现或放宽该断言。脚本修改已有 B-spline pole 时必须保留原 geometry ID（先取 `sketch.Geometry[index]` 再编辑）；全新几何替换原项会产生新 ID，旧引用保持 missing。

**SpatialEdgeMaker Task 顶点拾取修复（2026-11-29）**

修复 Task 打开时，点击草图 B-spline 端点却加入 Edge 的问题。原先 getObjectInfo 只取最近的单个命中，未应用 FreeCAD 原生顶点优先规则；改用 getObjectsInfo，按原生 SoFCUnifiedSelection 的规则，在最前方显示对象的同位置命中中优先 Vertex，再选 Edge，避免选到后方对象。重复点击追加、预览和拖动排序保持有效。

FreeCAD 1.1.4 中 32 项 SpatialEdgeMaker 及 16 项相关回归共 48 项通过。新增实际视口点击检查，对比普通视图与 Task 中的 Part Line、Sketch Line、Sketch B-spline 端点及边中部，覆盖重复顶点和全局 Vertex-only 选择过滤器；验证后恢复用户原有过滤器和 Task 输入。树双击测试使用唯一标签定位，避免其他已打开文档中的同名 Edge 干扰。

**SpatialEdgeMaker 单对象多边与紧凑 GUI（2026-11-29）**

按最新设计，每次模式按钮只创建或更新一个 FeaturePython；多目标复制保存在同一对象的 Compound Shape 内，Input 保留整组有序关联。OffsetEdge 同时支持一条边到多个顶点平面，以及多条草图边到一个顶点平面；编辑时整体替换当前 Edge，不新增额外对象。提交前校验全部输入，一次 Undo 撤销整次操作。

Active container、Active edge 与各自数据同排显示；Selected inputs、Remove input、Clear inputs 同排显示。移除上移、下移、复制按钮，改用鼠标直接拖动列表排序，在三维视图重复点击可追加同一输入。相机拖动不追加输入。新增默认开启的 Preview 复选框，悬停或聚焦可用模式按钮切换预览；琥珀色虚线几何只存在于场景图，不进入文档和 Undo，不可选中，随源几何变化更新，关闭或无效输入时清理。

FreeCAD 1.1.4 中 31 项 SpatialEdgeMaker、9 项闭合边 Face、5 项既有 GUI 和 2 项 Body 激活/关联 Line 回归共 47 项通过，包含真实视口重复点击、鼠标拖动排序、预览切换与清理、无文档修改的预览、多边重算与保存恢复、嵌套位姿、Body 原生历史及 Undo/Redo。鼠标排序在列表内处理，不调用 macOS 原生拖放会话。说明见 [spike_SpatialEdgeMaker](../freecad/framelab/dev/spike_SpatialEdgeMaker/README.md)。

**SpatialEdgeMaker 多目标复制与直连（2026-11-29）**

按更新后的设计将四顶点投影模式改为 `NewProjectedLine`，新增直接连接两个草图或空间顶点的 `NewLine`，要求输入在活动容器 Group 范围内。OffsetEdge、EdgeTranslateB、EdgeTranslateE 支持一个 Edge 和多个目标 Vertex；每个目标生成独立关联边，复制保留曲线且不旋转。新增 `apply_spatial_edges` API，先校验所有目标再一次提交；编辑时第一个目标更新活动 Edge，其余目标新增 Edge，整次按钮操作只占一个 Undo。Task 提供六个模式按钮，提交后清空输入并继续打开。已有四投影 NewLine 对象恢复为 NewProjectedLine，避免和新直连模式混淆。

FreeCAD 1.1.4 中 28 项 SpatialEdgeMaker、9 项闭合边 Face、5 项既有 GUI 和 2 项 Body 激活/关联 Line 回归共 44 项通过，覆盖多目标曲线与独立链接、批量编辑和 Undo/Redo、无效末项整批拒绝、模式保存恢复，以及 Body Tip、加工链接与可见性保持。接口和复现说明见 [spike_SpatialEdgeMaker](../freecad/framelab/dev/spike_SpatialEdgeMaker/README.md)。

**SpatialEdgeMaker 空间关联边（2026-11-29）**

实现 `FrameLab_SpatialEdgeMaker` 工具栏命令、持续选择 Task 和 `create_spatial_edge / update_spatial_edge` API，支持 OffsetEdge、NewLine、TrimEdgeB、EdgeTranslateB、EdgeTranslateE。按真实点击顺序保留投影配对，校验草图平面垂直及公共轴坐标一致；曲线复制和裁切保留原始 BRep，不用折线替代。平移模式要求输入位于活动容器 Group 范围内。Input 使用所要求的 PropertyLinkList，InputElements 显示子元素名，隐藏 References 用原生 LinkSubList 跟踪拓扑重命名，并保持跨草图交替选择及重复投影的顺序。

Part 内创建 Part::FeaturePython，Body 内创建 BaseFeature 为空的 PartDesign::FeaturePython；保留已有 Tip、实体和加工链接。独立 Body 边使用原生 Part BRep 显示器，避免显示一条边时隐藏其他边和实体；恢复文档后重新应用已保存的参考边可见性。双击树中 Edge 打开相同编辑面板；每次模式按钮独立提交并清空输入和活动边，Panel 保持打开，Close 不撤销已提交操作。选择及文档监听随面板关闭清理，支持嵌套容器变换、错误清空与恢复、缓存、Undo/Redo 和保存重开。

FreeCAD 1.1.4 中 20 项 SpatialEdgeMaker、9 项闭合边 Face、5 项既有 GUI 和 2 项 Body 激活/关联 Line 回归共 36 项通过；包含实际树行双击、草图边重编号、重复投影、Body 可见性与原生历史保持。Undo 检查在 MCP 外层事务关闭后的 GUI 回调中运行。复现模型、脚本入口及测试说明见 [spike_SpatialEdgeMaker](../freecad/framelab/dev/spike_SpatialEdgeMaker/README.md)；未跑无关全量测试。

**ALUBoard 关联面板（2026-11-28）**

实现 `FrameLab_ALUBoard` 工具栏按钮、共享创建/编辑 Task Panel，以及 `board_plans / create_alu_board / update_alu_board` API。输出为原生 Body + `ALUBoardInit` Init；`Inputs` 固定链接所选铝型材 PostFeature，`Slots` 根据实际槽口、AlignID、XYOffset、Angle 和曲线平行传递动态匹配。内嵌板到内侧槽口，厚度居中；侧板到槽中心线，厚度向外。默认厚度取所选槽口最小宽度，Extension 支持正负。原始 BasePath 必须闭环，加工后实际实体的 Clearance 不会切断面板边界。创建时捕获同容器内其他铝型材 PostFeature 为 Obstacles，按实际 Shape 避让立柱；新增或跨容器障碍可通过 API 显式指定。原生全局链接参与重算，不自动追随后续 Tip，以免形成依赖循环。

平面、圆柱和线性拉伸 B-spline 曲面采用专门构造，其他曲面通过对应槽轨迹、厚度校验和缝合生成；避免对一般 B-spline 面调用可能耗时且失败的整体 offset。曲线正向延展按弧长延长端部 Bezier 多项式，负向裁短。结果要求有效单实体；输入错误清空 Init.Shape 并设置 ErrorMsg，槽组合失效时保留原选择，不静默换面。FreeCAD 1.1.4 中 19 项 ALUBoard、9 项闭合边 Face 和 5 项既有 GUI 回归共 33 项通过，覆盖曲线及正负延展、立柱避让、槽位偏移、默认厚度、失效恢复、固定输入、缓存、容器变换、事务、Undo/Redo、保存重开和双击编辑。原生 UndoCount 检查在 MCP 外层事务关闭后的 GUI 回调中运行。复现模型和接口说明见 [spike_ALUBoard](../freecad/framelab/dev/spike_ALUBoard/README.md)；未跑无关全量测试。

**从闭合边创建关联 Face（2026-11-28）**

新增工具栏命令 `FrameLab_FaceFromClosedEdges` 和无 GUI API `create_face(links, parent=None)`。支持跨 Line、Sketch 选择无序 Edge，以及选择整个 Line/Wire；`Edges` 保存全局子元素链接，源边或容器位姿变化时重算。输出放入激活的 Part/Assembly，不进入 Body。优先创建平面，四边非共面边界尝试保留原曲线的 ruled surface，其他边界通过 OCCT filling 创建并校验边界误差；开放、分离、分叉或交叉边界拒绝创建。源边失效时清空 Shape 并设置 `ErrorMsg`，恢复后可重算。FreeCAD 1.1.4 中 `test/test_face_freecad.py` 的 9 项测试通过，覆盖 Sketch B-spline/Line 混合边界、非共面 filling、容器变换、错误恢复、Undo/Redo 和保存重开；实际 `Line027.Edge1 / Sketch033.Edge4 / Line029.Edge1 / Sketch030.Edge13` 边界生成有效曲面，面积约 627527.99 mm²。

**基于截面墙面与共享分区的 AutoMiterJoint（2026-11-20）**

查阅二体/分支斜接、二维/三维直骨架、OCCT General Fuse 与有根图分区资料。切面由实际截面外墙的斜投影确定，等宽为角平分面，异宽使用匹配对角面；不再强迫三个独立切面共用一个拟合点。一次 General Fuse 建立包络/切面的共享分区，显式处理循环偏好与不连远端的楔块；沿已有面归属和精炼，不新增修补平面。允许 180° 对向构件和无共同三重体积的连通接头。加工仍限于延长 stock 的两两交集，保留域外远端连通材料并移除切离的废料，不移动 Body/BasePath。模式切换缓存延长 stock 和域外原材料，源几何、位姿、选端、间隙或公差变化时失效。

72 组实心截面和 30 组 Bosch 槽型截面定向验证通过，覆盖两体多角度、120° 三分支、空间正交、2040 配两根共面 2020、多角度及错位端面；另检查优先模式与独立双体一致、无新增悬空端面/冗余同面边、刚体变换、正负间隙、链式重算、缓存、Undo/Redo 和保存恢复。当前文档三根均为 cornerCD；第三根轴线约 0.312183 mm 偏差留下的真实窄边不能在“只加工交集”限制下消除，不伪称完全无露面。研究、算法边界与可编辑 Bosch 示例生成入口见 [spike_miter_partition](../freecad/framelab/dev/spike_miter_partition/README.md)。未跑无关全量测试。

**FirstTwoPriority 同级斜接与反向端面修正（2026-11-20）**

每个优先级使用本级截面中心轴拟合分界点；高优先级先完成连续的同级斜接，后级只接收前级实际未占用区域。修正第三根改变 ALU001/ALU002 的 45° 分界，以及 ALU001 越过同级型材包络后重新获得材料产生反向端面的情况。当前 AutoMiterJointCtrl003 已更新：原约 133.17 mm² 反向端面为 0，配合面相对、三根无重叠，Body/BasePath 坐标保持不变。新增与独立双型材斜接对比、45° 共面接触、同级互换、模式切换和保存恢复定向检查；不跑全量测试。

**角点 AlignID 与偏置/错轴端部斜接（2026-11-20）**

Bosch 相邻槽面交点新增 cornerAB、cornerBC 等 AlignID，同面槽跳过，包含 L 型内凹角与圆角的虚拟墙面交点。自动斜接按局部端部选端、按实际截面中心轴拟合分界位置，允许 BasePath 不共点；所有延长端部必须有共同 stock 区域，仅在两两相交范围内分配材料，范围外恢复原实体，保持所有 Body/BasePath 位姿与坐标。工作域采用定向截面外包络封闭槽孔，输出保留真实截面与前序加工，避免填入配合方槽腔。修正当前 ALU001/ALU002 偏置参考造成的越界伸出，以及三根端点相差 0.312183 mm 无法斜接的问题；不平移输入。覆盖域外材料保持、无重叠、选取顺序、正负间隙、优先模式和保存重开。仅运行定向检查，不跑全量回归。

**批量创建保持逐根默认 ReferenceDirection（2026-11-20）**

create_bodies 不再为整批路径选共同参考向量，改由 create_body 对每条路径分别使用默认 X、平行时退到 Y。创建面板默认逐条自动处理；关闭自动选项后仍可统一手动设置，预览切回自动时恢复各根默认值，不重建 Body。当前文档 Init、Init001、Init002 已从 (1,1,1) 恢复为 X、X、Y。10 项定向检查通过，包括旋转容器下批量/单独实体一致、重复预览、手动覆盖、Undo/Redo 和批量单次 recompute；未跑全量测试。

**Bosch 直接 XML 数据源与新 AlignID（2026-11-20）**

`vendor/bosch_framepro/config.py` 直接解析 `Components/` 的六份 XML，包含 metric 与 inch 型材；inch 的截面长度、面积、惯性矩和线密度在入口统一换算为 mm、mm²、mm⁴、kg/m。AlignID 为 `middle`、原始 CenterLines 顺序对应的 `center0...`、槽位外点 A/B/C...、相邻墙面的 `cornerAB...` 和同墙槽位的 `midBC...`。`middle` 始终独立保留；`middleXMin / middleXMax / middleYMin / middleYMax` 仅在没有已有点占据同一坐标时显示。FEM 直接读取 `Area / Ix / Iy / Density / LinearDensity` 的带单位属性；XML 原值仍单独保存在 `Reported*` 属性中。

**全部 Bosch 截面定位数据固化（2026-11-20）**

全部 100 条型材资产记录完成处理：98 个可用截面共 844 个定位点已写入 vendor/framepro.json 和 section_validation.json；2 个未闭合源轮廓仍禁用。记录实际 DXF 外包框、模数和 DWG/DXF 来源哈希，导入直接使用固化数据；重建导入器只保留哈希匹配的定位数据。新增 FreeCAD 构建脚本和一次事务刷新文档内全部 Bosch 型材/Init 的入口，验证坐标重算、缓存导入、链接保留及 Undo/Redo；重复构建结果一致。目录别名与源索引分离，避免重建污染别名。详见 [spike_BoschAlignment](../freecad/framelab/dev/spike_BoschAlignment/README.md)。

**Bosch 截面 AlignID 与靠墙定位（2026-11-20）**

定位点按实际 DXF 轴向与几何外包框生成，不使用 XML 的 xDim/yDim 作为几何坐标。规则矩形截面新增模数单元中心及其到四个外侧支撑面的投影，坐标去重；3842993696 包含整体中心、X=±10 的两个 20 单元中心，以及 X=±20 / Y=±10 的六个外边界定位点，共 9 点。采用不依赖显示三角网格的精确外包框。已有 Init 在资产 AlignmentPoints 变化时刷新原生枚举，保留有效选项。覆盖 98 个可用 Bosch 截面、靠墙无干涉、旋转与保存重开。说明：[spike_BoschAlignment](../freecad/framelab/dev/spike_BoschAlignment/README.md)。

**L 侧连板、角度角码与 FEM 字段（2026-11-20）**

型材选择改为 Profile 1 / Profile 2，支持任意世界方向。L 侧连板检查正反侧及四个面内方向，可在中间和角落装配；R 连接件新增角落覆盖。两安装面端口直接解刚体位姿，加入明确尺寸的 45° / 135° 外置角码示例及螺丝、槽螺母；不将 Bosch 源库的端面 45° 套件冒充外置角码。新增有量纲的截面面积、质心、面积惯性张量和正负侧弹性截面模量，图纸值独立保存；cm³ 的“弯矩”按截面模量解释。密度、线密度、单件质量及极面积惯性矩/扭转常数分开。全部 105 个可生成型材完成检查，79 个至少一项图纸/几何差异超过 5%；无已注明密度，禁止静默猜值。FEM 接口接受显式材料常数或原生材料字典，生成原生材料和随 Body Tip/世界位置更新的纯实体几何；通用 Quantity 重开时恢复量纲。详见 [spike_ExtendedMounts](../freecad/framelab/dev/spike_ExtendedMounts/README.md)，审计与回归报告见 dev/temp。

**QuickMatch 归组、命名与连接件扩展（2026-11-20）**

新建 Ctrl 实际归入对应 MatchGroup；分组默认采用 `ALU1_ALU2_MatchGroup01`，原生 Joints 下的自有固定约束采用 `ALU1_ALU2_Fixed001`，序号避免冲突。VendorReference 的所有新导入资产使用 `asset_id (label)`。新增 INNER GUSSETS R、3842523511 BRACKET 20/20 随件紧固套件及 13 款 QUICK CONNECTOR。完整保留源实体，快速连接件按 XML 孔规则加工；D9.8 使用型材 ModularDimension 计算 `p/2`，只移动对应套筒和螺钉，保留 O 形圈。R 系列检查两腿互换与实体干涉；所给 N6/N8 T 组合存在干涉时拒绝生成，不隐式增加无依据的加工。93 项连接件、已有装配、资产、核心及 GUI 回归通过，包括命名、旋转 Assembly、缓存、抑制、Undo 和保存恢复。采用新 schema，不迁移旧文件。

实现与示例：[spike_QuickMatchConnectors](../freecad/framelab/dev/spike_QuickMatchConnectors/README.md)。

**Bosch FRAMEpro 资产与 ALUAutoMount（2026-11-19）**

从 `sources_bosch_framforge` 导入全部命名 XML 记录、料号和显式模型变体，保留高/低模选择、来源及 SHA-256。100 个型材 DWG 转换为 DXF；98 个通过 FreeCAD 截面验证，2 个因源轮廓未闭合禁用。导入器按选择加载 STEP，原始多实体总成不擅自抽取实体。ALUAutoMount 新增双垂直安装面的角码模式，已用 Bosch 2020、3842551596 角码和3842523135 槽螺母完成 T 型装配与端面攻丝组合；M4×8 螺丝保留明确的示例尺寸标记。左右角位置、原生 Joint、复用紧固件、实体干涉、属性抑制、保存恢复和缓存均有专项检查。

资产契约、边界与复现：[spike_BoschAutoMount](../freecad/framelab/dev/spike_BoschAutoMount/README.md)。

**ALUAutoMount（2026-11-19）**

已实现直线垂直 T 型装配的侧连板与端面攻丝两种连接，可叠加在同一对 Body 上。QuickMatch 通过 Global Link 读取独立 Arg；Ctrl 管理原生 Joint，Hidden owner/deletion 链接隔断回路。新增、编辑共用 Task Panel，所有 controller/Arg 属性为只读 Output，修改通过 `update_alu_auto_mount`；Joint 参数修改会抑制对应装配。Shape 中真实新增安装顶点，以稳定名称维护 Joint 引用，处理抑制、拓扑变化及 Undo 后的原生 TNP 失效。示例资产明确标为开发尺寸，攻丝输出简化孔形和螺纹加工记录；未知槽腔/攻丝信息不猜测。无关或强制 touch 重算复用几何缓存。

实现、API、边界及复现：[spike_ALUAutoMount](../freecad/framelab/dev/spike_ALUAutoMount/README.md)。

**Body Tip 与原生 Joint 抑制**

FreeCAD 1.1.4实测：Joint.Suppressed 的原生表达式可依赖各自 Body.Tip，实现单根型材回退 Init 时只抑制对应 Joint、恢复后重新参与求解。Ctrl 若保留 Joint 清单须使用无依赖的`App::PropertyLinkListHidden`；普通 LinkList 会形成`Joint → Body → QuickMatch → Ctrl → Joint`环。任意加工链可由独立 TipGate 沿 Tip.BaseFeature 回溯输出 Active，再驱动 Joint 表达式。Tip 回退不会阻止后序 QuickMatch.execute。16项检查（含1项循环负例）、求解残差、稳定重算及保存重开通过。
测试记录：[spike_TipJoint](../freecad/framelab/dev/spike_TipJoint/README.md)

**Controller、Body 附着与原生装配引用**

FreeCAD 1.1.4实测：`Draw → controller → Init`（含App::Link中转）无环；controller强引用原生Joint后出现`Body → Draw → controller → Joint → Body`循环，重复重算不能稳定结束。将Joint收进controller.Group还会使其离开Assembly.Joints，solve()虽返回0但约束未生效。Joint独立归组可稳定求解，但有附着的B1在面内移动后重算可能被AttachmentOffset拉回。15项检查含4项负例，鼠标拖动尚未验证通过。
测试记录：[spike_AssemblyController](../freecad/framelab/dev/spike_AssemblyController/README.md)

增量实验：controller收纳附着到B2中心的Datum，会额外形成`B2 → B2Draw → controller → Datum → B2`循环。Joint直接引用Datum还会移动Datum，使其偏离B2中心。将Datum/Joint独立归组并把距离连接点归属B2后，`len=30/35/40`的三约束联合求解、更新及保存重开通过。新增13项检查含错误结构及不可行长度负例；原生solve()==0仍须配合几何残差检查。
测试记录：[中心Datum与距离约束](../freecad/framelab/dev/spike_AssemblyController/DISTANCE.md)

Datum改为附着B2Init后，自身引入的回路消失，但controller持有Joint的回路仍存在。当前Init=10³、接触面x=50时中心到面最短45mm，len=30无解，len=50对照可求解。外层B2位姿变化还可能不触发Datum更新。6项增量检查见[Init中心Datum](../freecad/framelab/dev/spike_AssemblyController/INIT_CENTER.md)。

**原始Body的原生装配求解**

FreeCAD 1.1.4实测：原生Joint直接引用同一Part内的原始Body即可求解，无需Link；两平面Distance=0允许面内滑动和绕法线旋转。GUI选面和拖拽均解析到外层Part，因此脚本能求解不代表GUI能单独拖动内部Body。将B3放到Assembly直属层级后，原生鼠标拖拽可沿贴合面移动。求解可覆盖已附着Body的Placement，但不会同步AttachmentOffset。
测试记录：[spike_AssemblyBodies](../freecad/framelab/dev/spike_AssemblyBodies/README.md)

**execute()调用链**

手动删除被Link引用的PostFeature时，FreeCAD会清空直接下游的Link并调用其`execute()`。实验中若该`execute()`抛异常，当前对象变成Invalid，更下游不会继续重算，仍可能显示`Up-to-date`。因此正式实现不依赖异常传播，而是用`ErrorMsg`显式传递状态。

测试记录：[spike_PostFeatureInvalid](../freecad/framelab/dev/spike_PostFeatureInvalid/README.md)

**Attachment和Link双向同步**
验证ALUAutoMountCtrl和TPlate的双向同步方式，通过FeaturePython回调更新prop.Attachment和Link，未针对效率优化。
测试记录：[spike_AttachmentSync](../freecad/framelab/dev/spike_AttachmentSync/README.md)

**Body Position与只读Datum**
通过PostFeature的全局位姿快照驱动Inputs下游重算；controller直接维护Group内的Datum，并恢复脚本修改及保存重开后的只读状态。FreeCAD 1.1.4实测8项通过。
测试记录：[spike_PlacementDatum](../freecad/framelab/dev/spike_PlacementDatum/README.md)

**Controller touch 共享上游 Arg**

FreeCAD 1.1.4增量实测：Ctrl.execute清空两个PropertyLinkGlobal后递减Arg.count，A1/B1.execute在NoRecompute状态下重新挂接Ctrl链接。干净状态修改A1后执行A1→Ctrl→Arg→A1→B1→Ctrl，可以触发B1，但Ctrl再次递减count，Arg最终仍Touched，两个Ctrl链接均空。挂接时NoRecompute仍未阻止Ctrl变为Touched。静态图无环，方案不能稳定清空脏状态；干净状态删除A1时因Ctrl链接已空而不触发Ctrl。8组检查通过；Report view日志与手动操作入口见spike。
测试记录：[spike_TouchArg](../freecad/framelab/dev/spike_TouchArg/README.md)

**HiddenLink 反向引用**

FreeCAD 1.1.4没有PropertyLinkGlobalHidden类型，实验使用PropertyLinkHidden保存Arg到A1/B1的反向引用，A1/B1仍通过PropertyLinkGlobal引用Arg。反向链接不出现在Arg.OutList中：修改A1只执行A1，修改Arg则执行Arg→A1→B1，无残留Touched。删除A1会自动清空Arg.LinkA，该属性变化触发Arg→B1。7组检查通过，含稳定空闲重算；提供Report view执行日志及手动入口。
测试记录：[spike_HiddenLink](../freecad/framelab/dev/spike_HiddenLink/README.md)

**当前设计重写与重算缓存（2026-11-19）**

FreeCAD 1.1.4 实测：Body 从原生 Attachment 派生只读、Transient、Output 的 BasePath；Init 输出原始路径及 OCCT corrected Frenet 端点坐标系。AutoMiterJoint 使用原生 `PropertyLinkListHidden` 实现 DeleteListner，成员恢复时重建 Transient Links，并保存优先级顺序；曲线接缝只加工接头区域。AutoTrim 校验端点关联，拒绝内部切割及不明确情况；Boolean 模式为直线/圆弧截面棱柱和多面体构建精确凸包，其他凸包明确报 ErrorMsg。Drill、ALUAutoMount 跳过，移除旧 Body/controller 迁移。完整测试 132 项通过；无关 Sketch 修改和强制 touch 均不重复 joint solve 或 trim compute，Shape hash 不变。GUI/OCC 时间存在波动，未宣称所有操作均比旧实现更快。

测试与性能记录：[当前设计验证](../freecad/framelab/dev/spike_RecomputePerformance/REWRITE.md)
