---
name: slvsketch
description: Create, edit, diagnose and test FreeCAD SlvSketch 3D sketches through the headless FeaturePython API. Use for free and workplane geometry, native SolveSpace constraints, external references, dimensions, stable topology and downstream FreeCAD or FrameLab objects.
---

# SlvSketch

Run modeling code inside FreeCAD 26.3 or its bundled Python. Inspect the actual proxy API in [feature.py](../../feature.py) and available native operands in [slvs.py](../../slvs.py). When present, read the checkout's [development guide](../../../../devdoc/devguide_slvsketch.md) for design and test contracts.

## Create or edit geometry

Work in the user's intended document and container. Use a temporary document for isolated tests. Preserve existing unsaved work. Group related changes with `proxy.batch(label)`. Standalone operations recompute and own a transaction unless the caller already has one.

[Run the spatial member example](examples/spatial_member.py) in a disposable document. It creates a line from the fixed origin, constrains its true length and XY projection, changes the length through a FreeCAD expression and verifies that the endpoint retains one DOF.

```python
from freecad import slvsketch as ss
from freecad.slvsketch import constraints, shape

sketch = ss.create(doc)
proxy = sketch.Proxy
with proxy.batch("Spatial member"):
    refs = proxy.data()
    edge = proxy.add_line(refs["origin"], (30, 40, 120))
    fields = constraints.prepare(proxy.data(), ss.SLVS_C_PT_PT_DISTANCE, [edge], valA=130)
    length = proxy.add_constraint(ss.SLVS_C_PT_PT_DISTANCE, **fields)
    proxy.expose_dimension(length, "MemberLength")
doc.recompute()
assert sketch.Shape.isValid() and not sketch.ErrorMsg
```

- `proxy.data()` returns a detached snapshot. Read geometry by handle through `proxy.entity(h)`, `proxy.endpoints(h)` and `shape.point(proxy.data(), h)`. Use proxy methods for every edit.
- Pass sketch-local XYZ coordinates in millimeters. Pass an existing point handle to snap a new endpoint with an explicit Coincident constraint. Identical coordinates alone create no dependency.
- Free 3D is the default. A geometry `wrkpl` binds UV points to a plane. A constraint `wrkpl` controls its projection independently. Use `refs["planes"]` and `refs["axes"]` for built-in references. A rectangle with `wrkpl=0` uses spatial endpoints. Supply a saved plane for UV rectangles and circular arcs.
- For selection-based constraints use `constraints.prepare(proxy.data(), kind, handles, wrkpl=..., valA=...)` and pass the resulting fields to `proxy.add_constraint(kind, **fields)`. Angles use degrees. For XYZ and principal-plane alignment use `kind, fields = constraints.alignment(proxy.data(), [edge], "XZ")`.
- Expose driving quantities on native FreeCAD properties before setting Expressions. To replace a formula with a number, clear it with `sketch.setExpression(name, None)` and call `proxy.edit_constraint(h, valA=value)` in one batch.
- Use `proxy.add_external(source, ["Edge1", "Vertex2"])` for actual geometry in the same document. Supply `project=plane_handle` for a projection. Check the returned handles. Unsupported curves are skipped. Do not approximate them.
- Keep entity and constraint handles separate in `proxy.delete(handles, constraints=...)`. Use current public indices only to create native LinkSub references. Check their resolved geometry after deletion, construction toggles and reopen.
- For a rejected trial, inspect `SolveError.failed` from `freecad.slvsketch.feature`. For document failures inspect `sketch.State`, `ErrorMsg`, `FailedConstraints`, and retained links. Preserve the original solver semantics and repair inputs instead of silently removing constraints.

## Rectangular cuboid edges and corner snaps

Use **two Free 3D rectangles, four corner posts, two equal lengths and five perpendiculars** for a box that can rotate freely. The [runnable example](examples/cuboid.py) returns all twelve line handles by corner name. The IDs in this drawing belong to one worked sketch. Always read the actual endpoint handles in another sketch.

![Cuboid showing the eight corner snaps and the five perpendicular constraints](examples/cuboid.svg)

1. Draw the base ABCD and top A′B′C′D′ with `proxy.add_rectangle(..., wrkpl=0)`. Start the top directly above the base. Each rectangle already closes its corners and maintains right angles.
2. Join the matching corners in **Free 3D**. For each post, click the two existing endpoints or call `proxy.add_line(top_point, bottom_point, wrkpl=0)` with point handles from `proxy.endpoints(edge)`. This creates two independent endpoints with two spatial Coincident constraints. An interior line snap permits sliding. Repeating XYZ coordinates creates no snap.
3. Match the two independent side lengths across the rings. In the drawing, C29 makes E68 equal to E53 and C30 makes E56 equal to E65.
4. Use B′B (E80) as the reference post. Make it perpendicular to both adjacent base sides E56 and E53, then to both adjacent top sides E65 and E68 (C39–C42). This makes the two faces parallel.
5. Remove the remaining twist with AB perpendicular to B′C′ (E56 ⟂ E68, C43). Keep all five relations spatial. With the corners paired in the same order and the faces initially aligned, the other three posts follow. Extra parallel or equal-length constraints on those posts are redundant.

| Post | Top endpoint snap | Base endpoint snap |
|---|---|---|
| A′A · E89 | C37 · E87 → E63 on E65 | C38 · E88 → E55 on E56 |
| B′B · E80 | C31 · E78 → E64 on E65 | C32 · E79 → E52 on E53 |
| C′C · E83 | C33 · E81 → E67 on E68 | C34 · E82 → E49 on E50 |
| D′D · E86 | C35 · E84 → E70 on E71 | C36 · E85 → E48 on E50 |

When repairing a skew box, preserve existing snaps. Seed each upper corner and its coincident post tip at the matching base corner plus the intended height along the base normal. Move all endpoints together in one batch before solving. Check that the base stayed put and every post has the intended length.

An isolated box has **9 DOF** before sizing, including six for placement. Dimension AB, BC and B′B once each to leave **6 DOF**. For a true cube, make BC and B′B equal to AB and dimension only AB. Check the solved geometry as well as the DOF because crossed corner pairings can produce a different solution.

## Verify

Run `python3 freecad/slvsketch/dev/run_tests.py` in the managed sandbox. For local commands follow the project's `sandbox-exec -f /Volumes/apphome/apps/freecad.sb` rule. Keep live desktop acceptance with the user. Distinguish a Cocoa review from an offscreen fixture and report all untested checks as pending.
