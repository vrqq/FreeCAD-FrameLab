"""Editing operations on serializable libslvs records.

All functions operate on a caller's working copy. The feature solves and commits
that copy atomically. A drawing item owns its private solver entities, including
its primary entity. Snapped points keep independent handles.
"""
from collections import defaultdict
from math import dist, hypot, isfinite

from . import shape, slvs as s

from .i18n import tr

_X, _Y, _Z = (1., 0., 0.), (0., 1., 0.), (0., 0., 1.)
_POINT = (s.SLVS_E_POINT_IN_3D, s.SLVS_E_POINT_IN_2D)
_OPERANDS = ('ptA', 'ptB', 'entityA', 'entityB', 'entityC', 'entityD', 'wrkpl')


def _append(data, namespace, **fields):
    handle = data['next'][namespace]
    if handle > 0xffffffff:
        raise OverflowError(tr('No more {0} handles', namespace))
    data['next'][namespace] += 1
    data[namespace].append(dict(h=handle, **fields))
    return handle


def _find(rows, h):
    for row in rows:
        if row['h'] == h:
            return row
    raise ValueError(tr('Unknown handle {0}', h))


def _entity(data, kind, group, wrkpl=0, values=(), **fields):
    if values:
        fields['param'] = [_append(data, 'params', group=group, val=float(x)) for x in values]
    return _append(data, 'entities', type=kind, group=group, wrkpl=wrkpl, **fields)


def _item(data, first, h, construction, external):
    data['items'].append(dict(h=h, construction=bool(construction), external=bool(external),
                              owned=[e['h'] for e in data['entities'][first:]]))
    return h


def _xyz(data, point, geo=None):
    if isinstance(point, int):
        return (geo or shape.index(data)).point(point)
    xyz = tuple(map(float, point))
    if len(xyz) != 3 or not all(map(isfinite, xyz)):
        raise ValueError('Expected three finite local coordinates')
    return xyz


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _unit(direction):
    length = hypot(*direction)
    if length <= 1e-12 or not isfinite(length):
        raise ValueError('Workplane needs two nonparallel directions')
    return tuple(x / length for x in direction)


def quaternion(u, v):
    """Orthonormalize the two input directions before calling libslvs."""
    u, v = _unit(tuple(u)), _unit(tuple(v))
    if len(u) != 3 or len(v) != 3:
        raise ValueError('Expected two 3D directions')
    projection = _dot(u, v)
    v = _unit(tuple(y - projection * x for x, y in zip(u, v)))
    return s.make_quaternion(u, v)


def empty():
    """Build the fixed origin, positive XYZ reference directions and principal planes."""
    data = dict(version=1, params=[], entities=[], constraints=[], items=[], aliases={},
                planes={}, axes={}, next=dict(params=1, entities=1, constraints=1))
    origin = data['origin'] = _entity(data, s.SLVS_E_POINT_IN_3D, 1, values=(0., 0., 0.))
    for name, direction in zip('XYZ', (_X, _Y, _Z)):
        tip = _entity(data, s.SLVS_E_POINT_IN_3D, 1, values=direction)
        # SolveSpace's VectorGetExprs uses point[0] minus point[1].
        data['axes'][name] = _entity(data, s.SLVS_E_LINE_SEGMENT, 1, point=[tip, origin])
    for name, u, v in (('XY', _X, _Y), ('XZ', _X, _Z), ('YZ', _Y, _Z)):
        normal = _entity(data, s.SLVS_E_NORMAL_IN_3D, 1, values=quaternion(u, v))
        data['planes'][name] = _entity(data, s.SLVS_E_WORKPLANE, 1, point=[origin], normal=normal)
    return data


def _line_direction(data, geo, h):
    line = geo.entities[h]
    if line['type'] != s.SLVS_E_LINE_SEGMENT:
        raise ValueError('Expected a line for the workplane direction')
    start, end = map(geo.point, line['point'])
    if h in data.get('axes', {}).values():
        # Principal axes are oriented for positive native projected distances.
        start, end = end, start
    return tuple(b - a for a, b in zip(start, end))


