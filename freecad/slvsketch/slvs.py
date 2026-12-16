"""Checked, headless binding to the explicit libslvs C API.

Use only the bind-time record schema from include/slvs.h.  The lock covers all
calls into the library, which keeps shared sketch and numerical solver state.
"""
from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
import math
import threading

from .i18n import tr
from . import preferences

SLVS_FREE_IN_3D = 0
SLVS_E_POINT_IN_3D = 50000
SLVS_E_POINT_IN_2D = 50001
SLVS_E_NORMAL_IN_3D = 60000
SLVS_E_NORMAL_IN_2D = 60001
SLVS_E_DISTANCE = 70000
SLVS_E_WORKPLANE = 80000
SLVS_E_LINE_SEGMENT = 80001
SLVS_E_CUBIC = 80002
SLVS_E_CIRCLE = 80003
SLVS_E_ARC_OF_CIRCLE = 80004
SLVS_C_POINTS_COINCIDENT = 100000
SLVS_C_PT_PT_DISTANCE = 100001
SLVS_C_PT_PLANE_DISTANCE = 100002
SLVS_C_PT_LINE_DISTANCE = 100003
SLVS_C_PT_FACE_DISTANCE = 100004
SLVS_C_PT_IN_PLANE = 100005
SLVS_C_PT_ON_LINE = 100006
SLVS_C_PT_ON_FACE = 100007
SLVS_C_EQUAL_LENGTH_LINES = 100008
SLVS_C_LENGTH_RATIO = 100009
SLVS_C_EQ_LEN_PT_LINE_D = 100010
SLVS_C_EQ_PT_LN_DISTANCES = 100011
SLVS_C_EQUAL_ANGLE = 100012
SLVS_C_EQUAL_LINE_ARC_LEN = 100013
SLVS_C_SYMMETRIC = 100014
SLVS_C_SYMMETRIC_HORIZ = 100015
SLVS_C_SYMMETRIC_VERT = 100016
SLVS_C_SYMMETRIC_LINE = 100017
SLVS_C_AT_MIDPOINT = 100018
SLVS_C_HORIZONTAL = 100019
SLVS_C_VERTICAL = 100020
SLVS_C_DIAMETER = 100021
SLVS_C_PT_ON_CIRCLE = 100022
SLVS_C_SAME_ORIENTATION = 100023
SLVS_C_ANGLE = 100024
SLVS_C_PARALLEL = 100025
SLVS_C_PERPENDICULAR = 100026
SLVS_C_ARC_LINE_TANGENT = 100027
SLVS_C_CUBIC_LINE_TANGENT = 100028
SLVS_C_EQUAL_RADIUS = 100029
SLVS_C_PROJ_PT_DISTANCE = 100030
SLVS_C_WHERE_DRAGGED = 100031
SLVS_C_CURVE_CURVE_TANGENT = 100032
SLVS_C_LENGTH_DIFFERENCE = 100033
SLVS_C_ARC_ARC_LEN_RATIO = 100034
SLVS_C_ARC_LINE_LEN_RATIO = 100035
SLVS_C_ARC_ARC_DIFFERENCE = 100036
SLVS_C_ARC_LINE_DIFFERENCE = 100037
SLVS_C_CIRCLE_LINE_TANGENT = 100038
SLVS_RESULT_OKAY = 0
SLVS_RESULT_INCONSISTENT = 1
SLVS_RESULT_DIDNT_CONVERGE = 2
SLVS_RESULT_TOO_MANY_UNKNOWNS = 3
SLVS_RESULT_REDUNDANT_OKAY = 4


_POINT = (SLVS_E_POINT_IN_3D, SLVS_E_POINT_IN_2D)
_NORMAL = (SLVS_E_NORMAL_IN_3D, SLVS_E_NORMAL_IN_2D)
_LINE = (SLVS_E_LINE_SEGMENT,)
_PLANE = (SLVS_E_WORKPLANE,)
_VECTOR = _LINE + _NORMAL
_ARC = (SLVS_E_ARC_OF_CIRCLE,)
_ROUND = (SLVS_E_CIRCLE,) + _ARC
_CURVE = _ARC + (SLVS_E_CUBIC,)

