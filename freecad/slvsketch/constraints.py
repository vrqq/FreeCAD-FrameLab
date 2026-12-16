"""Translate a selection to libslvs fields and measure initial dimension values.

The native binding owns signatures and safety checks. The selection and preview
functions here do not add equations or evaluate whether a constraint is solved.
"""
from __future__ import annotations

import math
from itertools import pairwise

from . import slvs as s
from .shape import index
from .i18n import tr


NAMES = {
    s.SLVS_C_POINTS_COINCIDENT: "Coincident",
    s.SLVS_C_PT_PT_DISTANCE: "Distance",
    s.SLVS_C_PT_PLANE_DISTANCE: "Point to plane distance",
    s.SLVS_C_PT_LINE_DISTANCE: "Point to line distance",
    s.SLVS_C_PT_IN_PLANE: "Point in plane",
    s.SLVS_C_PT_ON_LINE: "Point on line",
    s.SLVS_C_EQUAL_LENGTH_LINES: "Equal line lengths",
    s.SLVS_C_LENGTH_RATIO: "Line length ratio",
    s.SLVS_C_EQ_LEN_PT_LINE_D: "Line length equals point to line distance",
    s.SLVS_C_EQ_PT_LN_DISTANCES: "Equal point to line distances",
    s.SLVS_C_EQUAL_ANGLE: "Equal angles",
    s.SLVS_C_EQUAL_LINE_ARC_LEN: "Equal line and arc lengths",
    s.SLVS_C_SYMMETRIC: "Symmetric about a plane",
    s.SLVS_C_SYMMETRIC_HORIZ: "Symmetric about horizontal axis",
    s.SLVS_C_SYMMETRIC_VERT: "Symmetric about vertical axis",
    s.SLVS_C_SYMMETRIC_LINE: "Symmetric about a line",
    s.SLVS_C_AT_MIDPOINT: "Midpoint",
    s.SLVS_C_HORIZONTAL: "Horizontal",
    s.SLVS_C_VERTICAL: "Vertical",
    s.SLVS_C_DIAMETER: "Diameter",
    s.SLVS_C_PT_ON_CIRCLE: "Point on cylinder of circle or arc",
    s.SLVS_C_SAME_ORIENTATION: "Same orientation",
    s.SLVS_C_ANGLE: "Angle",
    s.SLVS_C_PARALLEL: "Parallel",
    s.SLVS_C_PERPENDICULAR: "Perpendicular",
    s.SLVS_C_ARC_LINE_TANGENT: "Arc tangent to line",
    s.SLVS_C_CUBIC_LINE_TANGENT: "Cubic tangent to line",
    s.SLVS_C_EQUAL_RADIUS: "Equal radii",
    s.SLVS_C_PROJ_PT_DISTANCE: "Signed distance along direction",
    s.SLVS_C_WHERE_DRAGGED: "Lock point",
    s.SLVS_C_CURVE_CURVE_TANGENT: "Tangent curves",
    s.SLVS_C_LENGTH_DIFFERENCE: "Line length difference",
    s.SLVS_C_ARC_ARC_LEN_RATIO: "Arc length ratio",
    s.SLVS_C_ARC_LINE_LEN_RATIO: "Arc length / line length",
    s.SLVS_C_ARC_ARC_DIFFERENCE: "Arc length difference",
    s.SLVS_C_ARC_LINE_DIFFERENCE: "Arc length minus line length",
    s.SLVS_C_CIRCLE_LINE_TANGENT: "Circle tangent to line",
}