def _basis(data, geo, u, v):
    if v is not None:
        return tuple(_line_direction(data, geo, h) if isinstance(h, int) else tuple(h)
                     for h in (u, v))
    if not isinstance(u, int):
        raise ValueError('A single direction must refer to a normal, workplane or line')
    e = geo.entities[u]
    if e['type'] == s.SLVS_E_WORKPLANE:
        return geo.frame(u)[1:]
    if e['type'] in (s.SLVS_E_NORMAL_IN_2D, s.SLVS_E_NORMAL_IN_3D):
        return geo.axes(u)
    # A line normal fixes only Z. Seed U with the least parallel principal axis.
    return normal_axes(_line_direction(data, geo, u))


def normal_axes(direction):
    x, y, z = normal = _unit(direction)
    i, j, k = axis = min((_X, _Y, _Z), key=lambda a: abs(_dot(a, normal)))
    vertical = _unit((y*k - z*j, z*i - x*k, x*j - y*i))
    return _unit(tuple(a - _dot(axis, normal) * n for a, n in zip(axis, normal))), vertical


def drawing_frame(data, position, orientation, points=()):
    """Construct a temporary or persistent frame in sketch-local coordinates."""
    geo = shape.index(data)
    position = _xyz(data, position, geo)
    if len(points) not in (0, 1, 3):
        raise ValueError(tr("Select one origin point or three plane points."))
    if points:
        base = geo.point(points[0])
        position = tuple(a+b for a, b in zip(base, position))
    if len(points) == 3:
        u, v = (tuple(a-b for a, b in zip(geo.point(p), base)) for p in points[1:])
        q = quaternion(u, v)
        return position, s.quaternion_u(q), s.quaternion_v(q)
    if isinstance(orientation, str):
        if orientation not in data["planes"]:
            raise ValueError(tr("Choose XY, XZ, YZ or a normal vector."))
        return position, *geo.frame(data["planes"][orientation])[1:]
    return position, *normal_axes(orientation)


def add_workplane(data, origin, u, v=None, *, group=1, external=False, construction=True):
    """Keep fixed inputs associative and capture movable inputs as a frame snapshot.

    Supply two XYZ directions, two line handles, or one normal/plane/line handle.
    The last form treats a line as the normal. The origin may be XYZ or a point.
    """
    first = len(data['entities'])
    geo = shape.index(data)
    base = _xyz(data, origin, geo)
    axes = _basis(data, geo, u, v)
    q = quaternion(*axes)
    p = _entity(data, s.SLVS_E_POINT_IN_3D, group, values=base)
    n = _entity(data, s.SLVS_E_NORMAL_IN_3D, group, values=q)
    plane = _entity(data, s.SLVS_E_WORKPLANE, group, point=[p], normal=n)
    _item(data, first, plane, construction, external)

    def fixed(h):
        return isinstance(h, int) and geo.entities[h]['group'] == 1

    if fixed(origin) or fixed(u) or fixed(v):
        support = dict(origin=origin if fixed(origin) else base,
                       u=u if fixed(u) else axes[0], v=v if fixed(v) else axes[1])
        if fixed(u) and v is None:
            support['v'] = None
        data['items'][-1]['support'] = support
    return plane


def refresh_workplanes(data, item=None):
    """Resolve fixed supports in creation order, including interleaved projections."""
    changed = False
    for owner in data['items'] if item is None else (item,):
        support = owner.get('support')
        definition = owner.get("plane_inputs")
        if not support and not definition:
            continue
        geo = shape.index(data)
        plane = geo.entities[owner['h']]
        params = {p['h']: p for p in data['params']}
        if definition and definition["orientation"] == "Existing":
            base = definition["position"]
            if definition["points"]:
                origin = geo.point(definition["points"][0])
                base = tuple(a+b for a, b in zip(origin, base))
            if support:
                u, v = _basis(data, geo, support["u"], support["v"])
            else:
                u, v = geo.axes(plane["normal"])
        elif definition:
            base, u, v = drawing_frame(data, definition["position"], definition["orientation"],
                                       definition["points"])
        else:
            base = _xyz(data, support['origin'], geo)
            u, v = _basis(data, geo, support['u'], support['v'])
        for h, values in ((plane['point'][0], base), (plane['normal'], quaternion(u, v))):
            for ph, value in zip(geo.entities[h]['param'], values):
                changed |= abs(params[ph]['val'] - value) > 1e-9
                params[ph]['val'] = value
    return changed


def _coordinates(data, xyz, wrkpl, geo=None):
    xyz = _xyz(data, xyz, geo)
    if not wrkpl:
        return xyz
    origin, u, v = (geo or shape.index(data)).frame(wrkpl)
    delta = tuple(x - a for x, a in zip(xyz, origin))
    return _dot(delta, u), _dot(delta, v)


