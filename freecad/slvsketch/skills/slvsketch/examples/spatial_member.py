"""Create a spatial member with a named length and independent XY projection."""
import FreeCAD as App
from freecad import slvsketch as ss

doc = App.newDocument("SlvExample")
sketch = ss.create(doc)
proxy = sketch.Proxy
with proxy.batch("Build spatial member"):
    refs = proxy.data()
    edge = proxy.add_line(refs["origin"], (30, 40, 120))
    a, b = proxy.endpoints(edge)
    distance = proxy.add_constraint(ss.SLVS_C_PT_PT_DISTANCE, ptA=a, ptB=b, valA=130)
    proxy.add_constraint(ss.SLVS_C_PT_PT_DISTANCE, ptA=a, ptB=b,
                         wrkpl=refs["planes"]["XY"], valA=50)
    proxy.expose_dimension(distance, "MemberLength")
    proxy.measure("ActualLength", a, b)
sketch.setExpression("MemberLength", "170 mm")
doc.recompute()
assert not sketch.ErrorMsg and "Invalid" not in sketch.State
assert sketch.Shape.isValid() and abs(sketch.ActualLength.Value - 170) < 1e-6
assert sketch.DOF == 1