# Each alternative names all required nonzero operands, in selection order.
# Both the GUI and the native-call guard consume this one table.
OPERANDS = {
    SLVS_C_POINTS_COINCIDENT: (dict(ptA=_POINT, ptB=_POINT),),
    SLVS_C_PT_PT_DISTANCE: (dict(ptA=_POINT, ptB=_POINT),),
    SLVS_C_PT_PLANE_DISTANCE: (dict(ptA=_POINT, entityA=_PLANE),),
    SLVS_C_PT_LINE_DISTANCE: (dict(ptA=_POINT, entityA=_LINE),),
    SLVS_C_PT_IN_PLANE: (dict(ptA=_POINT, entityA=_PLANE),),
    SLVS_C_PT_ON_LINE: (dict(ptA=_POINT, entityA=_LINE),),
    SLVS_C_EQUAL_LENGTH_LINES: (dict(entityA=_LINE, entityB=_LINE),),
    SLVS_C_LENGTH_RATIO: (dict(entityA=_LINE, entityB=_LINE),),
    SLVS_C_EQ_LEN_PT_LINE_D: (dict(entityA=_LINE, ptA=_POINT, entityB=_LINE),),
    SLVS_C_EQ_PT_LN_DISTANCES: (dict(ptA=_POINT, entityA=_LINE, ptB=_POINT, entityB=_LINE),),
    SLVS_C_EQUAL_ANGLE: (dict(entityA=_VECTOR, entityB=_VECTOR, entityC=_VECTOR, entityD=_VECTOR),),
    SLVS_C_EQUAL_LINE_ARC_LEN: (dict(entityA=_LINE, entityB=_ARC),),
    SLVS_C_SYMMETRIC: (dict(ptA=_POINT, ptB=_POINT, entityA=_PLANE),),
    SLVS_C_SYMMETRIC_HORIZ: (dict(ptA=_POINT, ptB=_POINT),),
    SLVS_C_SYMMETRIC_VERT: (dict(ptA=_POINT, ptB=_POINT),),
    SLVS_C_SYMMETRIC_LINE: (dict(ptA=_POINT, ptB=_POINT, entityA=_LINE),),
    SLVS_C_AT_MIDPOINT: (dict(ptA=_POINT, entityA=_LINE), dict(entityA=_LINE, entityB=_PLANE)),
    SLVS_C_HORIZONTAL: (dict(entityA=_LINE), dict(ptA=_POINT, ptB=_POINT)),
    SLVS_C_VERTICAL: (dict(entityA=_LINE), dict(ptA=_POINT, ptB=_POINT)),
    SLVS_C_DIAMETER: (dict(entityA=_ROUND),),
    SLVS_C_PT_ON_CIRCLE: (dict(ptA=_POINT, entityA=_ROUND),),
    SLVS_C_SAME_ORIENTATION: (dict(entityA=_NORMAL, entityB=_NORMAL),),
    SLVS_C_ANGLE: (dict(entityA=_VECTOR, entityB=_VECTOR),),
    SLVS_C_PARALLEL: (dict(entityA=_VECTOR, entityB=_VECTOR),),
    SLVS_C_PERPENDICULAR: (dict(entityA=_VECTOR, entityB=_VECTOR),),
    SLVS_C_ARC_LINE_TANGENT: (dict(entityA=_ARC, entityB=_LINE),),
    SLVS_C_CUBIC_LINE_TANGENT: (dict(entityA=(SLVS_E_CUBIC,), entityB=_LINE),),
    SLVS_C_EQUAL_RADIUS: (dict(entityA=_ROUND, entityB=_ROUND),),
    SLVS_C_PROJ_PT_DISTANCE: (dict(ptA=_POINT, ptB=_POINT, entityA=_VECTOR),),
    SLVS_C_WHERE_DRAGGED: (dict(ptA=_POINT),),
    SLVS_C_CURVE_CURVE_TANGENT: (dict(entityA=_CURVE, entityB=_CURVE),),
    SLVS_C_LENGTH_DIFFERENCE: (dict(entityA=_LINE, entityB=_LINE),),
    SLVS_C_ARC_ARC_LEN_RATIO: (dict(entityA=_ARC, entityB=_ARC),),
    SLVS_C_ARC_LINE_LEN_RATIO: (dict(entityA=_LINE, entityB=_ARC),),
    SLVS_C_ARC_ARC_DIFFERENCE: (dict(entityA=_ARC, entityB=_ARC),),
    SLVS_C_ARC_LINE_DIFFERENCE: (dict(entityA=_LINE, entityB=_ARC),),
    SLVS_C_CIRCLE_LINE_TANGENT: (dict(entityA=(SLVS_E_CIRCLE,), entityB=_LINE),),
}