def _point(data, xyz, group, wrkpl, values=None):
    kind = s.SLVS_E_POINT_IN_2D if wrkpl else s.SLVS_E_POINT_IN_3D
    if values is None:
        values = _coordinates(data, xyz, wrkpl)
    h = _entity(data, kind, group, wrkpl, values)
    if isinstance(xyz, int) and group == 2:
        add_constraint(data, s.SLVS_C_POINTS_COINCIDENT, ptA=h, ptB=xyz, wrkpl=wrkpl)
    return h


def add_point(data, xyz, *, wrkpl=0, construction=False, external=False, group=2):
    first = len(data['entities'])
    return _item(data, first, _point(data, xyz, group, wrkpl), construction, external)


def add_line(data, start, end, *, wrkpl=0, construction=False, external=False, group=2):
    return add_polyline(data, (start, end), wrkpl=wrkpl, construction=construction,
                        external=external, group=group)[0]


def add_polyline(data, points, *, closed=False, wrkpl=0, construction=False,
                 external=False, group=2):
    points = list(points)
    if len(points) < (3 if closed else 2):
        raise ValueError('Too few points for polyline')
    # Resolve all incoming handles and plane coordinates once. Newly created
    # segment endpoints are independent handles with the same initial values.
    geo = shape.index(data) if wrkpl or any(isinstance(p, int) for p in points) else None
    values = [_coordinates(data, p, wrkpl, geo) for p in points]
    if closed:
        values.append(values[0])
    if any(dist(a, b) <= 1e-9 for a, b in zip(values, values[1:])):
        raise ValueError('Line endpoints must be distinct')
    lines = []
    for i in range(len(values) - 1):
        first = len(data['entities'])
        a = _point(data, points[i], group, wrkpl, values[i])
        if i == 0 and closed:
            points.append(a)
        b = _point(data, points[i + 1], group, wrkpl, values[i + 1])
        line = _entity(data, s.SLVS_E_LINE_SEGMENT, group, wrkpl, point=[a, b])
        lines.append(_item(data, first, line, construction, external))
        points[i + 1] = b
    return lines


def add_rectangle(data, start, end, *, wrkpl=0, frame=None, construction=False):
    """Use the drawing frame for initial orientation, and only bind UV geometry in plane mode."""
    if not wrkpl:
        a, b = _xyz(data, start), _xyz(data, end)
        u = _unit(frame[1]) if frame is not None else _X
        width = _dot(tuple(y-x for x, y in zip(a, b)), u)
        corner = tuple(x + width*i for x, i in zip(a, u))
        opposite = tuple(x - width*i for x, i in zip(b, u))
        if min(abs(width), dist(corner, b)) <= 1e-9:
            raise ValueError('Rectangle width and height must be nonzero')
        lines = add_polyline(data, [start, corner, end, opposite], closed=True, construction=construction)
        # Bisecting both diagonals gives a spatial parallelogram. One right
        # angle makes it rectangular without constraining its orientation.
        corners = [endpoints(data, line)[0] for line in lines]
        midpoint = _point(data, tuple((x+y)*.5 for x, y in zip(a, b)), 2, 0)
        owned = [midpoint]
        for i in range(2):
            diagonal = _entity(data, s.SLVS_E_LINE_SEGMENT, 2, point=corners[i::2])
            owned.append(diagonal)
            add_constraint(data, s.SLVS_C_AT_MIDPOINT, ptA=midpoint, entityA=diagonal)
        data.setdefault("dimension_axes", {})[str(midpoint)] = dict(
            mode="rectangle", plane=0, owned=owned, refs=corners)
        add_constraint(data, s.SLVS_C_PERPENDICULAR, entityA=lines[0], entityB=lines[1])
        return lines
    origin, u, v = shape.frame(data, wrkpl)
    a, b = _coordinates(data, start, wrkpl)
    c, d = _coordinates(data, end, wrkpl)
    if min(abs(a - c), abs(b - d)) <= 1e-9:
        raise ValueError('Rectangle width and height must be nonzero')

    def corner(x, y):
        return tuple(o + x * i + y * j for o, i, j in zip(origin, u, v))

    lines = add_polyline(data, [start, corner(c, b), end, corner(a, d)],
                         closed=True, wrkpl=wrkpl, construction=construction)
    for i, h in enumerate(lines):
        kind = s.SLVS_C_VERTICAL if i % 2 else s.SLVS_C_HORIZONTAL
        add_constraint(data, kind, wrkpl=wrkpl, entityA=h)
    return lines


