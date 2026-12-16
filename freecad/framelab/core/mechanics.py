"""Unit-aware section outputs and an explicit bridge to native FEM materials.

Axes are the original asset XY axes through its area centroid. Ixy is the
integral of x*y (the negative OCC tensor off-diagonal). Polar area inertia is
not a Saint-Venant torsion constant. Missing material constants stay unknown.
"""
import json
import math

import FreeCAD as App
import Part

from .transaction import transaction

SECTION_UNITS = dict(SectionArea="mm^2", Ixx="mm^4", Iyy="mm^4", Ixy="mm^4", PolarAreaInertia="mm^4",
    WxPositive="mm^3", WxNegative="mm^3", WyPositive="mm^3", WyNegative="mm^3",
    ReportedArea="mm^2", ReportedIxx="mm^4", ReportedIyy="mm^4", ReportedWx="mm^3", ReportedWy="mm^3",
    ReportedLinearMass="kg/mm", ReportedMass="kg", AssetVolume="mm^3",
    Area="mm^2", Ix="mm^4", Iy="mm^4", LinearDensity="kg/mm",
    YoungsModulus="MPa", Density="kg/m^3")


def restore_units(obj):
    # FreeCAD 1.1's generic PropertyQuantity persists the number, not its unit.
    # The schema fixes dimensions; restoring them needs no OCC work.
    for name, unit in SECTION_UNITS.items():
        if name in obj.PropertiesList and obj.getTypeIdOfProperty(name) == "App::PropertyQuantity":
            setattr(obj, name, App.Units.Quantity("1 "+unit).Unit)


def _property(obj, name, value, unit=None, kind="App::PropertyQuantity", group="Section Mechanics"):
    if name not in obj.PropertiesList:
        if kind == "App::PropertyQuantity":
            kind = {"mm^2": "App::PropertyArea", "cm^2": "App::PropertyArea", "mm^3": "App::PropertyVolume",
                    "cm^3": "App::PropertyVolume", "kg": "App::PropertyMass", "MPa": "App::PropertyPressure",
                    "kg/m^3": "App::PropertyDensity"}.get(unit, kind)
        obj.addProperty(kind, name, group, "", 9)  # ReadOnly | Output
        if unit and kind == "App::PropertyQuantity":
            setattr(obj, name, App.Units.Quantity("1 "+unit).Unit)
    setattr(obj, name, value)


def section_properties(obj):
    """Evaluate OCC integrals once per changed section, never on idle recompute."""
    face = obj.Shape
    c, tensor, box = face.CenterOfMass, face.MatrixOfInertia, face.BoundBox
    for name, value, unit in (
        ("SectionArea", face.Area, "mm^2"), ("Ixx", tensor.A11, "mm^4"),
        ("Iyy", tensor.A22, "mm^4"), ("Ixy", -tensor.A12, "mm^4"),
        ("PolarAreaInertia", tensor.A11+tensor.A22, "mm^4"),
        ("WxPositive", tensor.A11/(box.YMax-c.y), "mm^3"),
        ("WxNegative", tensor.A11/(c.y-box.YMin), "mm^3"),
        ("WyPositive", tensor.A22/(box.XMax-c.x), "mm^3"),
        ("WyNegative", tensor.A22/(c.x-box.XMin), "mm^3")):
        _property(obj, name, value, unit)
    _property(obj, "SectionCentroid", c, kind="App::PropertyVectorDistance")
    _audit(obj)


def catalogue_properties(obj, values, *, material_name="", source=""):
    """Store reported quantities separately from geometry, including their units.

    Keys: Area, Ixx, Iyy, Wx, Wy, LinearMass. Source axes are retained; an axis
    mismatch is reported, never silently swapped. No density is guessed.
    """
    for key, value in values.items():
        quantity = App.Units.Quantity(value)
        _property(obj, "Reported"+key, quantity, value.split(" ", 1)[1], group="Catalogue Mechanics")
    _property(obj, "MechanicalSource", source, kind="App::PropertyString", group="Catalogue Mechanics")
    _property(obj, "MaterialName", material_name, kind="App::PropertyString", group="Material Mechanics")
    _audit(obj)


