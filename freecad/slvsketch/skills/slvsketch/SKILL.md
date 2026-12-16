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
- Free 3D is the default. A geometry `wrkpl` binds UV points to a plane. A constraint `wrkpl` controls its projection independently. Use `refs["planes"]` and `refs["axes"]` for built-in references. Supply a plane for rectangles and circular arcs.
- For selection-based constraints use `constraints.prepare(proxy.data(), kind, handles, wrkpl=..., valA=...)` and pass the resulting fields to `proxy.add_constraint(kind, **fields)`. Angles use degrees. For XYZ and principal-plane alignment use `kind, fields = constraints.alignment(proxy.data(), [edge], "XZ")`.
- Expose driving quantities on native FreeCAD properties before setting Expressions. To replace a formula with a number, clear it with `sketch.setExpression(name, None)` and call `proxy.edit_constraint(h, valA=value)` in one batch.
- Use `proxy.add_external(source, ["Edge1", "Vertex2"])` for actual geometry in the same document. Supply `project=plane_handle` for a projection. Check the returned handles. Unsupported curves are skipped. Do not approximate them.
- Keep entity and constraint handles separate in `proxy.delete(handles, constraints=...)`. Use current public indices only to create native LinkSub references. Check their resolved geometry after deletion, construction toggles and reopen.
- For a rejected trial, inspect `SolveError.failed` from `freecad.slvsketch.feature`. For document failures inspect `sketch.State`, `ErrorMsg`, `FailedConstraints`, and retained links. Preserve the original solver semantics and repair inputs instead of silently removing constraints.

## Verify

Run `python3 freecad/slvsketch/dev/run_tests.py` in the managed sandbox. For local commands follow the project's `sandbox-exec -f /Volumes/apphome/apps/freecad.sb` rule. Keep live desktop acceptance with the user. Distinguish a Cocoa review from an offscreen fixture and report all untested checks as pending.