def add_intersection(data, first, second, *, construction=False):
    """Create a point at a unique segment intersection, using OCC and native constraints."""
    geo = shape.index(data)
    a, b = (_find(data["entities"], h) for h in (first, second))
    if first == second or any(e["type"] != s.SLVS_E_LINE_SEGMENT for e in (a, b)):
        raise ValueError("Choose two distinct line segments")
    edge, other = geo.edge(first), geo.edge(second)
    hits = edge.section(other).Vertexes
    if len(hits) != 1 or edge.common(other).Edges:
        raise ValueError("The two line segments must have one spatial intersection")
    plane = a["wrkpl"] if a["wrkpl"] == b["wrkpl"] else 0
    h = add_point(data, tuple(hits[0].Point), wrkpl=plane, construction=construction)
    for line in (first, second):
        add_constraint(data, s.SLVS_C_PT_ON_LINE, ptA=h, entityA=line, wrkpl=plane)
    return h


def split_line(data, line, point):
    """Split at an existing point. The first half keeps the original line handle."""
    import Part

    item = _find(data['items'], line)
    e = _find(data['entities'], line)
    if item["external"] or e["type"] != s.SLVS_E_LINE_SEGMENT:
        raise ValueError("Select an editable line followed by a point on the line")
    geo = shape.index(data)
    xyz = geo.point(point)
    start, end = e["point"]
    tol = Part.Precision.confusion()
    if (min(dist(xyz, geo.point(h)) for h in (start, end)) <= tol
            or geo.edge(line).distToShape(Part.Vertex(*xyz))[0] > tol):
        raise ValueError("Split point must be in the interior of the segment")
    plane = e["wrkpl"]
    if plane and geo.entities[point]["wrkpl"] != plane:
        raise ValueError("Choose a point bound to the same workplane")
    # A point-on-this-line relation at the split is replaced by endpoint
    # coincidence. Keep endpoint dimensions and reject ambiguous edge edits.
    replaced = []
    for c in data["constraints"]:
        if line not in (c.get(k) for k in ("entityA", "entityB", "entityC", "entityD")):
            continue
        if (c["type"] == s.SLVS_C_PT_ON_LINE and c["ptA"] == point
                and c["wrkpl"] == plane):
            replaced.append(c["h"])
        else:
            raise ValueError(tr('Remove constraint {0} on the whole line before splitting', c['h']))
    data["constraints"] = [c for c in data["constraints"] if c["h"] not in replaced]
    for h in replaced:
        data.get("offsets", {}).pop(str(h), None)
    a = _point(data, point, 2, plane)
    b = _point(data, point, 2, plane)
    e["point"] = [start, a]
    item["owned"].remove(end)
    item["owned"].append(a)
    h = _entity(data, s.SLVS_E_LINE_SEGMENT, 2, plane, point=[b, end])
    data["items"].append(dict(h=h, construction=item["construction"],
                              external=False, owned=[b, end, h]))
    return h


def add_circle(data, center, radius, *, wrkpl=0, construction=False, external=False,
               group=2, u=_X, v=_Y):
    if not isfinite(radius) or radius <= 0:
        raise ValueError('Circle radius must be positive')
    first = len(data['entities'])
    p = _point(data, center, group, wrkpl)
    if wrkpl:
        normal = _entity(data, s.SLVS_E_NORMAL_IN_2D, group, wrkpl)
    else:
        normal = _entity(data, s.SLVS_E_NORMAL_IN_3D, group, values=quaternion(u, v))
    distance = _entity(data, s.SLVS_E_DISTANCE, group, wrkpl, [radius])
    circle = _entity(data, s.SLVS_E_CIRCLE, group, wrkpl, point=[p], normal=normal,
                     distance=distance)
    return _item(data, first, circle, construction, external)


