"""Persistent Profil assets and live user sections; no GUI imports."""

import importlib.util
import json
from pathlib import Path

import FreeCAD as App
import Part

from .geometry import section_face
from .transaction import transaction

VENDOR_ROOT = Path(__file__).resolve().parents[3] / "vendor"


class ProfilProxy:
    def onDocumentRestored(self, obj):
        from .mechanics import restore_units
        restore_units(obj)
        from .vendor import upgrade_asset_metadata
        upgrade_asset_metadata(obj)

    def execute(self, obj):
        if not obj.Source:
            if obj.LiveSource:
                obj.Shape = Part.Shape()
                obj.ErrorMsg = "Profil source was deleted"
            return
        try:
            shape = obj.Source.Shape.copy()
            shape.Placement = App.Placement()
            obj.Shape = section_face(shape)
            from .mechanics import section_properties
            section_properties(obj)
            obj.ErrorMsg = ""
        except Exception as error:
            obj.Shape = Part.Shape()
            obj.ErrorMsg = str(error)

    def dumps(self):
        return None

    def loads(self, state):
        pass


def create_profil(doc, section, *, name="Profil", material_category="Custom",
                  alignment_points=None, slots=None, asset_id="custom", version="1",
                  source="User-defined section"):
    """section is a local XY Shape or a live Sketch/Part object in doc."""
    linked = hasattr(section, "Document")
    if linked and section.Document != doc:
        raise ValueError("Profil source must belong to this document")
    shape = section.Shape.copy() if linked else section.copy()
    if linked:
        shape.Placement = App.Placement()
    face = section_face(shape)
    points = alignment_points or {"center": [0, 0, 0]}
    for point in points.values():
        if len(point) != 3 or abs(point[2]) > 1e-7:
            raise ValueError("Alignment points must be XYZ points in the section plane")
    with transaction(doc, "Create Profil"):
        obj = doc.addObject("Part::FeaturePython", name)
        for prop, value in (("MaterialCategory", material_category), ("AssetId", asset_id),
                            ("AssetVersion", version), ("Units", "mm"), ("SourceInfo", source),
                            ("AlignmentPoints", json.dumps(points)),
                            ("Slots", json.dumps(slots or [])), ("ErrorMsg", "")):
            obj.addProperty("App::PropertyString", prop, "Profil")
            setattr(obj, prop, value)
        obj.addProperty("App::PropertyLinkGlobal", "Source", "Profil")
        obj.addProperty("App::PropertyBool", "LiveSource", "Profil")
        obj.Source = section if linked else None
        obj.LiveSource = linked
        obj.setEditorMode("LiveSource", 2)
        obj.setEditorMode("ErrorMsg", 1)
        obj.Shape = face
        from .mechanics import section_properties
        section_properties(obj)
        obj.Proxy = ProfilProxy()
        if App.GuiUp:
            obj.ViewObject.Proxy = 0
            obj.Visibility = False
        doc.recompute()
    return obj


def rectangle_profil(doc, width=20, height=20, *, wall=0, material_category="Custom"):
    """Explicitly dimensioned rectangular solid or hollow stock, not vendor data."""
    if min(width, height) <= 0 or wall < 0 or 2 * wall >= min(width, height):
        raise ValueError("Invalid rectangular section dimensions")

    def wire(w, h):
        pts = [App.Vector(x * w / 2, y * h / 2, 0)
               for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1), (-1, -1))]
        return Part.makePolygon(pts)

    wires = [wire(width, height)]
    if wall:
        wires.append(wire(width - 2 * wall, height - 2 * wall))
    face = Part.makeFace(wires, "Part::FaceMakerBullseye")
    return create_profil(doc, face, name="RectangleProfil", material_category=material_category,
                         alignment_points={"center": [0, 0, 0],
                                           "bottom_left": [-width / 2, -height / 2, 0]})


