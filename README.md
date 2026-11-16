<!-- SPDX-License-Identifier: CC0-1.0 -->
<!-- SPDX-FileNotice: Part of the FrameLab workbench. -->

# FrameLab

FrameLab is a FreeCAD 1.1 workbench for parametric profile-frame design.

Implemented on FreeCAD 1.1.4: Line → Profil → `PartDesign::Body` with a pinned
`Init`, followed by ordered `PartDesign::FeaturePython` machining steps. The
first machining operation is `Miter` (signed extension and endpoint plane cut).

## GUI

1. Activate **FrameLab**, select a Line or one straight edge, and run
   **从 Line 创建型材**. Choose a rectangular solid/tube, a closed XY Sketch,
   an existing Profil, or an APAS section. An active App::Part receives the Body.
2. Select the Body and run **Miter 端头切割**. Choose Start/End, enter a signed
   extension, and set the plane normal. Preview updates the model; Cancel rolls
   back the whole operation. An extension beginning with `=` is a FreeCAD expression.
3. Double-click Init/Miter to edit. The property editor also exposes the full
   parameters, including Body.BasePath and Init.Profil. Toolbar commands move
   or delete selected processing steps. Init remains first and cannot be deleted
   independently through these commands or the tree's Delete action.

Init's **Profil** selector can reuse a document reference, load a logical ID such
as `apas/ALU_P6_2020`, or open the category browser. The browser uses a supplier /
category tree, debounced search and 100-row pages. It reads catalogue metadata
without generating geometry and displays only the selected item's thumbnail,
limited to 144×112 pixels. Init accepts section assets only; the general browser
under **FrameLab → VendorReference → Browse assets…** also imports connectors and
fasteners. Unavailable geometry remains visible with an explanation.

Imported references are grouped under **VendorReference**, with labels such as
`apas/ALU_P6_2020`. Importing the same ID again returns the existing object.
References appear in the tree on import and stay listed after preview use;
their geometry is hidden in the viewport. **Hide all unused**, available in the
group's context menu and the VendorReference submenu, hides unreferenced entries
without deleting cached objects. Existing Links remain intact, and reuse reveals
the reference again. Hidden/listed state is saved in the document. Cancel in a
task panel rolls back imports and Profil changes made during that edit.

Move operations update Group, BaseFeature and Tip together, reject native
dependency cycles, and support undo/redo. Deleting a step clears links to it;
dependent steps show ErrorMsg and an empty Shape until the reference is repaired
or deletion is undone. Yellow icons mark failed steps.

## Python / FCMacro

```python
import FreeCAD as App
import Part
from freecad.framelab.core import create_body, rectangle_profil, add_miter

doc = App.newDocument("Frame")
line = doc.addObject("Part::Feature", "Line")
line.Shape = Part.makeLine(App.Vector(), App.Vector(0, 0, 200))
profil = rectangle_profil(doc, 40, 20, wall=2, material_category="Steel")
body = create_body(line, profil)
miter = add_miter(body, side="End", extension=10,
                  plane_normal=App.Vector(1, 0, 1))
doc.recompute()
```

The core API works without FreeCADGui. `create_profil(doc, shape_or_sketch, ...)`
supports custom sections, alignment IDs, material categories and slots. Sketch
geometry stays linked; imported vendor faces and metadata are embedded in FCStd.
`load_vendor_profil(doc, "apas_aluminum_profile", "P6-2020")` loads a vendor
section through its config.py contract and reuses VendorReference. The generic
entry point is:

```python
from freecad.framelab.core import link_vendor_asset, hide_unused_assets
profil = link_vendor_asset("apas/ALU_P6_2020", doc, kind="profil")
nut_reference = link_vendor_asset("bosch/3842523135", doc)
hide_unused_assets(doc)
```

Omitting `doc` uses the active document. IDs are logical catalogue identifiers,
not filesystem paths; `apas/P6_2020` and the legacy package/model ID are aliases.
`listed=False` imports a reference without listing it until used. Config packages
declare `FRAMELAB_VENDOR_ID`, `FRAMELAB_VENDOR_NAME`, `FRAMELAB_ASSETS` and
`create_asset(doc, key)`. Metadata includes label, kind, category path, aliases,
optional preview, availability and description. `asset_catalogue(refresh=True)`
reloads metadata; only `create_asset` generates geometry. The development Bosch
package contains selected connectors/fasteners and profile metadata; missing
profile geometry is not substituted with a guessed section. The full source
catalogue in devdoc is a reference, not an automatically imported asset library.

Custom PostFeatures subclass
`core.feature.PostFeature`, declare `material_categories`, implement
`compute(obj, previous) -> (shape, process_data)`, and are appended with
`add_post_feature(body, ProxyClass, **properties)`. Their module must remain
importable when reopening FCStd files.

## Geometry conventions and current scope

- Only one nonzero straight edge is supported as BasePath. Arc/BSpline and the
  other PostFeatures in [the design guide](devdoc/devguide.md) are future work.
- Profil is one connected XY face, optionally with holes. Init translates its
  alignment point to the origin, adds XY Offset, rotates by Angle, and maps it
  into the path frame. ReferenceDirection defines X after projection; Z follows
  Start → End, and Y = Z × X. A parallel reference direction is an error.
- The path is resolved in the containing Part's coordinates; Body.Placement is
  an additional transform. Body/Part movement propagates to linked downstream
  consumers through PostFeature placement snapshots.
- Both Miter endpoint frames use the path's X/Y/Z directions. PlaneNormal is in
  this frame, independent of Init.Angle. Extension moves the selected endpoint
  outward when positive and inward when negative. It locates the plane; stock
  is extended along the same tangent as far as needed to fill the whole plane,
  then clipped to retain the interior side. Zero or negative Extension may also
  need extra material on the far side of an oblique plane. The final end has no
  missing wedge or residual flat cap. A zero normal or a plane parallel to the
  path is rejected.
- Each step stores its complete Shape and cumulative ProcessData. Miter preserves
  previous cuts and extends a connected planar end cap; ambiguous disconnected
  end faces and invalid/multiple-solid results produce ErrorMsg.
- Seven supplied APAS section files currently form valid faces: P6-2020,
  P6-2040, P6-2060, P8-4040, P8-4040L, P8-4040R and P8-4080L. P6-2080 and
  P8-4080 contain open contours and are rejected explicitly. P6-4040 has no
  extracted section. The importer excludes explicitly marked DXF centre lines
  and zero-length exporter artefacts; it does not reconstruct missing contours.

## Development and validation

See [the executable example and regression instructions](freecad/framelab/dev/spike_FrameLabCore/README.md).
Production code lives in `core/`, `post_feature/` and `gui/`; integration tests
live in `test/`. Temporary scripts and generated documents go in
`freecad/framelab/dev/temp/`. Existing spike experiments are independent.

The VendorReference change has its own focused suite:
`runpy.run_path(str(root / "test/test_vendor_reference_freecad.py"))["run_tests"]()`
inside FreeCAD. It covers reference reuse/hiding/persistence, Init selection and
transaction rollback, and a synthetic 5,000-item catalogue without generating
those assets. All 14 focused checks pass on FreeCAD 1.1.4; the existing full
suite was not run for this change.