PLANAR = frozenset((
    SLVS_C_HORIZONTAL, SLVS_C_VERTICAL, SLVS_C_SYMMETRIC_HORIZ, SLVS_C_SYMMETRIC_VERT,
    SLVS_C_SYMMETRIC_LINE, SLVS_C_ARC_LINE_TANGENT, SLVS_C_CURVE_CURVE_TANGENT,
    SLVS_C_CIRCLE_LINE_TANGENT,
))

_U = ct.c_uint32
_I = ct.c_int
_D = ct.c_double
_P = ct.POINTER


class Slvs_Param(ct.Structure):
    _fields_ = [('h', _U), ('group', _U), ('val', _D)]


class Slvs_Entity(ct.Structure):
    _fields_ = [
        ('h', _U), ('group', _U), ('type', _I), ('wrkpl', _U),
        ('point', _U * 4), ('normal', _U), ('distance', _U), ('param', _U * 4),
    ]


class Slvs_Constraint(ct.Structure):
    _fields_ = [
        ('h', _U), ('group', _U), ('type', _I), ('wrkpl', _U), ('valA', _D),
        ('ptA', _U), ('ptB', _U), ('entityA', _U), ('entityB', _U),
        ('entityC', _U), ('entityD', _U), ('other', _I), ('other2', _I),
    ]


class Slvs_System(ct.Structure):
    _fields_ = [
        ('param', _P(Slvs_Param)), ('params', _I),
        ('entity', _P(Slvs_Entity)), ('entities', _I),
        ('constraint', _P(Slvs_Constraint)), ('constraints', _I),
        ('dragged', _P(_U)), ('ndragged', _I), ('calculateFaileds', _I),
        ('failed', _P(_U)), ('faileds', _I), ('dof', _I), ('result', _I),
    ]


@dataclass(frozen=True)
class SolveResult:
    result: int
    dof: int
    failed: tuple[int, ...]
    values: dict[int, float]


_LOCK = threading.RLock()
_library = None


def _load(path):
    try:
        lib = ct.CDLL(str(path))
        lib.Slvs_Solve.argtypes = [_P(Slvs_System), _U]
        lib.Slvs_Solve.restype = None
        lib.Slvs_MakeQuaternion.argtypes = [_D] * 6 + [_P(_D)] * 4
        lib.Slvs_MakeQuaternion.restype = None
        for axis in 'UVN':
            fn = getattr(lib, 'Slvs_Quaternion' + axis)
            fn.argtypes = [_D] * 4 + [_P(_D)] * 3
            fn.restype = None
    except (OSError, AttributeError) as exc:
        raise RuntimeError(
            tr('Cannot load {0}. Set SLVS_LIBRARY to the matching libslvs binary. {1}', path, exc)
        ) from exc
    from .native import verify
    verify(lib, Slvs_Param, Slvs_Entity, Slvs_Constraint, Slvs_System)
    return lib