def _config(package):
    path = VENDOR_ROOT / package / "config.py"
    if path.resolve().parent.parent != VENDOR_ROOT.resolve():
        raise ValueError("Invalid vendor package name")
    spec = importlib.util.spec_from_file_location("framelab_vendor_" + package, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def vendor_profiles():
    """Available section assets; connector-only packages are excluded."""
    result = []
    for path in sorted(VENDOR_ROOT.glob("*/config.py")):
        config = _config(path.parent.name)
        if hasattr(config, "FRAMELAB_PROFILES"):
            result.extend((path.parent.name, key) for key in config.FRAMELAB_PROFILES)
    return result


def read_section_dxf(path):
    """Read XY lines, arcs, circles and closed bulged polylines without Draft."""
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    if len(lines) % 2:
        raise ValueError("Malformed section DXF")
    pairs = [(int(lines[i]), lines[i + 1].strip()) for i in range(0, len(lines), 2)]
    entities, current, inside = [], None, False
    for code, value in pairs:
        if (code, value) == (2, "ENTITIES"):
            inside = True
        elif inside and code == 0:
            if current:
                entities.append(current)
            current = None if value == "ENDSEC" else [value, {}, []]
            if value == "ENDSEC":
                inside = False
        elif inside and current:
            current[1][code] = value
            current[2].append((code, value))
    edges = []
    for kind, data, tokens in entities:
        if data.get(6, "").upper().startswith("CENTER"):
            continue  # Explicit DXF centre-line annotation, not a contour.
        def point(code):
            return App.Vector(float(data[code]), float(data[code + 10]),
                              float(data.get(code + 20, 0)))
        if kind == "POINT":
            continue  # Construction point, not a section contour.
        if kind == "LWPOLYLINE":
            if (not int(data.get(70, 0)) & 1 or abs(float(data.get(38, 0))) > 1e-7
                    or any(abs(float(data.get(c, 0))) > 1e-9 for c in (210, 220))
                    or abs(abs(float(data.get(230, 1)))-1) > 1e-9):
                raise ValueError("Section polylines must be closed in the XY plane")
            start_index = len(edges)
            vertices = []
            for code, value in tokens:
                if code == 10:
                    vertices.append([float(value), 0., 0.])
                elif code in (20, 42):
                    vertices[-1][1 if code == 20 else 2] = float(value)
            for first, last in zip(vertices, vertices[1:]+vertices[:1]):
                a, b = App.Vector(*first[:2], 0), App.Vector(*last[:2], 0)
                chord = b-a
                if chord.Length < 1e-7:
                    continue
                if abs(first[2]) < 1e-12:
                    edges.append(Part.makeLine(a, b))
                else:
                    middle = (a+b)*.5-App.Vector(-chord.y, chord.x, 0)*(first[2]/2)
                    edges.append(Part.Arc(a, middle, b).toShape())
            if float(data.get(230, 1)) < 0:
                # Autodesk OCS arbitrary-axis rule: -Z maps X to -X, Y to Y.
                for edge in edges[start_index:]:
                    edge.rotate(App.Vector(), App.Vector(0, 1, 0), 180)
        elif kind == "LINE":
            start, end = point(10), point(11)
            # Supplied contours contain zero-length exporter artefacts.
            if (end - start).Length > 1e-7:
                edges.append(Part.makeLine(start, end))
        elif kind in ("ARC", "CIRCLE"):
            if (any(abs(float(data.get(c, 0))) > 1e-9 for c in (210, 220))
                    or abs(abs(float(data.get(230, 1)))-1) > 1e-9):
                raise ValueError("Section arcs must lie in the XY plane")
            start, end = (float(data[50]), float(data[51])) if kind == "ARC" else (0, 360)
            if end <= start:
                end += 360
            edge = Part.makeCircle(float(data[40]), point(10), App.Vector(0, 0, 1), start, end)
            if float(data.get(230, 1)) < 0:
                edge.rotate(App.Vector(), App.Vector(0, 1, 0), 180)
            edges.append(edge)
        else:
            raise ValueError("Unsupported section DXF entity: " + kind)
    return section_face(Part.makeCompound(edges))


def load_vendor_profil(doc, package, asset_id):
    from .vendor import link_vendor_asset
    return link_vendor_asset(package + "/" + asset_id, doc, kind="profil")