_RATIOS = (s.SLVS_C_LENGTH_RATIO, s.SLVS_C_ARC_ARC_LEN_RATIO, s.SLVS_C_ARC_LINE_LEN_RATIO)
_DIFFERENCES = (s.SLVS_C_LENGTH_DIFFERENCE, s.SLVS_C_ARC_ARC_DIFFERENCE, s.SLVS_C_ARC_LINE_DIFFERENCE)
# These operate on the intrinsic entity or an explicit direction, irrespective
# of the active drawing plane. Leave their wrkpl empty to avoid misleading labels.
INTRINSIC = frozenset((
    s.SLVS_C_PT_PLANE_DISTANCE, s.SLVS_C_PT_IN_PLANE, s.SLVS_C_DIAMETER,
    s.SLVS_C_PT_ON_CIRCLE, s.SLVS_C_SAME_ORIENTATION, s.SLVS_C_EQUAL_RADIUS,
    s.SLVS_C_PROJ_PT_DISTANCE, s.SLVS_C_ARC_ARC_LEN_RATIO, s.SLVS_C_ARC_ARC_DIFFERENCE,
))
ENDPOINTS = frozenset((
    s.SLVS_C_ARC_LINE_TANGENT, s.SLVS_C_CUBIC_LINE_TANGENT, s.SLVS_C_CURVE_CURVE_TANGENT,
))
INVERTIBLE = frozenset((s.SLVS_C_ANGLE, s.SLVS_C_EQUAL_ANGLE))
_ENTITY_NAMES = {
    s.SLVS_E_POINT_IN_2D: 'point', s.SLVS_E_POINT_IN_3D: 'point',
    s.SLVS_E_NORMAL_IN_2D: 'normal', s.SLVS_E_NORMAL_IN_3D: 'normal',
    s.SLVS_E_WORKPLANE: 'plane', s.SLVS_E_LINE_SEGMENT: 'line',
    s.SLVS_E_ARC_OF_CIRCLE: 'arc', s.SLVS_E_CIRCLE: 'circle', s.SLVS_E_CUBIC: 'cubic',
}


def label(kind):
    return tr(NAMES[kind]) if kind in NAMES else tr("Constraint {0}", kind)


def dimension_type(kind):
    """Return the native property type, including signed distances."""
    if kind in _RATIOS:
        return 'App::PropertyFloat'
    if kind in _DIFFERENCES or kind in (
        s.SLVS_C_PT_PLANE_DISTANCE, s.SLVS_C_PT_LINE_DISTANCE, s.SLVS_C_PROJ_PT_DISTANCE
    ):
        return 'App::PropertyDistance'
    if kind == s.SLVS_C_ANGLE:
        return 'App::PropertyAngle'
    if kind in (s.SLVS_C_DIAMETER, s.SLVS_C_PT_PT_DISTANCE):
        return 'App::PropertyLength'
    return None


def selection_hint(kind):
    """Render the binding's accepted alternatives in selection order."""
    def describe(types):
        return '/'.join(dict.fromkeys(tr(_ENTITY_NAMES[t]) for t in types))
    variants = [', '.join(map(describe, spec.values())) for spec in s.OPERANDS[kind]]
    if kind == s.SLVS_C_PT_PT_DISTANCE:
        variants.append(tr('line'))
    hint = tr(' or ').join(variants)
    return tr('{0} (in a workplane)', hint) if kind in s.PLANAR else hint


def alignment(data, selection, reference):
    """Return a native spatial constraint for a line and a principal axis or plane."""
    entities = {e['h']: e for e in data['entities']}
    if len(selection) != 1 or entities.get(selection[0], {}).get('type') != s.SLVS_E_LINE_SEGMENT:
        raise ValueError(tr('Select one line to align with {0}', reference))
    if reference in data['axes']:
        kind = s.SLVS_C_PARALLEL
        direction = data['axes'][reference]
    elif reference in data['planes']:
        kind = s.SLVS_C_PERPENDICULAR
        direction = entities[data['planes'][reference]]['normal']
    else:
        raise ValueError(tr('Unknown principal direction {0}', reference))
    return kind, prepare(data, kind, [selection[0], direction], wrkpl=0)