def library():
    """Load once. Preference changes replace this binding under the solver lock."""
    global _library
    with _LOCK:
        if _library is None:
            _library = _load(preferences.library_path())
        return _library


def set_library_path(setting):
    """Install a validated candidate atomically. An empty string restores automatic selection."""
    global _library
    setting = str(setting).strip()
    path = preferences.library_path(setting)
    if not path.is_absolute() or not path.is_file():
        raise ValueError(tr("Choose an existing libslvs library using an absolute path."))
    with _LOCK:
        candidate = _load(path)
        prefs = preferences.parameters()
        if setting:
            prefs.SetString("LibraryPath", str(path))
        else:
            prefs.RemString("LibraryPath")
        _library = candidate


def _finite(value):
    value = float(value)
    if not math.isfinite(value):
        raise ValueError('libslvs requires finite numeric values')
    return value


def _unit(values, size):
    values = tuple(map(_finite, values))
    if len(values) != size or not math.isclose(math.hypot(*values), 1., abs_tol=1e-7):
        raise ValueError(tr('Expected a unit vector with {0} components', size))
    return values


def _quaternion_call(fn, args, count):
    result = [_D() for _ in range(count)]
    with _LOCK:
        getattr(library(), fn)(*args, *(ct.byref(x) for x in result))
    return tuple(x.value for x in result)


def make_quaternion(u, v):
    """Return (w, x, y, z) for orthonormal basis vectors U and V."""
    u, v = _unit(u, 3), _unit(v, 3)
    if abs(sum(x*y for x, y in zip(u, v))) > 1e-7:
        raise ValueError('Expected orthogonal U and V directions')
    return _quaternion_call('Slvs_MakeQuaternion', u + v, 4)


def quaternion_u(q):
    return _quaternion_call('Slvs_QuaternionU', _unit(q, 4), 3)


def quaternion_v(q):
    return _quaternion_call('Slvs_QuaternionV', _unit(q, 4), 3)


def quaternion_n(q):
    return _quaternion_call('Slvs_QuaternionN', _unit(q, 4), 3)


def _handle(value, *, optional=False):
    # ctypes silently truncates oversized values, potentially aliasing another record.
    if (not isinstance(value, int) or isinstance(value, bool)
            or value < (0 if optional else 1) or value > 0xffffffff):
        raise ValueError(tr('Invalid libslvs handle {0!r}', value))
    return value


def _pack(cls, records):
    """Make a private, zero-initialized buffer and reject malformed fields."""
    items = (cls * len(records))()
    fields = dict(cls._fields_)
    seen = set()
    for item, record in zip(items, records):
        for key, value in record.items():
            kind = fields.get(key)
            if kind is None:
                raise ValueError(tr('Unknown {0} field {1!r}', cls.__name__, key))
            if key in ('point', 'param'):
                if len(value) > 4:
                    raise ValueError(tr('Too many handles in {0}', key))
                value = kind(*(_handle(h, optional=True) for h in value))
            elif key in ('other', 'other2'):
                if value not in (0, 1):
                    raise ValueError(tr('{0} must be a boolean flag', key))
                value = int(value)
            elif kind is _D:
                value = _finite(value)
            elif key == 'type':
                if not isinstance(value, int) or not 0 < value <= 0x7fffffff:
                    raise ValueError(tr('Invalid type {0!r}', value))
            else:
                value = _handle(value, optional=key not in ('h', 'group'))
            setattr(item, key, value)
        if not item.h or not item.group or item.h in seen:
            raise ValueError(tr('Invalid or duplicate {0} handle/group {1}/{2}', cls.__name__, item.h, item.group))
        seen.add(item.h)
    return items


