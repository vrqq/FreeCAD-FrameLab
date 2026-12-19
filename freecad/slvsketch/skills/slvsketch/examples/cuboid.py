"""Twelve edges of a freely orientable rectangular cuboid in one SlvSketch."""
from math import isfinite

from freecad import slvsketch as ss


def add_cuboid(proxy, width=40, depth=60, height=10):
    """Return named line handles. Dimensions are initial values in mm."""
    if not all(isfinite(x) and x > 0 for x in (width, depth, height)):
        raise ValueError("Cuboid dimensions must be positive and finite")
    with proxy.batch("Draw cuboid edges"):
        # Start both rings at the same XY corner and traverse in the same order.
        base = proxy.add_rectangle((0, 0, 0), (width, depth, 0), wrkpl=0)
        top = proxy.add_rectangle((0, 0, height), (width, depth, height), wrkpl=0)
        posts = []
        for lower, upper in zip(base, top):
            bottom = proxy.endpoints(lower)[0]
            tip = proxy.endpoints(upper)[0]
            posts.append(proxy.add_line(tip, bottom, wrkpl=0))

        # AB and BC determine both sizes. BB' is the common face normal.
        for i in (0, 1):
            proxy.add_constraint(ss.SLVS_C_EQUAL_LENGTH_LINES, entityA=base[i], entityB=top[i])
        for edge in (base[0], base[1], top[0], top[1]):
            proxy.add_constraint(ss.SLVS_C_PERPENDICULAR, entityA=posts[1], entityB=edge)
        # Remove the remaining twist between the two rectangular rings.
        proxy.add_constraint(ss.SLVS_C_PERPENDICULAR, entityA=base[0], entityB=top[1])

    names = ("AB", "BC", "CD", "DA", "A'B'", "B'C'", "C'D'", "D'A'", "A'A", "B'B", "C'C", "D'D")
    return dict(zip(names, (*base, *top, *posts), strict=True))


if __name__ == "__main__":
    import FreeCAD as App

    doc = App.newDocument("SlvCuboid")
    sketch = ss.create(doc)
    edges = add_cuboid(sketch.Proxy)
    doc.recompute()
    assert sketch.SolverStatus == "Solved" and sketch.DOF == 9
    assert sketch.Shape.isValid() and len(sketch.Shape.Edges) == 12
    if App.GuiUp:
        import FreeCADGui as Gui

        view = Gui.getDocument(doc.Name).activeView()
        view.viewAxonometric()
        view.fitAll()