def add_arc(data, center, start, end, *, wrkpl, construction=False, external=False, group=2):
    if not wrkpl:
        raise ValueError('Arc requires a workplane')
    first = len(data['entities'])
    points = [_point(data, p, group, wrkpl) for p in (center, start, end)]
    normal = _entity(data, s.SLVS_E_NORMAL_IN_2D, group, wrkpl)
    arc = _entity(data, s.SLVS_E_ARC_OF_CIRCLE, group, wrkpl, point=points, normal=normal)
    return _item(data, first, arc, construction, external)


def add_cubic(data, points, *, wrkpl=0, construction=False, external=False, group=2):
    points = list(points)
    if len(points) != 4:
        raise ValueError('Cubic Bézier requires four points')
    first = len(data['entities'])
    handles = [_point(data, p, group, wrkpl) for p in points]
    cubic = _entity(data, s.SLVS_E_CUBIC, group, wrkpl, point=handles)
    return _item(data, first, cubic, construction, external)


def endpoints(data, h):
    entity = _find(data['entities'], h)
    indices = {s.SLVS_E_LINE_SEGMENT: (0, 1), s.SLVS_E_CUBIC: (0, 3),
               s.SLVS_E_ARC_OF_CIRCLE: (1, 2)}.get(entity['type'])
    if not indices:
        raise ValueError(tr('Entity {0} has no endpoints', h))
    return tuple(entity['point'][i] for i in indices)


def move_point(data, h, xyz):
    """Update the initial guess and return the native preferred-drag handles."""
    point = _find(data['entities'], h)
    if point['type'] not in _POINT or point['group'] != 2:
        raise ValueError(tr('Entity {0} is not an editable point', h))
    values = _coordinates(data, xyz, point['wrkpl'])
    params = {p['h']: p for p in data['params']}
    for ph, value in zip(point['param'], values):
        params[ph]['val'] = value
    return tuple(point['param'])


def edit_geometry(data, points, *, normals=None, radii=None):
    """Set point, circle orientation and radius guesses in one solver pass."""
    geo = shape.index(data)
    params = {p["h"]: p for p in data["params"]}
    dragged = []

    def assign(h, kinds, values):
        entity = geo.entities[h]
        if entity["group"] != 2 or entity["type"] not in kinds:
            raise ValueError(tr("Select editable points or curves."))
        for ph, value in zip(entity["param"], values, strict=True):
            params[ph]["val"] = value
            dragged.append(ph)

    for h, xyz in points.items():
        plane = geo.entities[h]["wrkpl"]
        values = _coordinates(data, xyz, plane, geo)
        if plane:
            origin, u, v = geo.frame(plane)
            projected = tuple(o + values[0]*a + values[1]*b for o, a, b in zip(origin, u, v))
            if dist(projected, xyz) > 1e-7:
                raise ValueError(tr("Keep workplane points on their plane."))
        assign(h, _POINT, values)
    # A rigid transform of a spatial rectangle also moves the private
    # midpoint. Starting it at the old location biases the solved translation.
    for key, info in data.get("dimension_axes", {}).items():
        if info["mode"] == "rectangle" and all(h in points for h in info["refs"]):
            center = tuple(sum(coords)/4 for coords in zip(*(points[h] for h in info["refs"])))
            assign(int(key), _POINT, center)
    for h, axes in (normals or {}).items():
        assign(h, (s.SLVS_E_NORMAL_IN_3D,), quaternion(*axes))
    for h, radius in (radii or {}).items():
        if not isfinite(radius) or radius <= 0:
            raise ValueError("Circle radius must be positive")
        assign(h, (s.SLVS_E_DISTANCE,), (radius,))
    return tuple(dragged)


def resize_circle(data, h, radius, point=0):
    """Set the radius guess and optionally attach an existing point to the rim."""
    circle = _find(data["entities"], h)
    if circle["type"] != s.SLVS_E_CIRCLE or circle["group"] != 2:
        raise ValueError(tr("Select an editable circle."))
    if any(c["type"] == s.SLVS_C_DIAMETER and c["entityA"] == h for c in data["constraints"]):
        raise ValueError(tr("Edit the driving radius or diameter constraint."))
    if point:
        geo = shape.index(data)
        center = geo.point(circle["point"][0])
        delta = tuple(x-y for x, y in zip(geo.point(point), center))
        radius = hypot(*(_dot(delta, axis) for axis in geo.axes(circle["normal"])))
    if radius <= 1e-7 or not isfinite(radius):
        raise ValueError("Circle radius must be positive")
    if point and not any(c["type"] == s.SLVS_C_PT_ON_CIRCLE and c["entityA"] == h
                         and c["ptA"] == point for c in data["constraints"]):
        add_constraint(data, s.SLVS_C_PT_ON_CIRCLE, ptA=point, entityA=h)
    return edit_geometry(data, {}, radii={circle["distance"]: radius})