def fem_section_properties(obj, *, area, ix, iy, density, source,
                           linear_density=None):
    """Expose a vendor section's FEM inputs under direct, unit-aware names.

    ``Ix`` and ``Iy`` retain the vendor's local axes.  Density can be sourced
    independently of Young's modulus and Poisson ratio; a complete native FEM
    material still requires those elastic constants through ``set_material``.
    """
    values = (("Area", area, "mm^2"), ("Ix", ix, "mm^4"),
              ("Iy", iy, "mm^4"), ("Density", density, "kg/m^3"))
    for name, value, unit in values:
        quantity = App.Units.Quantity(value)
        _property(obj, name, quantity, unit, group="FEM Section")
    if linear_density is not None:
        quantity = App.Units.Quantity(linear_density)
        _property(obj, "LinearDensity", quantity, "kg/mm", group="FEM Section")
    _property(obj, "DensitySource", source, kind="App::PropertyString",
              group="FEM Section")
    _audit(obj)


def asset_properties(obj, *, mass=None, material_name="", source=""):
    """Hardware mass is per item, not profile linear mass or material density."""
    _property(obj, "AssetVolume", obj.Shape.Volume, "mm^3")
    catalogue_properties(obj, {"Mass": mass} if mass else {}, material_name=material_name, source=source)


def _audit(obj):
    comparisons = dict(Area="SectionArea", Ixx="Ixx", Iyy="Iyy", Wx="WxPositive", Wy="WyPositive")
    differences = {}
    for reported, measured in comparisons.items():
        value = getattr(obj, "Reported"+reported, None)
        if value and value.Value:
            differences[reported] = getattr(obj, measured).Value/value.Value-1
    if hasattr(obj, "ReportedLinearMass") and hasattr(obj, "Density"):
        differences["LinearMass"] = obj.Density.Value*obj.SectionArea.Value/obj.ReportedLinearMass.Value-1
    # Rounded catalogue values are retained as evidence, not simulation inputs.
    _property(obj, "SectionAudit", json.dumps(dict(relative_difference=differences,
        warning="Catalogue/geometry or axis discrepancy >5%" if any(abs(v)>.05 for v in differences.values()) else "",
        axes="Centroidal asset XY; Ixy=integral(x*y); elastic axis moduli, not applied moments; unsymmetric bending needs full tensor",
        torsion="Unknown; PolarAreaInertia is not the torsion constant")), kind="App::PropertyString")
    complete = all(hasattr(obj, name) for name in
                   ("YoungsModulus", "PoissonRatio", "Density", "MaterialSource"))
    if complete:
        status = "Explicit isotropic constants supplied"
    elif hasattr(obj, "Density"):
        status = "Density supplied; Young's modulus and Poisson ratio are required for solid FEM"
    else:
        status = "Unknown E, Poisson ratio and density; set_material required for FEM"
    _property(obj, "MaterialStatus", status, kind="App::PropertyString",
              group="Material Mechanics")


def set_material(profil, *, name, youngs_modulus, poisson_ratio, density, source):
    """Explicit material inputs; quantities must include pressure/density units."""
    young, rho = (App.Units.Quantity(v) for v in (youngs_modulus, density))
    poisson = float(poisson_ratio)
    if young.Unit != App.Units.Quantity("1 MPa").Unit or rho.Unit != App.Units.Quantity("1 kg/m^3").Unit:
        raise ValueError("Young's modulus needs pressure units; density needs mass/volume units")
    if not all(math.isfinite(v) for v in (young.Value, rho.Value, poisson)) or min(young.Value, rho.Value)<=0 or not -1<poisson<.5:
        raise ValueError("Invalid isotropic material constants")
    if not name.strip() or not source.strip():
        raise ValueError("Material name and source are required")
    with transaction(profil.Document, "Set section material"):
        for key, value, unit, kind in (
            ("MaterialName", name, None, "App::PropertyString"),
            ("YoungsModulus", young, "MPa", "App::PropertyQuantity"),
            ("PoissonRatio", poisson, None, "App::PropertyFloat"),
            ("Density", rho, "kg/m^3", "App::PropertyQuantity"),
            ("MaterialSource", source, None, "App::PropertyString")):
            _property(profil, key, value, unit, kind, "Material Mechanics")
        _audit(profil)