def _split_selection(data, selection):
    geo = index(data)
    points, edges = [], []
    for h in selection:
        if h not in geo.entities:
            raise ValueError('An operand is no longer in this sketch')
        if geo.entities[h]['type'] in (s.SLVS_E_POINT_IN_2D, s.SLVS_E_POINT_IN_3D):
            points.append(h)
        else:
            edges.append(h)
    return geo, points, edges


def coincident(data, selection, wrkpl=0):
    """Resolve the unified Coincident tool while preserving native record types."""
    geo, points, edges = _split_selection(data, selection)
    if not points and edges and all(geo.entities[h]['type'] in
            (s.SLVS_E_CIRCLE, s.SLVS_E_ARC_OF_CIRCLE) for h in edges):
        points = [geo.entities[h]['point'][0] for h in edges]
        edges = []
    if len(points) >= 2 and not edges:
        kind = s.SLVS_C_POINTS_COINCIDENT
        pairs = [(points[0], h) for h in points[1:]]
    elif (points and edges and (len(points) == 1 or len(edges) == 1)
          and all(geo.entities[h]['type'] == s.SLVS_E_LINE_SEGMENT for h in edges)):
        kind = s.SLVS_C_PT_ON_LINE
        pairs = [(p, line) for p in points for line in edges]
    else:
        raise ValueError(tr("Select points to join, a point and a line, or circles and arcs to make concentric."))
    return [(kind, prepare(data, kind, pair, wrkpl)) for pair in pairs]


def horizontal_vertical(data, selection, plane, kind=None):
    """Choose U or V independently for each line or consecutive point pair."""
    geo, points, lines = _split_selection(data, selection)
    if (any(geo.entities[h]['type'] != s.SLVS_E_LINE_SEGMENT for h in lines)
            or (not lines and len(points) < 2)):
        raise ValueError(tr("Select line segments or at least two points."))
    if kind not in (None, s.SLVS_C_HORIZONTAL, s.SLVS_C_VERTICAL):
        raise ValueError(tr("Choose Horizontal or Vertical."))
    _, u, v = geo.frame(plane)
    result = []
    # Sketcher gives selected segments precedence over point alignment.
    for operands in ([(h,) for h in lines] if lines else pairwise(points)):
        if all(geo.entities[h]['group'] == 1 for h in operands):
            raise ValueError(tr("Select editable sketch geometry."))
        direction = kind
        if direction is None:
            a, b = geo.entities[operands[0]]['point'][:2] if lines else operands
            delta = tuple(y - x for x, y in zip(geo.point(a), geo.point(b)))
            du, dv = (abs(sum(x*y for x, y in zip(delta, axis))) for axis in (u, v))
            if max(du, dv) < 1e-9:
                raise ValueError(tr("The selected direction has zero length in this projection"))
            direction = s.SLVS_C_HORIZONTAL if du > dv else s.SLVS_C_VERTICAL
        result.append((direction, prepare(data, direction, operands, plane)))
    return result


def prepare(data, kind, selection, wrkpl=0, valA=None, other=False, other2=False):
    """Prepare fields for Proxy.add_constraint. Same-type operands retain click order."""
    if kind not in s.OPERANDS:
        raise ValueError(tr('Unsupported libslvs constraint {0}', kind))
    entities = {e['h']: e for e in data['entities']}
    handles = list(selection)
    if any(h not in entities for h in handles):
        raise ValueError('An operand is no longer in this sketch')
    if kind == s.SLVS_C_PT_PT_DISTANCE and len(handles) == 1:
        e = entities[handles[0]]
        if e['type'] == s.SLVS_E_LINE_SEGMENT:
            handles = e['point'][:2]

    for spec in s.OPERANDS[kind]:
        if len(handles) != len(spec):
            continue
        remaining = list(handles)
        fields = {}
        for field, types in spec.items():
            handle = next((h for h in remaining if entities[h]['type'] in types), None)
            if handle is None:
                break
            fields[field] = handle
            remaining.remove(handle)
        else:
            break
    else:
        raise ValueError(tr('{0} requires {1}', label(kind), selection_hint(kind)))

    if kind in INTRINSIC:
        wrkpl = 0
    if kind in s.PLANAR and not wrkpl:
        raise ValueError(tr('{0} requires a workplane', label(kind)))
    if wrkpl and entities.get(wrkpl, {}).get('type') != s.SLVS_E_WORKPLANE:
        raise ValueError('Invalid projection workplane')
    if kind == s.SLVS_C_POINTS_COINCIDENT and not wrkpl:
        p, q = (entities[h] for h in handles)
        if p.get('wrkpl') and p['wrkpl'] == q.get('wrkpl'):
            wrkpl = p['wrkpl']  # Two UV equations suffice on their common plane.
    fields['wrkpl'] = wrkpl
    if kind in ENDPOINTS or kind in INVERTIBLE:
        fields['other'] = int(other)
    if kind == s.SLVS_C_CURVE_CURVE_TANGENT:
        fields['other2'] = int(other2)
    if dimension_type(kind):
        fields['valA'] = float(valA) if valA is not None else initial_value(data, kind, fields)
    return fields