def move_line(data, h, delta):
    """Translate both endpoint guesses before a single constrained solve."""
    geo = shape.index(data)
    line = geo.entities[h]
    if line['type'] != s.SLVS_E_LINE_SEGMENT or line['group'] != 2:
        raise ValueError(tr('Select an editable line.'))
    dx, dy, dz = delta
    dragged = []
    for point in line['point'][:2]:
        x, y, z = geo.point(point)
        dragged.extend(move_point(data, point, (x + dx, y + dy, z + dz)))
    return tuple(dragged)


def snap_to_line(data, point, line, *, wrkpl=0):
    """Prefer the picked location while libslvs initializes the line parameter."""
    geo = shape.index(data)
    target = geo.entities[line]
    if target["type"] != s.SLVS_E_LINE_SEGMENT:
        raise ValueError("Expected a line segment")
    points = (point, *target["point"][:2])
    dragged = tuple(p for h in points if geo.entities[h]["group"] == 2
                    for p in geo.entities[h]["param"])
    constraint = add_constraint(data, s.SLVS_C_PT_ON_LINE, ptA=point, entityA=line, wrkpl=wrkpl)
    return constraint, dragged


def set_construction(data, h, construction=True):
    item = _find(data['items'], h)
    if item['external'] or _find(data['entities'], h)['type'] == s.SLVS_E_WORKPLANE:
        raise ValueError('Reference geometry cannot change construction mode')
    item['construction'] = bool(construction)
    return h


def add_constraint(data, kind, *, group=2, wrkpl=0, **fields):
    return _append(data, 'constraints', type=kind, group=group, wrkpl=wrkpl, **fields)


def edit_constraint(data, h, **fields):
    if fields.keys() - set(_OPERANDS) - {'valA', 'other', 'other2'}:
        raise ValueError('Unknown or immutable constraint field')
    _find(data['constraints'], h).update(fields)
    return h


def _components(edges):
    """Label connected record handles, independently of coordinates."""
    neighbors = defaultdict(set)
    for a, b in edges:
        neighbors[a].add(b)
        neighbors[b].add(a)
    labels = {}
    for seed in neighbors:
        if seed in labels:
            continue
        todo = [seed]
        while todo:
            h = todo.pop()
            if h not in labels:
                labels[h] = seed
                todo.extend(neighbors[h])
    return labels


def seed_groups(data):
    """Find which input records can invalidate a saved numerical starting guess.

    Fixed references contribute to the snapshot of each dependent group.
    Sharing the fixed origin or a principal plane does not couple two edits.
    These groups are for change detection only. The entire system is solved once.
    """
    entities = {e["h"]: e for e in data["entities"]}
    editable = {h for h, e in entities.items() if e["group"] == 2}

    def dependencies(e):
        return {h for h in (*e.get("point", ()), e.get("normal"),
                            e.get("distance"), e.get("wrkpl")) if h}

    links = [(h, other) for h in editable for other in dependencies(entities[h]) & editable]
    inputs = []
    for c in data["constraints"]:
        refs = {c[k] for k in _OPERANDS if c.get(k)}
        variable = sorted(refs & editable)
        if variable:
            links.extend(zip(variable, variable[1:]))
            inputs.append((variable[0], refs, c))
    labels = _components(links)
    members, constraints = defaultdict(set), defaultdict(list)
    for h in editable:
        members[labels.get(h, h)].add(h)
    for h, refs, c in inputs:
        group = labels.get(h, h)
        members[group].update(refs)
        constraints[group].append(c)
    for group, ids in members.items():
        pending = list(ids)
        while pending:
            h = pending.pop()
            if h not in entities:
                raise ValueError(tr('Unknown entity handle {0}', h))
            for other in dependencies(entities[h]) - ids:
                ids.add(other)
                pending.append(other)
        yield [entities[h] for h in sorted(ids)], constraints[group]