def material_dictionary(profil):
    required = ("YoungsModulus", "PoissonRatio", "Density", "MaterialSource")
    if any(key not in profil.PropertiesList for key in required):
        raise ValueError("Material constants are unknown; call set_material with sourced E, nu and density")
    return dict(Name=profil.MaterialName, YoungsModulus=f"{profil.YoungsModulus.getValueAs('MPa').Value:g} MPa",
                PoissonRatio=str(profil.PoissonRatio), Density=f"{profil.Density.getValueAs('kg/m^3').Value:g} kg/m^3",
                Description=profil.MaterialSource)


class SolidProxy:
    """Live, world-placed solids only: mounting reference vertices are excluded."""
    def execute(self, obj):
        from .feature import body_of
        if not obj.Source:
            obj.Shape = Part.Shape()
            return
        body = obj.Source if obj.Source.isDerivedFrom("PartDesign::Body") else body_of(obj.Source)
        source = body.Tip if obj.Source == body else obj.Source
        if source is None or source.ErrorMsg:
            obj.Shape = Part.Shape()
            return
        shape = source.Shape
        if not shape.Solids:
            obj.Shape = Part.Shape()
            return
        transform = body.getGlobalPlacement()
        solids = [s.transformed(transform.toMatrix(), True) for s in shape.Solids]
        obj.Shape = solids[0] if len(solids)==1 else Part.makeCompound(solids)

    def dumps(self):
        return None

    def loads(self, state):
        pass


def create_fem_material(body, *, analysis=None, material=None):
    """Return (native FEM material, live solid geometry), ready for 3D meshing.

    FreeCAD 1.1's native beam section enum has no arbitrary slotted extrusion.
    Use solid elements; do not substitute a bounding rectangle for its stiffness.
    A caller may explicitly supply a native FEM Material dictionary instead.
    """
    import ObjectsFem
    from .api import steps
    history = steps(body) if body.isDerivedFrom("PartDesign::Body") else []
    if not history:
        raise ValueError("Choose a FrameLab profile or hardware Body")
    init = history[0]
    profil = init.Profil if hasattr(init, "Profil") else init.Asset
    data = dict(material) if material is not None else material_dictionary(profil)
    for key, unit in (("YoungsModulus", "MPa"), ("Density", "kg/m^3")):
        q = App.Units.Quantity(data[key])
        if q.Unit != App.Units.Quantity("1 "+unit).Unit or not math.isfinite(q.Value) or q.Value<=0:
            raise ValueError("Invalid FEM "+key)
    nu = float(data["PoissonRatio"])
    if not math.isfinite(nu) or not -1<nu<.5:
        raise ValueError("Invalid FEM PoissonRatio")
    doc = body.Document
    if analysis is not None and analysis.Document != doc:
        raise ValueError("FEM analysis must belong to the same document")
    if body.Tip.ErrorMsg or not body.Tip.Shape.Solids:
        raise ValueError("Body has no valid solid for FEM")
    with transaction(doc, "Create FEM material and geometry"):
        solid = doc.addObject("Part::FeaturePython", "FEMSolid")
        solid.Label = body.Label+" FEM solid"
        solid.addProperty("App::PropertyLinkGlobal", "Source")
        solid.Source = body
        solid.Proxy = SolidProxy()
        solid.Proxy.execute(solid)
        obj = ObjectsFem.makeMaterialSolid(doc, "FrameLabMaterial")
        obj.Material = data
        obj.References = [(solid, tuple("Solid"+str(i) for i in range(1, len(solid.Shape.Solids)+1)))]
        if analysis:
            analysis.addObject(obj)
        doc.recompute()
    return obj, solid