# Number of parameter and point handles consumed by each native entity.
_LAYOUT = {
    SLVS_E_POINT_IN_3D: (3, 0), SLVS_E_POINT_IN_2D: (2, 0),
    SLVS_E_NORMAL_IN_3D: (4, 0), SLVS_E_NORMAL_IN_2D: (0, 0),
    SLVS_E_DISTANCE: (1, 0), SLVS_E_WORKPLANE: (0, 1),
    SLVS_E_LINE_SEGMENT: (0, 2), SLVS_E_CUBIC: (0, 4),
    SLVS_E_CIRCLE: (0, 1), SLVS_E_ARC_OF_CIRCLE: (0, 3),
}
_CONSTRAINT_REFS = ('ptA', 'ptB', 'entityA', 'entityB', 'entityC', 'entityD')


def _validate_entities(params, entities):
    def kind(h):
        return entities[h].type if h in entities else None

    for e in entities.values():
        if e.type not in _LAYOUT:
            raise ValueError(tr('Unsupported libslvs entity type {0}', e.type))
        n, k = _LAYOUT[e.type]
        if any(h not in params for h in e.param[:n]) or any(e.param[n:]):
            raise ValueError(tr('Entity {0} has invalid parameter handles', e.h))
        if any(kind(h) not in _POINT for h in e.point[:k]) or any(e.point[k:]):
            raise ValueError(tr('Entity {0} has invalid point handles', e.h))
        if e.wrkpl and kind(e.wrkpl) != SLVS_E_WORKPLANE:
            raise ValueError(tr('Entity {0} references invalid workplane {1}', e.h, e.wrkpl))
        if e.type in (SLVS_E_POINT_IN_2D, SLVS_E_NORMAL_IN_2D, SLVS_E_ARC_OF_CIRCLE) and not e.wrkpl:
            raise ValueError(tr('Entity {0} requires a workplane', e.h))
        if e.type in (SLVS_E_POINT_IN_3D, SLVS_E_NORMAL_IN_3D) and e.wrkpl:
            raise ValueError(tr('3D point or normal {0} must have wrkpl=0', e.h))
        if e.type in (*_ROUND, SLVS_E_WORKPLANE):
            if kind(e.normal) not in _NORMAL:
                raise ValueError(tr('Entity {0} requires a valid normal', e.h))
        elif e.normal:
            raise ValueError(tr('Unexpected normal on entity {0}', e.h))
        if e.type == SLVS_E_CIRCLE:
            if kind(e.distance) != SLVS_E_DISTANCE:
                raise ValueError(tr('Circle {0} requires a distance entity', e.h))
        elif e.distance:
            raise ValueError(tr('Unexpected distance on entity {0}', e.h))
        if e.type == SLVS_E_NORMAL_IN_3D:
            _unit((params[h].val for h in e.param), 4)
        if e.type == SLVS_E_ARC_OF_CIRCLE:
            wp = entities[e.wrkpl]
            normal = entities[e.normal]
            if (any(entities[h].wrkpl != wp.h for h in e.point[:3])
                    or (normal.h != wp.normal and normal.wrkpl != wp.h)):
                raise ValueError(tr('Arc {0} points and normal must belong to its workplane', e.h))

    # Recursive normal and point evaluation in libslvs assumes acyclic references.
    visited, stack = set(), set()

    def visit(h):
        if h in visited:
            return
        if h in stack:
            raise ValueError(tr('Circular workplane dependency at entity {0}', h))
        stack.add(h)
        e = entities[h]
        for other in (e.wrkpl, e.normal, *e.point):
            if other:
                visit(other)
        stack.remove(h)
        visited.add(h)

    for handle in entities:
        visit(handle)