def _published_points(data, entities):
    for item in data['items']:
        h = item['h']
        if item['construction'] or item['external']:
            continue
        kind = entities[h]['type']
        if kind in _POINT:
            yield h
        elif kind in (s.SLVS_E_LINE_SEGMENT, s.SLVS_E_CUBIC, s.SLVS_E_ARC_OF_CIRCLE):
            points = entities[h]['point']
            yield points[1] if kind == s.SLVS_E_ARC_OF_CIRCLE else points[0]
            yield points[-1]


def _repair_coincidence(data, entities, before, removed):
    # A spatial coincidence implies projected coincidence on every plane.
    # The converse holds only for two UV points bound to that same plane.
    edges = defaultdict(list)
    for c in before:
        if c['type'] != s.SLVS_C_POINTS_COINCIDENT or c['wrkpl'] in removed:
            continue
        a, b, w = c['ptA'], c['ptB'], c['wrkpl']
        if w and entities[a]['wrkpl'] == entities[b]['wrkpl'] == w:
            w = 0
        edges[w].append((a, b))

    aliases = {}
    visible = set(_published_points(data, entities))
    for w in [0] + sorted(set(edges) - {0}):
        links = edges[0] + edges[w] if w else edges[0]
        labels = _components(links)
        touched = {labels[h] for h in removed if h in labels}
        if not touched:
            continue
        # Join only components separated by deletion. A pre-existing path
        # already preserves the relationship and needs no redundant equation.
        live = _components((a, b) for a, b in links if a not in removed and b not in removed)
        survivors = defaultdict(dict)
        for h in sorted(labels):
            if h not in removed and labels[h] in touched:
                survivors[labels[h]].setdefault(live.get(h, h), h)
        for representatives in survivors.values():
            points = list(representatives.values())
            for a, b in zip(points, points[1:]):
                if entities[a]['group'] == entities[b]['group'] == 1:
                    continue
                plane = w
                if not plane and entities[a]['wrkpl'] == entities[b]['wrkpl']:
                    plane = entities[a]['wrkpl']
                add_constraint(data, s.SLVS_C_POINTS_COINCIDENT, ptA=a, ptB=b, wrkpl=plane)
                if not w:
                    edges[0].append((a, b))
        if not w:
            targets = {}
            for h in sorted(visible.intersection(labels)):
                targets.setdefault(labels[h], h)
            aliases = {str(h): targets[labels[h]] for h in removed
                       if h in labels and labels[h] in targets}

    # Keep a direct link to the live target after any number of deletions.
    for key, h in data['aliases'].items():
        if h not in removed:
            aliases[key] = h
        elif str(h) in aliases:
            aliases[key] = aliases[str(h)]
    data['aliases'] = aliases


def delete(data, handles=(), constraints=()):
    """Delete complete drawing items, their private records and lost constraints."""
    selected = {handles} if isinstance(handles, int) else set(handles)
    omitted = {constraints} if isinstance(constraints, int) else set(constraints)
    if not omitted.issubset(c['h'] for c in data['constraints']):
        raise ValueError('Cannot delete an unknown constraint')
    removed = set()
    for item in data['items']:
        if selected.intersection(item['owned']):
            removed.update(item['owned'])
    if selected - removed:
        raise ValueError('Cannot delete a principal reference or an unknown entity')
    from . import dimensions
    omitted, helpers = dimensions.prune(data, selected, omitted)
    for item in data['items']:
        support = {h for h in item.get('support', {}).values() if isinstance(h, int)}
        support.update(item.get("plane_inputs", {}).get("points", ()))
        if item['h'] not in removed and removed.intersection(support | {item.get('project')}):
            raise ValueError(tr('Cannot delete a reference used by item {0}', item['h']))

    entities = {e['h']: e for e in data['entities']}
    survivors = [e for h, e in entities.items() if h not in removed]
    for e in survivors:
        refs = (*e.get('point', ()), e['wrkpl'], e.get('normal'), e.get('distance'))
        if not removed.isdisjoint(refs):
            raise ValueError(tr('Cannot delete a reference used by entity {0}', e['h']))

    before = [c for c in data['constraints'] if c['h'] not in omitted]
    data['constraints'] = [c for c in before if all(c.get(k) not in removed for k in _OPERANDS)]
    if removed:
        data['items'] = [item for item in data['items'] if item['h'] not in removed]
        data['entities'] = survivors
        used = {p for e in survivors for p in e.get('param', ())}
        data['params'] = [p for p in data['params'] if p['h'] in used]
        _repair_coincidence(data, entities, before, removed)
    return sorted(removed | helpers)
