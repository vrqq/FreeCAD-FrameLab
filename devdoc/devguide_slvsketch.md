# SlvSketch development guide

SlvSketch is an independent FreeCAD workbench for editing 3D sketches with the original SolveSpace solver. The [project goal](goal_3dslvs.md) defines the scope. This guide describes the implementation in [freecad/slvsketch](../freecad/slvsketch/) and the evidence from FreeCAD 26.3 on Apple Silicon.

**Status on 2026-12-16** — The C++ module, native solves, document behavior, FreeCAD consumers and offscreen workbench tests passed. **Local review is pending** for OpenGL rendering, actual pointer interaction and saved thumbnails. See [Verification](#verification) for the two test modes.

## Build and test

Run the following from the repository root. The [runner](../freecad/slvsketch/dev/run_tests.py) needs Python 3, CMake 3.26 or later, Ninja, a C++17 compiler, Python development headers supporting the stable ABI and the local application and solver listed below.

```sh
# Automated inside the managed sandbox. Builds C++, runs CTest and drives Qt offscreen.
python3 freecad/slvsketch/dev/run_tests.py

# Run only selected offscreen cases with the existing build.
python3 freecad/slvsketch/dev/run_tests.py --gui-test ViewTests.test_drag_line_translates_both_ends_once ViewTests.test_line_snap_to_segment

# Read the last Cocoa checklist without running FreeCAD or changing any report.
python3 freecad/slvsketch/dev/run_tests.py --review-status

# Automated on the local Mac using the FreeCAD sandbox profile.
sandbox-exec -f /Volumes/apphome/apps/freecad.sb python3 freecad/slvsketch/dev/run_tests.py

# MANUAL ONLY. Run on the Mac desktop after the automated build.
sandbox-exec -f /Volumes/apphome/apps/freecad.sb python3 freecad/slvsketch/dev/run_tests.py --manual
```

Use `--app /path/to/FreeCAD.app`, `--solver /path/to/solvespace` and `--build /path/to/build` to override the defaults. The runner expects `include/slvs.h` and `build/bin/libslvs.dylib` under the solver root. It puts CMake products in `freecad/framelab/dev/temp/slvsketch-build/` by default. Each run prints a separate `slvsketch-run-*` folder containing logs or the manual review report and an isolated FreeCAD profile. It does not modify the installed app.

For normal use, make the repository visible as a FreeCAD add-on and restart FreeCAD so its namespace scanner discovers `freecad.slvsketch.init_gui`. Select **SlvSketch → Create SlvSketch**. The default dylib is the local development path. Set `SLVS_LIBRARY` before launching FreeCAD to use a matching build elsewhere. A running session retains its loaded library. The test runner adds the CMake output to the Python module path. For normal use, the optional ABI module can also be placed in `freecad/slvsketch/native/` with `cmake --install freecad/framelab/dev/temp/slvsketch-build --prefix "$PWD"`. Rebuild it when changing the linked library.

## Preferences

Open **Preferences → SlvSketch → General**. The workbench registers the page during GUI discovery. Settings use `User parameter:BaseApp/Preferences/Mod/SlvSketch`.

- **Esc key can leave SlvSketch edit mode** (`LeaveSketchWithEscape`, enabled by default) applies when the editor is idle. Esc first cancels typed values, an active drag, pending dimension operands or a drawing tool. With the option off, use Close to finish editing. The viewport must consume both key events. In FreeCAD 26.3, `ViewProvider::eventCallback` can schedule a delayed editor reset on key release.
- **Show XYZ axes in edit mode** (`ShowAxes`, enabled by default) displays the attached sketch frame in FreeCAD's axis colors at 50% opacity. Choose Solid, Dashed, Dotted or Dash-dot under **Line type** (`AxisLineType`). **Positive axis width (+)** (`AxisPositiveWidth`) defaults to 2.5 px. **Negative axis width (−)** (`AxisNegativeWidth`) defaults to 1.5 px. Each accepts 0.5–8.0 logical pixels. Existing profiles use their former `AxisLineWidth` for the negative side and add 1 px for the positive side until the new settings are saved. Applying the settings updates the open editor.
- **libslvs.dylib location** (`LibraryPath`) accepts an absolute path. Clearing the field restores `SLVS_LIBRARY` or the development default. The binding checks the library symbols and optional compiled ABI verifier before swapping the active library under the solver lock. A failed check keeps the previous selection. When using the compiled verifier, the linked and selected libraries must resolve the same solver entry point.

## Language support / 语言支持

SlvSketch follows **FreeCAD → Preferences → General → Language**. Choose **English** or **Chinese (Simplified)**. Switching languages during editing preserves selection, the current tool, native constraint handles and expression identifiers. English is the source language and the fallback for missing translations.

SlvSketch 使用 FreeCAD 的界面语言。在“首选项 → 常规 → 语言”中选择“简体中文”或“英语”。切换语言不会改变几何元素编号、约束编号、属性名或表达式。工作平面选择器显示“自由三维”和“工作平面内”，脚本仍使用原有的英文 API。

The [Qt translation source](../freecad/slvsketch/translations/SlvSketch_zh-CN.ts) and [compiled catalog](../freecad/slvsketch/translations/SlvSketch_zh-CN.qm) ship together. After changing the TS file, rebuild it with `lrelease freecad/slvsketch/translations/SlvSketch_zh-CN.ts`. FreeCAD 26.3 loads the `_zh-CN.qm` suffix. Preserve the English source and each command ID for native action translation. Menus and toolbars use the `Workbench` context, native property captions use `App::Property`, and the [translation helper](../freecad/slvsketch/i18n.py) uses `SlvSketch` for custom widgets and messages.

The automated runner checks both language profiles by default. Add `--language zh-CN` or `--language en` to select one isolated startup or desktop review language. This does not change the user's FreeCAD preferences. Review reports keep stable English keys and result codes in either language.

## Architecture

A FreeCAD document contains one `Part::FeaturePython` object per SlvSketch. Each sketch owns its libslvs records. The GUI, macros and headless scripts all call the same Python operations. The feature resolves FreeCAD inputs, calls the original dynamic library and publishes a Part shape.

```text
FreeCAD commands / task panel / 3D view       Python scripts
                    └──────────────┬──────────────┘
                           FeaturePython API
                     ┌─────────────┴──────────────┐
              native properties             libslvs records
        links, units, expressions      parameters, entities, constraints
                     └─────────────┬──────────────┘
                         Slvs_Solve(system, group)
                                   │
                          solved parameters
                       ┌───────────┴───────────┐
                  Coin3D preview        Part shape + element map
```

- **libslvs** owns entity and constraint semantics, equations, numerical solving, DOF and redundancy analysis. Call `Slvs_Solve` directly. Do not introduce a second solver model, PlaneGCS dependency or `Sketcher::SketchObject` dependency.
- **FreeCAD** owns documents, transactions, persistence, links, expressions, units, placement, topology and rendering. Use its geometry APIs for conversion and measurement.
- **SlvSketch** owns the binding and the minimum editing information the C interface omits, including creation ownership, display metadata, external inputs and persistent names. Keep these with the feature. Use a narrow C++ integration when a required FreeCAD hook is inaccessible or unreliable from Python, or profiling demonstrates a performance issue.
- Exclude SolveSpace solid modeling, extrudes, revolves, assemblies and Boolean operations. Consuming SlvSketch output in another FreeCAD workbench remains supported.

## Source index

Paths are relative to [freecad/slvsketch](../freecad/slvsketch/).

| Source | Responsibility |
|---|---|
| [__init__.py](../freecad/slvsketch/__init__.py) | Public factory and native constants. The solver binding can be imported outside FreeCAD. |
| [slvs.py](../freecad/slvsketch/slvs.py) | ctypes records, library loading, handle translation, validation, lock and result decoding. |
| [native/](../freecad/slvsketch/native/) | CMake, C++ ABI verifier, Python loader and freecadcmd smoke test. |
| [records.py](../freecad/slvsketch/records.py) | Creation, ownership, workplanes, topology edits and coincidence-aware deletion on native records. |
| [constraints.py](../freecad/slvsketch/constraints.py) | Operand selection, initial dimensions and axis/plane alignment using the binding's shared operand table. |
| [preferences.py](../freecad/slvsketch/preferences.py), [settings page](../freecad/slvsketch/gui/preferences.py) | FreeCAD parameter keys, library selection and Esc behavior. |
| [attachment.py](../freecad/slvsketch/attachment.py) | Native attachment initialization, support placement, dependency and cycle checks. |
| [dimensions.py](../freecad/slvsketch/dimensions.py), [dimension tool](../freecad/slvsketch/gui/dimension.py) | Contextual choices, native auxiliary directions, preview, placement and transaction handling. |
| [hints.py](../freecad/slvsketch/gui/hints.py) | Sketcher cursor artwork, editable on-view quantities and typed drawing constraints. |
| [inspection.py](../freecad/slvsketch/gui/inspection.py) | Sketch-local readouts and Python console selection comments. |
| [curves.py](../freecad/slvsketch/gui/curves.py) | Center and three-point picks, signed arc sweeps and mapping click order to SolveSpace endpoints. |
| [feature.py](../freecad/slvsketch/feature.py) | FeaturePython API, transactions, persisted data, recompute, expressions, diagnostics and measurements. |
| [shape.py](../freecad/slvsketch/shape.py) | Coordinate lookup and exact OpenCASCADE shape construction. |
| [external.py](../freecad/slvsketch/external.py) | Native references, placement changes, projection, validation and fixed-record refresh. |
| [topology.py](../freecad/slvsketch/topology.py) | Element maps and repair of affected native subelement links. |
| [init_gui.py](../freecad/slvsketch/init_gui.py), [commands.py](../freecad/slvsketch/gui/commands.py), [GUI constraints](../freecad/slvsketch/gui/constraints.py) | Workbench registration, commands and dimension dialogs. |
| [SlvSketch.svg](../freecad/slvsketch/gui/SlvSketch.svg), [tool_icon](../freecad/slvsketch/gui/__init__.py) | The workbench and Model tree use a bundled SVG by absolute path. For drawing and constraint artwork, load SketcherGui on demand if the Qt resources are missing. Keep SlvSketch active and fall back to the bundled icon if the resource is unavailable. |
| [editor.py](../freecad/slvsketch/gui/editor.py), [view_provider.py](../freecad/slvsketch/gui/view_provider.py), [task_panel.py](../freecad/slvsketch/gui/task_panel.py) | Edit lifecycle, ordered selection, drawing operations and diagnostics. |
| [interaction.py](../freecad/slvsketch/gui/interaction.py), [rendering.py](../freecad/slvsketch/gui/rendering.py), [workplane.py](../freecad/slvsketch/gui/workplane.py) | Camera rays, picking, Coin geometry, Qt labels and workplane selector. |
| [dev/](../freecad/slvsketch/dev/) | Automated tests and manual acceptance tools. |
| [SlvSketch skill](../freecad/slvsketch/skills/slvsketch/SKILL.md) | Headless modeling workflow, editing rules and a [runnable spatial member](../freecad/slvsketch/skills/slvsketch/examples/spatial_member.py). |

The [package manifest](../package.xml) lists both workbenches. FreeCAD's namespace scan imports each workbench independently. The SlvSketch solver and document code import no FrameLab module. FrameLab is a downstream consumer in the integration tests.

### Local source references

| Resource | Development location |
|---|---|
| SolveSpace checkout | `/Users/vrqq/trusted/solvespace` |
| Solver library | `/Users/vrqq/trusted/solvespace/build/bin/libslvs.dylib` |
| FreeCAD source | `/Users/vrqq/trusted/FreeCAD-26.3` |
| FreeCAD application | `/Volumes/apphome/apps/FreeCAD.app` |

The reviewed SolveSpace checkout was at `51bdb99`. Pair each library build with its own `include/slvs.h`. Use `exposed/DOC.txt` and `exposed/CDemo.c` for examples. Check `src/slvs/lib.cpp`, `src/entity.cpp` and `src/constrainteq.cpp` for actual field usage. SolveSpace application behavior lives separately in `src/request.cpp`, `src/group.cpp`, `src/mouse.cpp` and `src/modify.cpp`.

## Document and Python API

### Model tree and solve order

Show one object per sketch in FreeCAD's Model tree. Display **References**, **External**, **Workplanes**, **Entities**, **Constraints** and **Parameters** in the edit task panel. Keep individual records inside the sketch.

A SolveSpace group is a solving stage. Only parameters belonging to the group passed to `Slvs_Solve` may move. Use two groups per sketch.

| Group | Contents |
|---|---|
| 1 — fixed | Container-relative origin, principal axes and planes, resolved external geometry and other fixed references. |
| 2 — editable | All editable geometry and its constraints, solved simultaneously. |

Use linked SlvSketch objects for sequential dependencies. FreeCAD orders the recomputes. Never allow a dependent sketch to change its source. Reject dependency cycles.

### Native attachment

The feature uses `Part::AttachExtensionPython` and its view uses `PartGui::ViewProviderAttachExtensionPython`. FreeCAD calls the engine `Engine 3D` and reports `Attacher::AttachEngine3D` as its type. The GUI checks the active Body, Part and Assembly. Headless callers use `ss.create(doc, container)`.

| Creation context | Native placement behavior |
|---|---|
| App::Part or Assembly | Insert inside the container, set `AttachmentSupport` to its Origin LCS and use `ObjectXY`. Apply `AttachmentOffset` in this frame. |
| PartDesign::Body | FreeCAD 26.3 excludes a Part::FeaturePython child. Put the sketch alongside the Body and attach it to the Body's whole-object frame. This keeps the Body tip unchanged. For a sketch driving that same Body, choose its parent Part instead to avoid a cycle. |
| Document root without a container LCS | Keep the native attachment properties with `MapMode = Deactivated` and a free Placement. |
| Previously saved unattached object | Add the extension on restore while preserving the original placement. |

Call native `positionBySupport()` before resolving external inputs. A missing active support must mark the sketch invalid. Repairing the link should recover the output on recompute.

### Persistent state

- Store versioned JSON in the hidden native `Records` property with field values matching `Slvs_Param`, `Slvs_Entity` and `Slvs_Constraint`, including workplane, group, operand order, flags and the last accepted parameter values. Recreate C arrays for each call. Never serialize process pointers or library state.
- Assign stable, positive 32-bit handles in each native namespace. Reserve zero for the API's special meanings. Preserve handles through editing, renumbering of public subshapes, Undo/Redo and FCStd restore. Never recycle a deleted identity onto unrelated geometry.
- Record which points, normals, distances and parameters belong to a drawing operation. A line owns its endpoints by default. Snapping creates independent endpoints with explicit constraints. Retain shared dependencies while still referenced.
- Persist only additional information required by editing or integration, such as construction flags, labels and offsets, handle allocation, property associations, workplane definitions and deleted-point aliases. Keep native object references in Link properties.
- Persist the last solution and the initial values of parameters changed by the last solve, including drag preferences. Some native constraints regenerate an auxiliary parameter on each call. For example, repeatedly passing the last `PT_ON_LINE` result back as input can move an underconstrained intersection. An unrelated line addition moved a test crossing by about 0.017 mm before the fix.
- `records.seed_groups` follows editable entity dependencies and constraints to identify which saved inputs remain valid. Fixed references contribute their values to each dependent fingerprint without coupling independent edits. Replay the original inputs for unchanged geometry and start changed geometry from its edited values. This comparison changes only the starting values. The solver still receives all editable records in group 2 in one call. The regression checks insert, drag, dimension, delete, forced recompute, reopen and direct editing of the crossing.
- Use local sketch coordinates and the container's origin. Apply `Placement` exactly once. Convert incoming geometry from its resolved instance path into sketch coordinates, including nested containers and links.

### Public operations

The public object is a `Part::FeaturePython` with a `Sketch` proxy. The following example runs in FreeCAD's Python console or its headless interpreter. It creates its own document and does not require a spreadsheet or an active 3D view.

```python
import FreeCAD as App
from freecad import slvsketch as ss

doc = App.newDocument("SlvExample")
sketch = ss.create(doc)
p = sketch.Proxy
with p.batch("Spatial and projected lengths"):
    refs = p.data()
    line = p.add_line(refs["origin"], (3, 4, 11.9))
    a, b = p.endpoints(line)
    length = p.add_constraint(ss.SLVS_C_PT_PT_DISTANCE, ptA=a, ptB=b, valA=13)
    p.add_constraint(ss.SLVS_C_PT_PT_DISTANCE, ptA=a, ptB=b,
                     wrkpl=refs["planes"]["XY"], valA=5)
    p.expose_dimension(length, "Length3D")
    p.measure("ActualLength", a, b)
assert sketch.DOF == 1
assert abs(sketch.Shape.Length - 13) < 1e-6
sketch.setExpression("Length3D", "17 mm")
doc.recompute()
assert abs(sketch.ActualLength.Value - 17) < 1e-6
```

| Proxy calls | Contract |
|---|---|
| `data()`, `entity(h)`, `constraint(h)`, `endpoints(h)` | Detached records and stable handles. Changing the returned dictionary does not edit the document. |
| `add_point(xyz)`, `add_line(start, end)`, `add_polyline(points, closed=False)`, `add_rectangle(start, end, wrkpl=...)` | Local XYZ triples or existing point handles. Snapping creates separate point records and explicit coincidence. Composite commands return line handles in order. |
| `add_circle(center, radius)`, `add_arc(center, start, end, wrkpl=...)`, `add_cubic(points)` | Circle uses an optional workplane or U/V orientation. Arcs require a plane. Supply four ordered Bézier points. |
| `add_workplane(origin, u, v=None)` | Origin triple or point handle. Supply two direction triples, two line handles, or one line, normal or plane handle. A single line defines the normal. Fixed handles follow their sources. Movable supports are captured at creation. |
| `define_workplane(position, orientation="XY", points=(), handle=None)` | Create a saved plane or update one by handle. Supply three signed millimeter values or strings such as `"=VarSet.Height"`. Orientation is a principal plane name or an XYZ normal. One or three point handles establish linked supports. |
| `preview_geometry(points, **options)`, `edit_geometry(points, **options)` | Map point IDs to sketch-local XYZ targets. Optional `normals` and `radii` map normal and distance handles to axis pairs and millimeter values. Apply all inputs in one transaction on commit. |
| `add_external(source, names, project=0)` | Return accepted reference handles. Zero preserves actual 3D geometry. A fixed plane handle requests projection. |
| `add_constraint(kind, **fields)`, `edit_constraint(h, **fields)` | Use actual header field names. For selection-based calls use `constraints.prepare` or `constraints.alignment` from the constraints module. |
| `expose_dimension(h, name)`, `measure(name, *points)`, `set_label_offset(h, (dx, dy))` | Native driving property, read-only point distance or angle ABC, and label offset in logical pixels. |
| `add_reference_dimension(kind, fields, name=None, mode=None, offset=None)`, `remove_measurement(name)` | Associative measurement and label without a driving equation. Use the returned name for the reference property. |
| `preview_move(h, xyz)`, `move_point(h, xyz)`, `solve()` | Return a solved preview without changing the document, commit a drag, or force document evaluation and return status and DOF. |
| `preview_move_line(h, delta)`, `move_line(h, delta)` | Apply a sketch-local XYZ displacement to both endpoint guesses. The solver enforces existing constraints. |
| `preview_resize_circle(h, radius, point=0)`, `resize_circle(h, radius, point=0)` | Preview or commit a radius in mm. A point handle supplies the projected radius and a native point-on-circle constraint. |
| `snap_to_line(point, line, wrkpl=0)` | Add a point-on-line constraint with soft preferences for the picked position and the editable target endpoints. |
| `add_intersection(first, second)`, `split_line(line, point)` | Explicit straight-segment intersection and split. See [Drawing and editing](#drawing-and-editing). |
| `set_construction(handles, enabled=True)`, `delete(handles=(), constraints=())` | Edit selected items. Deleting an owned endpoint removes its drawing item. The constraint namespace is separate. |

An individual command owns one FreeCAD transaction unless the caller has already opened one. Use `with p.batch(label)` to group operations. The outermost batch validates and solves a private draft. Changed expressions are evaluated in document order before solving. A rejected solve raises `feature.SolveError` with its native failed handles, including failures propagated through FreeCAD's recompute callback. Callers that own the surrounding transaction also own rollback.

### Expressions and measurements

Expressions apply only to native FreeCAD properties. Bind a driving dimension's handle to a stable property name and use a suitable quantity type, for example `App::PropertyLength`, `App::PropertyDistance` for signed distances, `App::PropertyAngle` or `App::PropertyFloat` for ratios. Convert evaluated inputs to millimeters, degrees or dimensionless values before filling `valA`. Preserve expression text and links through recompute and restore.

Publish measured quantities as read-only native output properties for downstream expressions. Use FreeCAD measurement APIs where their semantics agree. A measurement adds no driving equation. The public `Slvs_Constraint` has no reference-dimension flag. Leave unsupported measurements unavailable rather than approximating SolveSpace equations. Never parse FreeCAD expressions inside libslvs.

## Solver binding

1. Load the configured library lazily. The dynamic loader checks architecture and symbols. When `_slvs_abi` is available, verify the C++ layouts and the resolved solver address against ctypes. Report an actionable error if loading fails. Keep saved records intact.
2. Resolve inputs and build a private working copy. Check finite values, unique handles, reference existence, correct operand types, group and workplane validity, tangent endpoints, nondegenerate directions and buffer sizes. Invalid input can terminate the host through native assertions or `Platform::FatalError`.
3. Zero-initialize the system and unused fields. Keep all backing arrays alive for the call. Supply `dragged` as a pointer plus `ndragged` for this header. Allocate room for at least one failed handle per constraint and reset `faileds` to the capacity before each diagnostic call.
4. Serialize calls across **all** sketches and documents. The library uses shared `SK` and `SYS` state even with the explicit interface. Avoid mixing in the stateful `Slvs_Add*` / `Slvs_SolveSketch` interface.
5. Call `Slvs_Solve(&system, 2)`. Read the native result, DOF, returned parameters and any failed constraint handles. The library can write parameters even on failure. Validate the result before publishing it.
6. Build the output from an accepted solution. Avoid property-change recursion, recompute loops and creation of a second undo entry. Repeated recomputes with unchanged inputs must preserve identities and geometry.

| Result code | Editor and recompute policy |
|---|---|
| `SLVS_RESULT_OKAY` | Accept a valid solution. Positive DOF is a valid underconstrained sketch. |
| `SLVS_RESULT_REDUNDANT_OKAY` | Report redundancy separately and show available handles. Keep valid geometry visible. Do not silently delete constraints. |
| `SLVS_RESULT_INCONSISTENT` | Reject the failed preview and highlight reported conflicts. |
| `SLVS_RESULT_DIDNT_CONVERGE` | Restore the last accepted preview and report nonconvergence. |
| `SLVS_RESULT_TOO_MANY_UNKNOWNS` | Report capacity failure and preserve the editable records. |

The read-only outputs are `SolverStatus`, `DOF` (−1 when unavailable), `FailedConstraints` and `ErrorMsg`. Failed trials raise `SolveError` with the returned handles and preserve the previous document state. A failed document recompute marks the feature invalid and retains its last usable records. Request expensive failed-constraint analysis on demand or after a failed edit. A failed document recompute must signal an error to consumers. Never publish a stale shape as a fresh solution.

### Findings from the binding tests

- The C++17 extension compiles against the real `slvs.h` and the CPython 3.11 limited API. It checks the size, alignment, offset and width of every bound field plus the address of `Slvs_Solve`. On the tested arm64 build the record sizes were 16, 56, 56 and 88 bytes for Param, Entity, Constraint and System. The portable ctypes path still works without this extension. A present but incompatible extension fails before solving.
- The FreeCAD application bundle lacks a complete FreeCAD C++ development SDK. The tested topology behavior was achieved with public Python hooks. The compiled module checks the solver boundary and does not subclass a FreeCAD object.
- Native equation IDs pack handles into bit fields. Large persistent IDs can collide in that representation. Only the transient arrays are compacted when necessary. Returned values and failed IDs are translated back. The binding rejects more than 16,383 concurrent constraint records. The solver's separate capacity result depends on the remaining Jacobian equations, so a raw point count cannot predict it.
- Signed projection along a native line uses `point[0] − point[1]`. The fixed positive axes store tip first and origin second. A free circle includes rotation about its normal and has seven DOF. A circle bound to a fixed plane has three.
- `WHERE_DRAGGED` locks the numerical input for a solve. Explicitly dragging that point changes its initial guess and hence its lock position. Ordinary drag preferences are soft.

## Entity and constraint definitions

### Entities

Use the following `SLVS_E_` suffixes directly. Each handle belongs to the sketch that created it.

| Entity | Native representation |
|---|---|
| `POINT_IN_3D` | Three independent XYZ parameters. |
| `POINT_IN_2D` | Two UV parameters on a referenced workplane. |
| `NORMAL_IN_3D` | Unit quaternion in libslvs order W, X, Y, Z. Convert explicitly at the FreeCAD boundary. |
| `NORMAL_IN_2D` | Orientation inherited from the workplane. |
| `DISTANCE` | Scalar parameter, including a circle radius. |
| `WORKPLANE` | Origin point and orientation. Preserve the U and V directions as well as the normal. |
| `LINE_SEGMENT` | Ordered start and end points. |
| `CUBIC` | Nonrational cubic Bézier with four ordered control points. |
| `CIRCLE` | Center, normal and radius entity. |
| `ARC_OF_CIRCLE` | Workplane, matching normal, center, start and end. Preserve counterclockwise sweep viewed from the normal side, including major arcs. Coincident ends represent a full circle. |

Let libslvs generate implicit equations such as quaternion normalization and arc radius equality. Composite tools such as rectangles and polylines create ordinary entities and constraints.

### Constraint coverage

The reviewed header declares 39 `SLVS_C_` constants. The table uses their exact suffixes. Support every combination constructible through the public API. Record positive and negative fixtures for each family. The verification section lists the cases exercised so far.

In the table, A through D mean `entityA` through `entityD`. Points use `ptA` and `ptB` where specified. A projected constraint stores its own `wrkpl`. Zero selects free 3D for constraints that distinguish these modes.

| Constraint suffix | Operand and behavior checks |
|---|---|
| `POINTS_COINCIDENT` | Two points. Spatial coincidence equates XYZ. Projected coincidence equates UV. |
| `PT_PT_DISTANCE` | Two points, spatial or projected distance. |
| `PT_PLANE_DISTANCE`, `PT_IN_PLANE` | Point and plane A. Distance is signed along the plane normal. |
| `PT_LINE_DISTANCE`, `PT_ON_LINE` | Point and line A. Preserve signed projected distance and the infinite supporting line. |
| `PT_FACE_DISTANCE`, `PT_ON_FACE` | Reject before calling the current library. The public API exposes no required face entity. A planar reference can supply a workplane for the distinct plane commands. |
| `EQUAL_LENGTH_LINES`, `LENGTH_RATIO`, `LENGTH_DIFFERENCE` | Lines A and B. Preserve A/B and A−B order. |
| `EQ_LEN_PT_LINE_D`, `EQ_PT_LN_DISTANCES` | Compare line A with the distance from ptA to B, or compare ptA/A with ptB/B. |
| `ANGLE`, `PERPENDICULAR`, `PARALLEL`, `EQUAL_ANGLE` | Valid direction entities A/B and, for equal angles, C/D. Preserve the native inversion flag and projection. |
| `EQUAL_LINE_ARC_LEN`, `ARC_LINE_LEN_RATIO`, `ARC_LINE_DIFFERENCE` | A is the line and B the arc. Ratio and difference use arc length first. |
| `ARC_ARC_LEN_RATIO`, `ARC_ARC_DIFFERENCE` | Arcs A/B in order. |
| `SYMMETRIC` | Two points about plane A. Distinguish the symmetry plane from the projection plane. |
| `SYMMETRIC_HORIZ`, `SYMMETRIC_VERT`, `SYMMETRIC_LINE` | Two points in a workplane, with line A for line symmetry. |
| `AT_MIDPOINT` | Line A with a point, or the supported midpoint-on-plane form with plane B. |
| `HORIZONTAL`, `VERTICAL` | Workplane required. Supply line A or two points. |
| `DIAMETER`, `EQUAL_RADIUS` | Circle or arc A, plus B for equality. Distinguish diameter from the radius parameter. |
| `PT_ON_CIRCLE` | Point and circle or arc A. In space this describes a cylinder. A circumference tool may also add a native plane constraint. |
| `SAME_ORIENTATION` | Two normals. Preserve full orientation including rotation about the normal. |
| `ARC_LINE_TANGENT`, `CIRCLE_LINE_TANGENT` | Planar tangency with curve A and line B. Select the arc endpoint with `other`. |
| `CUBIC_LINE_TANGENT`, `CURVE_CURVE_TANGENT` | Cubic and line, or planar arc/cubic pairs. Preserve endpoint selection via `other` and `other2`. |
| `PROJ_PT_DISTANCE` | Signed projection from ptA to ptB along direction A. Populate A explicitly. The reviewed `Slvs_DistanceProj` helper omits this operand. |
| `WHERE_DRAGGED` | Hard lock at the supplied initial point in the selected mode. Ordinary dragging uses preferred parameters instead. |

## Drawing and editing

Default to **Free 3D**. Show the current mode and drawing plane below the navigation cube in the upper-right of the active view. Keep the selector usable when the view is resized or the cube is hidden or moved. Changing the camera leaves the workplane unchanged. Offer explicit view alignment.

### Three independent choices

| Choice | Effect |
|---|---|
| Drawing plane | Intersects the mouse ray to determine an initial position. Handle a nearly parallel ray without generating invalid coordinates. |
| Point type | Free 3D creates XYZ points. In Workplane creates UV points permanently attached to that plane. |
| Constraint projection | Choose spatial or projected behavior where supported. Default to actual spatial dimensions in Free 3D. Mark projected dimensions with the plane name. |

Switching modes affects future operations. Never rewrite existing point types or constraint workplanes implicitly. For a line from (0, 0, 0) to (3, 4, 12), spatial distance is 13 mm, XY distance is 5 mm and signed projection along +Z is 12 mm. These are three distinct commands or choices.

In **In Workplane** mode the drawing tools show FreeCAD's plane icon in the lower-right corner, including the Circle and Arc dropdowns. Returning to Free 3D or closing the editor restores the original icons.

- Provide XY, XZ and YZ at the local origin or through a selected point. Support a point and two nonparallel lines, a point and a normal, an existing workplane and a planar FreeCAD face. Reject undefined orientations and preserve handedness.
- A temporary drawing plane captures a frame. An associative plane follows fixed or linked inputs during recompute. Report a missing input. Avoid cyclic definitions from movable geometry in the same solving stage.
- In Free 3D, snapping to an existing point uses its actual XYZ location. For a continuing polyline, translate the temporary plane parallel to itself through that point. For example, after snapping from XY at Z=0 to a point at Z=50, the next unsnapped point starts at Z=50.
- In Workplane, keep the UV representation. Distinguish snapping to a projection from joining points in space. An off-plane projected snap cannot establish shared spatial identity. When both points already belong to the same plane, prefer the two independent in-plane coincidence equations.
- With **Line**, pick either endpoint on the interior of a straight segment to add a native point-on-line constraint. Point snaps take priority. Picking uses the visible segment, while the constraint allows sliding along its infinite supporting line. Workplane snaps use the projection onto the active plane.
- Provide X/Y/Z directional locks and axis/plane alignment tools through native reference geometry and constraints. Horizontal and Vertical use workplane axes. Horizontal in XY fixes equal Y and still permits different Z for free points.
- Support points, lines, polylines, rectangles, circles, planar arcs, cubic Béziers and construction geometry. Crossing curves do not automatically split or publish a new vertex. For two actual crossing straight segments, **Intersection point** uses the unique OCC section vertex as the initial point and adds two native point-on-line constraints. Unconstrained lines can move during that solve. A crossing in screen projection alone is insufficient. For **Split**, select an editable straight segment followed by an existing interior point on the same plane where applicable. The first half retains the line handle, both outer endpoints retain their handles, and the new endpoints are constrained to the selected point. Resolve ambiguous whole-line constraints before splitting.

### Temporary and saved planes

The upper-right selector shows the mode, each named plane with its entity ID, and the drawing frame's origin and unit normal. In **Free 3D**, choose **Temporary...** to open a dialog. Enter the origin in millimeters and select XY, XZ, YZ or **Custom** with a nonzero normal. **OK** updates the drawing frame without creating records or an undo entry. Double-click the origin or normal to edit the temporary plane. Picking a saved plane or entering **In Workplane** leaves the temporary frame. Plane-relative typed coordinates and angles on a temporary plane set initial geometry only. Length and radius can still drive spatial geometry. Arcs and projected external geometry require a saved plane.

Choose **Workplane** in the toolbar or Tasks, or **New Plane...** in the selector. Select points before invoking the command. With no point selected, enter an absolute origin. One point supplies a linked origin. Select a point and one line to use the line as the normal, or a point and two nonparallel lines to supply directions. With three points, the first is the origin, the second sets U and the third defines the positive V side. Linked origins use sketch-local XYZ offsets. Move a support and its plane follows. The editor rejects collinear triples, deletion of a required support and solver feedback that fails to stabilize.

For example, enter `=VarSet.Height` in Z to drive a plane from a variable. The sketch owns signed distance properties such as `Plane16X`, `Plane16Y` and `Plane16Z`. Select the plane in the tree or the selector to edit it in Properties. Replacing a formula with a number clears the binding. Imported faces remain read-only.

Set **Name** in Properties to rename a workplane in the current sketch. The principal planes default to XY, XZ and YZ. Their names are editable and their geometry stays fixed. Clearing a name restores the default. The selector shows `XY (E9)` and plane-bound entities show their support, for example `E16 Line [XY (E9 Plane)]`. Free geometry has no plane suffix.

In **Free 3D**, a rectangle uses the drawing frame for its initial direction. Four spatial lines share coincident corners, a pair of private diagonals bisect each other, and adjacent sides are perpendicular. This leaves eight degrees of freedom before snaps and dimensions. In **In Workplane**, a rectangle uses UV points and in-plane horizontal and vertical constraints.

### Editing geometry and transforming a selection

Drag from empty space toward the right to select enclosed geometry with a solid blue window. Drag toward the left to select intersecting geometry with a dashed green window. Vertices and curve centers are tested independently of edges. Ctrl or Command adds to the selection. Esc or right-click cancels the box. These picks use the projected edit geometry and leave document selection unchanged.

Select a point or curve to edit its control points in the separate **Properties** task box below **SlvSketch**. Each row shows X, Y and Z in native quantity inputs. Enter a length such as `2.5 cm`, then press Enter or choose **Apply**. Circles also expose their radius. Constraints can affect the final values.

Use the **fx** button on a coordinate or type `=` to open FreeCAD's expression editor. An accepted formula drives a signed projected distance from the sketch origin along the corresponding sketch axis. The field reuses an existing matching coordinate dimension when available. Canceling the editor discards any provisional dimension.

Select one or more editable points or curves, then press **G** or choose **Transform**. The toolbar and Tasks button share FreeCAD's Transform icon. Drag a colored arrow to move or a quarter arc to rotate. The handles follow FreeCAD's axis colors and dragger scale. An axis facing the camera appears at the center and accepts a vertical drag. The six fields show translation in millimeters and rotation in degrees. They use the shared workplane if every point belongs to it, otherwise the active bound plane or the sketch XYZ axes. Rotation uses the mean of the distinct selected control points and proceeds about U, V and W in order. Plane-bound selections allow in-plane motion and rotation about W.

Each preview starts from the committed sketch. **OK** or Enter commits one transaction. **Cancel** or Esc restores the original view without a document edit.

### Reading geometry in edit mode

Click a point to see its sketch-local X, Y and Z in FreeCAD's display units. During a drag the cursor tip follows the solved trial coordinates. Esc discards the trial. Click a line for its full spatial length. Circles and arcs show their center, radius and diameter. Circles also show circumference. Arcs show length and sweep. The task panel keeps these values alongside the selected handle.

Viewport picks and task-tree clicks echo a commented `Gui.Selection.addSelection(...)` in FreeCAD's Python console. The current shape element map supplies the public edge or vertex. Internal items such as labels, construction geometry and circle centers use the owning sketch plus an E or C handle in the comment. These comments do not change global selection.

### Drawing input and contextual dimensions

Line and Polyline show cursor coordinates, then the live length and angle. Type quantities with optional units. Tab advances, Enter accepts, Ctrl+Enter finishes and M cycles length/angle, width/height and endpoint coordinates. A mouse-only pick leaves the values free. The angle uses the active U/V frame. The free 3D length includes depth. Numeric inputs become native constraints in the same undo step as the geometry.

Use the Circle and Arc toolbar dropdowns, the task panel selector or **M** to change construction method. Switching methods starts a fresh pick sequence. Both tools follow Sketcher's `ContinuousCreationMode`.

- **Circle** takes a center and a point on the rim. The size field follows Sketcher's dimensioning preferences, defaulting to diameter. Radius is used when radius is enabled and diameter is disabled.
- Drag a circle's rim to resize it in its own plane or drag the center to move it. Esc discards the preview. A driving diameter or radius must be edited through its dimension. A point snap adds a point-on-circle constraint. A line or circle hit sets the radius from the picked position without adding tangency. Points, line and polyline endpoints, and new circle centers can also snap to an existing circle's rim.
- **Arc** takes a center, start and end. A full circle previews the radius and starting direction. The next pick shows a signed sweep with radial guides. Move through 180° to draw a major arc. Clockwise input reverses the saved endpoints and their snaps to preserve SolveSpace's counterclockwise convention. Typed radius and sweep become driving constraints. The starting direction sets the initial geometry.
- **Three rim points** uses three points on the circle. For an arc, pick both endpoints first, then a point on the intended arc. A collinear third pick leaves the first two available for retry. The preview and final geometry use the same OpenCASCADE arc construction. Snapped rim points use native point-on-circle constraints. In free 3D these have SolveSpace's cylinder semantics. Use a shared workplane when coplanarity must be enforced.

Press **D** with a preselection or pick operands after starting the command. Move the pointer to position the annotation. Click blank space to accept the preview and enter the quantity. **M** cycles applicable alternatives. Esc clears the current picks before ending the tool. The dropdown keeps Dimension as its default after a dedicated action.

| Selection | Typical result |
|---|---|
| One line or two points | Length or distance. Above/below the bounding box selects the U component, left/right selects V and diagonal placement selects direct distance. |
| One point | Dimension from the plane origin, or lock position. |
| Point and line | Point-to-line distance. |
| Two lines | Angle, or separation for parallel lines. |
| Circle or arc | Diameter or radius. Arcs also support sweep and arc length. |
| Fixed external operands | Read-only reference dimension. Direct external picks are staged until placement and share the final transaction. |

The dialog uses FreeCAD's `Gui::PrefQuantitySpinBox`, optional name, formula control, Reference checkbox and applicable radius/diameter controls. A named radius remains a radius in its exposed property. The native solver stores a diameter. A local axis can be represented by a fixed unit line on the workplane. Arc length uses the native arc/line ratio against a fixed 1 mm axis. A solved sweep on the wrong major/minor branch is rejected. For circle separation the available center-distance choice is explicitly labeled. These are native libslvs constraints and measured FreeCAD properties.

The corresponding headless API is `dimensions.candidates(data, selection, wrkpl, plane=..., cursor=...)`, `dimensions.choose(data, selection, mode, ...)`, `dimensions.preview(data, candidate)` and `dimensions.commit(proxy, candidate, value=..., offset=...)`. Use `wrkpl=0` for spatial constraints. `plane` selects the U/V frame used to interpret pointer zones.

### Coincident and horizontal/vertical constraints

Use **Coincident** with a point and a line in either order to apply the same native `PT_ON_LINE` record as the dedicated Point on Line command. Two or more points use `POINTS_COINCIDENT`. Circles and arcs selected together constrain their centers. Two line interiors have no point operand. Pick an endpoint or standalone point explicitly. A point-on-line constraint does not create a shared vertex identity.

In **In Workplane** mode, the projection checkbox starts in its partially checked **Auto** state. For point-on-line, use spatial contact unless the point and both endpoints already share a bound plane. In that case the native in-plane equation suffices. Fully check the box to request projection only, or clear it for spatial constraints. Other constraints use the active projection in Auto mode. The task panel and viewport distinguish `[3D]` from a projected plane such as `[XZ]`. Changing this setting affects new constraints only. To change an existing projected point-on-line relation to spatial, use `proxy.edit_constraint(handle, wrkpl=0)` and verify the solve. The native relation uses the infinite line, so check the segment parameter as well when a finite intersection is required.

The **Horizontal/Vertical Constraint** group defaults to automatic alignment and offers explicit Horizontal and Vertical actions. For each line, compare the absolute U and V components in the displayed workplane. Choose horizontal when U is larger and vertical otherwise. When only points are selected, align consecutive pairs. One selection produces one undo step. Both explicit actions use the displayed plane even in Free 3D with general projection off. They leave the coordinate normal to the plane free.

Use `constraints.coincident(data, handles, wrkpl)` and `constraints.horizontal_vertical(data, handles, plane, kind=None)` for headless selection resolution. Each returns native type/field pairs. Raw `constraints.prepare` retains the operand requirements of the requested libslvs type.

### Constraint display

Use the **Constraint display** dropdown on the constraints toolbar. It starts in **Always Dynamic** and keeps the last choice for this FreeCAD session. **Coincident**, **Perpendicular** and **Parallel** each keep one type visible while the others adapt. Pick that type again to return to **Always Dynamic**. **Always Show All** restores all labels.

Dynamic layout measures geometry in screen pixels. It prioritizes selected and failed constraints, then the chosen type, dimensions and other geometric constraints. **Coincident** has the lowest automatic priority. Its markers need extra clearance and appear only when higher-priority labels on the same geometry fit. Different thresholds for revealing and hiding a label reduce flicker while zooming. Hidden labels have no viewport hit area. The Tasks tree always lists every constraint. Select one there to reveal its labels. Display changes leave the sketch, saved offsets and undo history untouched.

### GUI lifecycle

FreeCAD can clear a task dialog while the view remains in edit mode. Keep projection and construction state in the editor. Recreate a missing panel only for the same active edit and without displacing another task dialog. Restore selection and hints from the editor.

Register a visible Create SlvSketch command. Double-click opens an existing sketch for editing. Reuse FreeCAD Sketcher icons for equivalent commands and follow its conventions for glyphs, units, highlighting, selection and dimensional labels. Implement SlvSketch commands independently of Sketcher edit mode.

Use Coin3D for transient geometry, snapping feedback, drawing previews and committed constraint tags. FreeCAD 26.3 Sketcher's `EditModeConstraintCoinManager::sendConstraintIconToCoin` uses centered `SoImage` nodes. Follow `BitmapFactoryInst::convert` for vertically flipped RGBA8888 pixels. SlvSketch uses these same Coin primitives through Pivy. Its labels can belong to arbitrary 3D geometry, so it projects fixed model anchors and maps screen offsets onto a plane inside the current camera's clipping range. Sketcher's `SoZoomTranslation` scales only local X and Y.

Before each viewport paint, update the Coin translations, leader strokes and hit rectangles together. Keep the same image buffers and resolved label offsets during camera motion. Refresh image content when its text, icon, font, color or scale changes. The 250 ms timer covers view changes without paint events. Keep the nodes unpickable under `SoSkipBoundingGroup` with `EXCLUDE_BBOX`. Remove the edit scene on exit.

Paint edit axes, drawing hints and transient dimension placement in mouse-transparent Qt overlays. Project the local axes through the sketch's global placement and the active camera. Clip the lines to the viewport so they stay out of picking, Fit All, the feature shape and solver records. In a view along an axis, show its end as a ring. Use `paint_tip_frame` for drawing hints, axis letters, dimension previews and committed Coin tags. The common frame uses white at alpha 215/255 and a one-device-pixel outline. Preserve readable text on dark themes with explicit ink colors for normal, active, locked and invalid values.

Create SlvSketch uses a sketch with a lowercase `slvs` badge. The Intersection command depicts two crossing lines with a highlighted vertex. External geometry keeps the Sketcher external intersection artwork. Coincident uses Sketcher's unified command icon in the toolbar and task tree and ⦿ in the viewport. The Properties section shows the selected constraint ID followed by one tree path per operand, such as `E19 Line / E18 UV Point`. A point-on-line leader follows the constrained point. The icon helper registers the local SVG directory on first use, including when scripts load the commands directly.

For geometric relations such as parallel or equal length, show the same constraint number and Sketcher command icon on each participating object. Clicking either badge selects one constraint and highlights its operands. Each badge has a separate offset in `operand_offsets[constraint][entity]` using string keys. Existing `offsets[constraint]` values supply the starting position. Keep a single annotation for incidence, midpoint and dimension constraints. Double-click a dimension to edit its value or native expression. Keep label offsets through view changes and document restore. Show native DOF and diagnostics. Highlight the entities and constraints associated with a reported failure.

For dragging, update initial parameter values in a working copy and supply their handles in `dragged`. The solver may move them. Preview the accepted result without recomputing dependent FreeCAD objects on each mouse event. Commit one transaction on release. Esc cancels the active operation. On exit, view change or document closure remove callbacks and transient nodes and restore selection and visibility.

## FreeCAD interoperability

### External references

In edit mode, choose **Reference external geometry**, select vertices, edges or planar faces, then click **Import selection**. Preselected inputs are accepted immediately. Standalone vertex and edge objects can also be selected in the Model tree. Select specific subelements for compound shapes. Use **Project external geometry onto plane** when a 2D projection is wanted.

The **External** group in the SlvSketch task tree lists the imported entities and their source paths. Use their handles and endpoints as operands in ordinary constraints. Built-in references remain under **References**. Each external reference is an `External<handle>` property of type `App::PropertyLinkSubGlobal`. The current importer supports same-document paths, including `App::Link` instances. It rejects cross-document inputs. A native property edit that would create a cycle restores the previous link. `mustExecute` checks the relative ancestor placements because moving a parent need not touch its child. Capture and resolve mapped references for GUI, Python and property-editor changes. Retain the relationship to the source object and selected instance. Rebuild fixed records using the same handles when a source moves.

| Selected geometry | Action |
|---|---|
| Vertex, straight edge, circle, circular arc, nonrational cubic Bézier | Import the exact supported geometry as fixed references. |
| Planar face | Use the supporting plane for a workplane. Preserve its orientation. |
| Ellipse, B-spline, helix, other unsupported curve or surface | Skip the item. Report a concise summary and continue with supported selections. |

Offer actual 3D reference and explicit projection as separate commands. Check representability **after** projection. For example, skip a circle whose projected result is an ellipse. Do not tessellate, fit substitutes or silently import endpoints of an unsupported edge. If every selected item is skipped, leave the sketch unchanged.

If a source object or subelement disappears, mark its entry **Frozen**. Preserve the last successfully solved sketch-local coordinates, group 1 handles and constraints. Frozen geometry stays read-only and participates in each solve. Save and reopen retain the snapshot. A restored subelement or a repaired `External<handle>` property resumes tracking on recompute. Never bind to a replacement by matching coordinates or names.

An inconsistent solve uses the usual solver status, error text, failed constraint IDs and highlighting. Preserve the last successful records and shape. An existing source that reports an error or changes to an incompatible type still reports a reference error. Missing attachment support follows the separate attachment rules.

### Published shape and identity

Publish normal geometry as Part edges and standalone vertices. Exclude construction objects, solver helpers and external references from ordinary output. Keep edge direction, arc sweep and endpoint ownership. Preserve distinct selectable points where the sketch exposes distinct identities. Do not fuse unrelated geometry by coordinate tolerance.

| Identity | Owner | Example |
|---|---|---|
| Persistent record handle | SlvSketch, using the native libslvs namespace | Point 101, line 10 |
| Public index in the current shape | FreeCAD / OpenCASCADE | `Vertex3`, `Edge2` |
| Stable mapped name | SlvSketch supplies the key, FreeCAD maintains its mapping | `slvsP101`, `slvsL10` |

Use `slvsL<h>` for every published curve, `slvsP<h>` for points and endpoints and `slvsS<h>` for a circle seam. The seam is distinct from the center. Derive mapped keys from entity handles. Associate them with actual output subshapes during construction. Never assume an endpoint's public index from its handle, coordinate or position in a record array. FreeCAD may encode a mapped name further. Treat that encoding as opaque. Consumers should be able to use ordinary LinkSub properties without importing SlvSketch-specific repair code.

### Deletion and coincidence

1. Before deleting records, capture the affected explicit `POINTS_COINCIDENT` relationships and determine which point identities will survive the whole operation. Geometry at equal coordinates alone creates no association.
2. Keep distinct point handles while their owners exist. A spatial coincidence qualifies for substitution. In-plane coincidence also qualifies when both points are bound to the same plane. A projected relationship between arbitrary XYZ points cannot establish this guarantee.
3. Remove affected constraints and unowned records. If deleting an intermediate point breaks a coincidence chain, reconnect the surviving points with equivalent native constraints. Preserve each constraint's projection semantics. See `src/modify.cpp` and `FixConstraintsForPointBeingDeleted` for the SolveSpace edit behavior.
4. Redirect each deleted point's mapped identity to a deterministic eligible survivor, preferring an existing surviving target and then the lowest eligible handle. Carry earlier aliases forward on successive deletions. Never redirect an edge merely because its endpoint survives.
5. If no eligible survivor exists, the link must become missing. Preserve unrelated links. Restore records, relationships, aliases and native references together on Undo/Redo.

Example — LineA.End, PointC and LineB.Start have separate IDs. Coincident constraints connect A to C and C to B. Deleting C preserves A–B coincidence and redirects C's external link. Removing a coincidence while both endpoints still exist leaves their individual links intact. Deleting an unrelated point at the same XYZ must never redirect its consumer.

### FreeCAD 26.3 topology behavior

A plain compound rebuild can silently retarget a link after an earlier edge is deleted. Explicit element maps improve this, but the following paths affect correctness.

| FreeCAD source | What to inspect |
|---|---|
| `src/App/ComplexGeoDataPyImp.cpp` | Python access to `ElementMap` and mapped names. |
| `src/Mod/Part/App/PropertyTopoShape.cpp` | `setPyObject` remaps the input shape when assigning the Shape property. |
| `src/App/ElementMap.cpp` | Child map encoding changes around five elements of one type. Test below, at and above the threshold. |
| `src/App/PropertyLinks.cpp`, `src/Mod/Part/App/PartFeature.cpp` | Missing references can trigger geometric recovery from cached elements. |
| `src/App/GeoFeature.h`, `src/App/FeaturePython.h` | Check virtual name resolution and cache lookup against available Python callbacks. |

A simple `Shape.ElementMap` assignment proved insufficient. FreeCAD can recover an unrelated point at identical coordinates and can change the mapped encoding across the five-element threshold. A second name for one vertex may disappear during shape assignment.

The publisher uses `InListProp`, container paths and linked instances to capture the relevant live consumer entries **before** publishing a topology change. After FreeCAD remaps the shape it compares those entries with the expected handles and aliases. It corrects mismatches on the affected native link properties. This is a deliberate exception to the initial expectation that element names alone would suffice.

A missing direct subname retains a `?slvs…` marker. A container path or SubShapeBinder uses a bare unresolved key because the question-mark form can collapse a binder support to the entire source. The publisher preserves other support entries and clears stale derived geometry only for a synchronized binder whose supports are all missing. A construction toggle can restore a hidden element through its original key.

Preserve the grouped representation of native links, including repeated entries. For `XLinkSubList`, an empty tuple of subnames means a whole-object selection. Flattening the list can silently remove this dependency when a different support disappears. Verify the stored subname **and** the geometry it resolves to. Synchronous third-party callbacks may briefly observe FreeCAD's automatic substitution during Shape assignment. Unloaded external documents and custom consumer behaviors have no guarantee from these tests.

## Verification

### Automated in the sandbox

The automated runner builds the actual extension and records separate logs for configuration, compilation, CTest, the solver/document suite, the offscreen GUI suite and the manual fixture self-check. It uses the app's Python and a separate `freecadcmd` process. CTest repeats some native Python checks, so these counts should not be added together.

| Test group | Observed result on FreeCAD 26.3.0 arm64 |
|---|---|
| Native CTest | 2/2 passed. Loaded the C++ extension in bundled Python 3.13 and `freecadcmd`. Confirmed the actual dylib entry point and rejected incompatible layouts. |
| Solver and document suite | 85/85 passed, including frozen reference persistence, attachment, contextual dimensions, an isolated dimension dialog and independent FreeCADCmd restore. |
| Workbench and viewport suite | 61/61 passed under Qt offscreen, including selection comments, readouts, clockwise and major arcs, three-point curves, circle preferences, Coin tags, external reference diagnostics, mixed XZ/3D incidence, task-panel recovery, unified Coincident, horizontal/vertical alignment, axis styling and live language switching. |
| Offscreen application startup | Passed in English and Simplified Chinese. FreeCAD started directly in SlvSketch, constructed the preferences page through its widget factory and resolved all 74 command icons and labels per language. The macro created the eight-edge sample and wrote a pending checklist. |

The following files are under [dev](../freecad/slvsketch/dev/).

| Tests | Evidence |
|---|---|
| `test_slvs.py`, `test_native.py`, `test_constraints.py` | All five result codes, header inventory, 44 native cases across 37 publicly constructible constraints, two unsupported face types rejected, signed dimensions, six axis/plane tools, malformed input, sparse IDs, multi-thread serialization and Qt quantity/Expression editing. |
| `test_records.py`, `test_feature.py` | Ownership, workplane updates, one-transaction editing, rollback, explicit intersections and splits, stable forced recompute, linked Spreadsheet input and measured outputs, Undo/Redo, FCStd restore. The 13 mm spatial and 5 mm XY test gives positive Z of 12 mm with one DOF. |
| `test_restore.py`, `check_restore.py` | Save the skill example from bundled Python. Open it in a fresh FreeCADCmd process without first importing the proxy or activating the workbench. Change the expression from 170 mm to 130 mm, save a second file and check its geometry and handles in the original interpreter. |
| `test_interop.py` | Exact curves and projections, skipped unsupported inputs, moved containers, linked instances, property retargeting, missing inputs and recovery. |
| `test_topology.py`, `test_consumers.py` | Direct, nested and multiple links, four/five/six element transitions, alternate deletion orders, coordinate-only decoys, moved survivors, binder supports and FrameLab BasePath solids through reorder and reopening. |
| `test_gui.py`, `test_rendering.py` | Workbench discovery alongside FrameLab, real Qt events and dimension dialogs, rejection and retry, task-tree deletion, camera rays, perspective and orthographic picking, workplane-aware axis locks, snapping, active plane removal, save/reopen and cleanup. |
| `test_attachment.py`, `test_settings.py` | Part, Body and Assembly frames, offsets, legacy documents, moving and missing supports, native preferences registration, path validation, Esc press and release, the group default and active Part creation. |
| `test_dimensions.py`, `test_dimension_gui.py`, `test_hints.py` | D and M, typed quantities, preselection, previews and cancellation, one-step Undo, reference annotations and simulated native external hit records. |
| `check_startup.py` | Run the FreeCAD GUI executable with an isolated profile, `QT_QPA_PLATFORM=offscreen` and SlvSketch as the initial workbench. PartDesign normally loads SketcherGui first, masking missing resource registration. Verify the native SVG keys and Qt actions as well as `startup.log`, because a failed lookup can return a nonempty help icon. |

Qt offscreen cannot create a live OpenGL context here. Coin nodes, Qt overlay paint and delivered input events can be inspected in the sandbox. The full host Preferences dialog also needs OpenGL. Exercise the registered SlvSketch page through FreeCAD's widget factory in automated tests. Verify native viewport appearance, actual external ray picking and the complete Preferences window on the desktop.

An additional MCP check in the running FreeCAD 26.3 editor sampled six pan and six rotation positions with the timer stopped. The C7 icon remained visible in viewport captures, and its projected Coin center matched the hit rectangle within 0.01 logical pixels on each rendered frame. The image node IDs stayed unchanged. These samples do not measure continuous physical drag latency.

### MANUAL ONLY — desktop acceptance

After the automated build, run the local `--manual` command in [Build and test](#build-and-test) from the Mac desktop. This starts a separate FreeCAD process with the checkout and compiled module on its Python path. The [review macro](../freecad/slvsketch/dev/SlvSketchReview.FCMacro) opens a new sample document and a dock containing six checks. It can also be run from FreeCAD's Macro menu in a session that already discovers this workbench.

1. Orbit and zoom. Inspect the base frame, four uprights, construction circle, labels and overlays.
2. Resize and use the navigation cube. Check icon visibility and the workplane selector. The selector follows saved cube preferences. A temporarily dragged cube position has no exposed getter.
3. Drag an upright endpoint. Check for ghost geometry. Cancel once, commit once and undo once.
4. Snap a Free 3D polyline to a raised point. Switch to XZ, align the camera and verify a plane-bound line after rotating the view.
5. Drag the 60 mm label. Edit it to 65 mm, inspect the solution and undo.
6. Leave editing, save the sample, reopen and double-click the sketch. Check restored geometry, label placement, task panel and the file thumbnail when enabled.

Choose **Pass**, **Fail** or **Untested** per item. The dock saves each change and any notes to `review.json` in the printed session folder. FreeCAD writes its own `startup.log` beside the report for diagnosing warnings. The local and automated launches both start directly in SlvSketch using a fresh profile. A failure takes precedence. The overall result stays **Pending** until every item passes. The tool never reports a visual pass from an offscreen run. No screenshot is captured or uploaded.

Use `--review-status` to read the latest Cocoa report. Newer automated fixtures are ignored. The report describes the desktop session at its timestamp. Check that the reviewed code is current before treating a previous pass as release evidence.