def _validate_constraints(entities, constraints):
    for c in constraints:
        if c.type not in OPERANDS:
            raise ValueError(tr('Unsupported libslvs constraint type {0}', c.type))
        if c.wrkpl and (c.wrkpl not in entities or entities[c.wrkpl].type != SLVS_E_WORKPLANE):
            raise ValueError(tr('Constraint {0} references invalid workplane {1}', c.h, c.wrkpl))
        if c.type in PLANAR and not c.wrkpl:
            raise ValueError(tr('Constraint {0} requires a workplane', c.h))
        refs = {key: getattr(c, key) for key in _CONSTRAINT_REFS if getattr(c, key)}
        if not any(
            refs.keys() == variant.keys() and all(
                h in entities and entities[h].type in variant[key] for key, h in refs.items()
            ) for variant in OPERANDS[c.type]
        ):
            raise ValueError(tr('Invalid operands for constraint {0} (type {1}): {2}', c.h, c.type, refs))
        if c.type in (SLVS_C_PT_PT_DISTANCE, SLVS_C_DIAMETER, SLVS_C_LENGTH_RATIO,
                      SLVS_C_ARC_ARC_LEN_RATIO, SLVS_C_ARC_LINE_LEN_RATIO) and c.valA <= 0:
            raise ValueError(tr('Constraint {0} requires a positive value', c.h))
        if c.type == SLVS_C_PT_LINE_DISTANCE and not c.wrkpl and c.valA <= 0:
            raise ValueError(tr('Constraint {0} requires a positive 3D point-line distance', c.h))


def _validate_directions(ps, entities, es, cs):
    """Reject undefined directions before native normalization or division."""
    from .shape import index

    geo = index(dict(params=[dict(h=p.h, val=p.val) for p in ps], entities=entities))

    def delta(a, b):
        return tuple(x - y for x, y in zip(geo.point(a), geo.point(b)))

    def dot(a, b):
        return sum(x * y for x, y in zip(a, b))

    directions = {}
    for e in es.values():
        if e.type == SLVS_E_LINE_SEGMENT:
            d = delta(*e.point[:2])
            if not math.hypot(*d):
                raise ValueError(tr('Line {0} has no direction', e.h))
            directions[e.h] = d
        elif e.type == SLVS_E_ARC_OF_CIRCLE:
            if any(geo.point(h) == geo.point(e.point[0]) for h in e.point[1:3]):
                raise ValueError(tr('Arc {0} has a zero radius', e.h))
        elif e.type == SLVS_E_CIRCLE:
            if geo.params[es[e.distance].param[0]] <= 0:
                raise ValueError(tr('Circle {0} requires a positive radius', e.h))

    for c in cs:
        if c.type in (SLVS_C_CUBIC_LINE_TANGENT, SLVS_C_CURVE_CURVE_TANGENT):
            for h, end in ((c.entityA, c.other), (c.entityB, c.other2)):
                if es[h].type == SLVS_E_CUBIC:
                    pts = es[h].point
                    if geo.point(pts[3 if end else 0]) == geo.point(pts[2 if end else 1]):
                        raise ValueError(tr('Cubic {0} has no tangent at the selected endpoint', h))
        if not c.wrkpl or c.type not in (
            SLVS_C_PARALLEL, SLVS_C_PERPENDICULAR, SLVS_C_ANGLE, SLVS_C_EQUAL_ANGLE,
            SLVS_C_PT_LINE_DISTANCE, SLVS_C_PT_ON_LINE, SLVS_C_EQ_LEN_PT_LINE_D,
            SLVS_C_EQ_PT_LN_DISTANCES, SLVS_C_CIRCLE_LINE_TANGENT,
            SLVS_C_SYMMETRIC_LINE, SLVS_C_LENGTH_RATIO, SLVS_C_ARC_LINE_LEN_RATIO,
        ):
            continue
        _, u, v = geo.frame(c.wrkpl)
        for h in (c.entityA, c.entityB, c.entityC, c.entityD):
            if not h or es[h].type not in _VECTOR:
                continue
            if h in directions:
                d = directions[h]
            else:
                a, b = geo.axes(h)
                d = (a[1]*b[2] - a[2]*b[1], a[2]*b[0] - a[0]*b[2], a[0]*b[1] - a[1]*b[0])
            if math.hypot(dot(u, d), dot(v, d)) <= 1e-14 * math.hypot(*d):
                raise ValueError(tr('Entity {0} has no direction projected into workplane {1}', h, c.wrkpl))