def initial_value(data, kind, fields):
    """Measure an initial editor value with FreeCAD's geometry and vector API."""
    if not dimension_type(kind):
        return None
    from FreeCAD import Vector

    geo = index(data)
    plane = fields.get('wrkpl', 0)

    def point(h):
        return Vector(*geo.point(h))

    def normal(h):
        u, v = (Vector(*a) for a in geo.axes(h))
        return u.cross(v)

    def project(v):
        if not plane:
            return v
        n = normal(geo.entities[plane]['normal'])
        return v - n * v.dot(n)

    def direction(h):
        e = geo.entities[h]
        if e['type'] == s.SLVS_E_LINE_SEGMENT:
            # SolveSpace's positive direction is from point[1] to point[0].
            a, b = e['point'][:2]
            return point(a) - point(b)
        return normal(h)

    def length(h):
        if geo.entities[h]['type'] == s.SLVS_E_ARC_OF_CIRCLE:
            return geo.edge(h).Length
        return project(direction(h)).Length

    def unit(v):
        if v.Length < 1e-12:
            raise ValueError('The selected direction has zero length in this projection')
        return v / v.Length

    a, b = fields.get('entityA'), fields.get('entityB')
    if kind == s.SLVS_C_PT_PT_DISTANCE:
        return project(point(fields['ptB']) - point(fields['ptA'])).Length
    if kind == s.SLVS_C_PROJ_PT_DISTANCE:
        return (point(fields['ptB']) - point(fields['ptA'])).dot(unit(direction(a)))
    if kind == s.SLVS_C_PT_PLANE_DISTANCE:
        e = geo.entities[a]
        return (point(fields['ptA']) - point(e['point'][0])).dot(normal(e['normal']))
    if kind == s.SLVS_C_PT_LINE_DISTANCE:
        v = point(fields['ptA']) - point(geo.entities[a]['point'][0])
        d = unit(project(direction(a)))
        if plane:
            return v.dot(normal(geo.entities[plane]['normal']).cross(d))
        return v.distanceToLine(Vector(), d)
    if kind == s.SLVS_C_DIAMETER:
        return geo.edge(a).Curve.Radius * 2
    if kind == s.SLVS_C_ANGLE:
        d = unit(project(direction(a)))
        if fields.get('other'):
            d = -d
        return math.degrees(d.getAngle(unit(project(direction(b)))))
    if kind in (s.SLVS_C_ARC_LINE_LEN_RATIO, s.SLVS_C_ARC_LINE_DIFFERENCE):
        # The native record places the line in A but measures the arc first.
        a, b = b, a
    if kind in _RATIOS:
        denominator = length(b)
        if denominator < 1e-12:
            raise ValueError('Cannot measure a ratio against zero length')
        return length(a) / denominator
    if kind in _DIFFERENCES:
        return length(a) - length(b)
    raise ValueError(tr('No dimension for {0}', label(kind)))