def _prepare(params, entities, constraints, group, dragged):
    _handle(group)
    if len(constraints) > 0x3fff:
        raise ValueError('libslvs supports up to 16383 simultaneously addressable constraints')
    ps = _pack(Slvs_Param, params)
    es = _pack(Slvs_Entity, entities)
    cs = _pack(Slvs_Constraint, constraints)
    param_index = {p.h: p for p in ps}
    entity_index = {e.h: e for e in es}
    _validate_entities(param_index, entity_index)
    _validate_constraints(entity_index, cs)
    ds = tuple(map(_handle, dragged))
    if any(h not in param_index or param_index[h].group != group for h in ds):
        raise ValueError('Dragged parameters must belong to the group being solved')
    _validate_directions(ps, entities, entity_index, cs)
    return ps, es, cs, (_U * len(ds))(*ds)


def validate(params, entities, constraints, group=2, dragged=()):
    """Check an entire system without entering the solver."""
    _prepare(params, entities, constraints, group, dragged)


def _renumber(ps, es, cs, ds):
    # libslvs packs constraint equation IDs into bits 16..29, uses high bits
    # for entity equations, and creates auxiliary parameters above max(param).
    # Keep ordinary handles unchanged. Compact a namespace in the short-lived
    # C buffer only if a handle could collide with the internal encodings.
    if any(p.h >= 0x40000000 for p in ps):
        ids = {p.h: i for i, p in enumerate(ps, 1)}
        ids[0] = 0
        for i, p in enumerate(ps, 1):
            p.h = i
        for e in es:
            e.param[:] = [ids[h] for h in e.param]
        for i, h in enumerate(ds):
            ds[i] = ids[h]
    if any(e.h >= 0x40000000 for e in es):
        ids = {e.h: i for i, e in enumerate(es, 1)}
        ids[0] = 0
        for i, e in enumerate(es, 1):
            e.h = i
            e.wrkpl = ids[e.wrkpl]
            e.normal = ids[e.normal]
            e.distance = ids[e.distance]
            e.point[:] = [ids[h] for h in e.point]
        for c in cs:
            for field in ('wrkpl', *_CONSTRAINT_REFS):
                setattr(c, field, ids[getattr(c, field)])
    if any(c.h > 0x3fff for c in cs):
        original = {i: c.h for i, c in enumerate(cs, 1)}
        for i, c in enumerate(cs, 1):
            c.h = i
        return original
    return {c.h: c.h for c in cs}


def solve(params, entities, constraints, group=2, dragged=(), diagnose=True):
    """Solve private copies of native records, retaining the caller's handle spaces.

    Inputs are sequences of dictionaries with the corresponding header fields.
    A negative DOF indicates libslvs did not compute a value for this solve.
    """
    ps, es, cs, ds = _prepare(params, entities, constraints, group, dragged)
    addresses = [p.h for p in ps]
    constraint_ids = _renumber(ps, es, cs, ds)
    failed = (_U * len(cs))()
    system = Slvs_System(ps, len(ps), es, len(es), cs, len(cs), ds, len(ds),
                         int(bool(diagnose)), failed, len(cs), -1, -1)
    with _LOCK:
        library().Slvs_Solve(ct.byref(system), group)
    if not 0 <= system.faileds <= len(failed):
        raise RuntimeError(tr('Invalid libslvs diagnostic count {0}', system.faileds))
    bad = tuple(constraint_ids[h] for h in failed[:system.faileds])
    values = {h: p.val for h, p in zip(addresses, ps)}
    if system.result in (SLVS_RESULT_OKAY, SLVS_RESULT_REDUNDANT_OKAY):
        if not all(map(math.isfinite, values.values())):
            raise RuntimeError('libslvs returned a non-finite solution')
    return SolveResult(system.result, system.dof, bad, values)
