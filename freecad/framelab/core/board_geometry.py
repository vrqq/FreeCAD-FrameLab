"""Slot-centre boundaries and panel stock in world coordinates."""

import json
import math

import FreeCAD as App
import Part

from .context import scope_of
from .face import face_from_edges, _same_boundary
from .feature import PostFeature, UpstreamError, body_of
from .geometry import solid
from .mount_geometry import NORMALS, _section

TOL = 1e-5


def board_inputs(items):
    """Freeze selected Body tips; a board references particular machining steps."""
    result = []
    for obj in items:
        if obj is None:
            raise ValueError("An ALUBoard source is missing")
        feature = obj.Tip if obj.isDerivedFrom('PartDesign::Body') else obj
        if not isinstance(getattr(feature, 'Proxy', None), PostFeature):
            raise ValueError("Select aluminium profile Bodies or their PostFeatures")
        if feature.ErrorMsg:
            raise UpstreamError(feature.Label + ': ' + feature.ErrorMsg)
        data = json.loads(feature.ProcessData)
        if data.get('material_category', '').lower() not in ('aluminum', 'aluminium', 'alu'):
            raise ValueError("ALUBoard requires aluminium profiles")
        if feature.Path.isNull() or len(feature.Path.Edges) != 1:
            raise ValueError("Each ALUBoard input must publish one original BasePath edge")
        if result and feature.Document != result[0].Document:
            raise ValueError("ALUBoard inputs must belong to the same document")
        if any(body_of(feature) == body_of(other) for other in result):
            raise ValueError("Choose each perimeter profile only once")
        result.append(feature)
    if len(result) < 2:
        raise ValueError("Select at least two profiles forming one closed BasePath loop")
    return sorted(result, key=lambda obj: obj.Name)


def _ends(edge):
    points = [edge.valueAt(edge.FirstParameter), edge.valueAt(edge.LastParameter)]
    return points[::-1] if edge.Orientation == 'Reversed' else points


def _ordered_paths(sources):
    pending = [(obj, obj.Path.Edges[0].transformed(scope_of(obj).toMatrix(), True)) for obj in sources]
    # Endpoint degrees reject branches and touching loops before walking them.
    nodes, degree = [], []
    for _, edge in pending:
        for point in _ends(edge):
            index = next((i for i, known in enumerate(nodes) if (point-known).Length <= TOL), None)
            if index is None:
                nodes.append(point)
                degree.append(1)
            else:
                degree[index] += 1
    if any(count != 2 for count in degree):
        raise ValueError("BasePaths must form one closed loop without gaps or branches")
    ordered = [pending.pop(0)]
    while pending:
        end = _ends(ordered[-1][1])[1]
        match = next(((i, (end-_ends(edge)[0]).Length > TOL)
                      for i, (_, edge) in enumerate(pending)
                      if min((end-p).Length for p in _ends(edge)) <= TOL), None)
        if match is None:
            raise ValueError("BasePaths must form one connected closed loop")
        index, reverse = match
        obj, edge = pending.pop(index)
        if reverse:
            edge.reverse()
        ordered.append((obj, edge))
    return ordered


def _normal(face, point):
    u, v = face.Surface.parameter(point)
    return face.normalAt(u, v).normalize()


def _surface(edges):
    # Keep circular ruled panels analytic. General B-spline offsetting of an
    # exact cylinder can be slow and can even return a non-solid result.
    circles = [edge for edge in edges if isinstance(edge.Curve, Part.Circle)]
    if len(edges) == 4 and len(circles) == 2:
        support = Part.Cylinder(circles[0].Curve)
        angles = []
        for point in circles[0].discretize(17):
            u, _ = support.parameter(point)
            if angles:
                u += round((angles[-1]-u)/(2*math.pi))*2*math.pi
            angles.append(u)
        heights = [support.parameter(p)[1] for edge in edges for p in _ends(edge)]
        face = support.toShape(min(angles), max(angles), min(heights), max(heights))
        if face.isValid() and _same_boundary(face, edges):
            return face
    curves = [edge for edge in edges if isinstance(edge.Curve, Part.BSplineCurve)]
    if len(edges) == 4 and len(curves) == 2:
        first, second = curves
        for reverse in (False, True):
            delta = _at(second, 1 if reverse else 0)-_at(first, 0)
            if delta.Length <= TOL:
                continue
            if any((_at(second, 1-f if reverse else f)-_at(first, f)-delta).Length > TOL
                   for f in (0.25, 0.5, 0.75, 1)):
                continue
            axis = App.Vector(delta).normalize()
            if any(abs(first.tangentAt(first.FirstParameter+f*(first.LastParameter-first.FirstParameter)).dot(axis)) > TOL
                   for f in (0, 0.5, 1)):
                continue
            support = Part.SurfaceOfExtrusion(first.Curve, axis)
            face = support.toShape(first.FirstParameter, first.LastParameter, 0, delta.Length)
            if face.isValid() and _same_boundary(face, edges):
                return face
    return face_from_edges(edges)


def _extended_spline(curve, first, last, extension):
    curve = curve.copy()
    curve.segment(first, last)
    if -2*extension >= curve.length()-TOL:
        raise ValueError("Extension collapses the curved boundary")
    if extension <= 0:
        start = curve.parameterAtDistance(-extension, first)
        end = curve.parameterAtDistance(extension, last)
        curve.segment(start, end)
        return curve
    # OCCT evaluates beyond B-spline end knots but cannot make a valid Edge
    # there. Extend the end Bezier polynomials, then rejoin bounded segments.
    pieces = curve.toBezier()

    def extend_parameter(piece, end):
        # GCPnts_AbscissaPoint is unreliable outside a bounded B-spline's
        # knots. Integrate its unbounded end Bezier polynomial instead.
        def distance(step):
            return piece.length(1, 1+step) if end else piece.length(-step, 0)
        low, high = 0, 1
        while distance(high) < extension:
            high *= 2
        for _ in range(40):
            middle = (low+high)/2
            if distance(middle) < extension:
                low = middle
            else:
                high = middle
        return 1+(low+high)/2 if end else -(low+high)/2

    start, end = extend_parameter(pieces[0], False), extend_parameter(pieces[-1], True)
    if len(pieces) == 1:
        pieces[0].segment(start, end)
    else:
        pieces[0].segment(start, 1)
        pieces[-1].segment(0, end)
    result = pieces[0].toBSpline()
    for piece in pieces[1:]:
        if not result.join(piece.toBSpline()):
            raise ValueError("Cannot extend the B-spline boundary continuously")
    return result


def _spline_panel(face, thickness, extension, inner):
    u1, u2, v1, v2 = face.ParameterRange
    axis = face.Surface.Direction.normalize()
    length = v2-v1+2*extension
    if length <= TOL:
        raise ValueError("Extension collapses the curved boundary")
    guide = _extended_spline(face.Surface.BasisCurve, u1, u2, extension).toShape()
    normal = guide.tangentAt(guide.FirstParameter).cross(axis).normalize()
    if face.Orientation == 'Reversed':
        normal = -normal
    point = guide.valueAt(guide.FirstParameter)
    start = -thickness/2 if inner else 0
    lower, _ = _sweep_rails(guide, point+normal*start, normal)
    upper, _ = _sweep_rails(guide, point+normal*(start+thickness), normal)
    for edge in (lower, upper):
        edge.translate(axis*(v1-extension))
    delta = axis*length

    def skin(edge):
        a, b = _ends(edge)
        translated = edge.translated(delta)
        return _surface([edge, Part.makeLine(b, b+delta), translated, Part.makeLine(a+delta, a)])

    bottom, top = skin(lower), skin(upper)
    for fraction in (0.25, 0.5, 0.75):
        p = _at(lower, fraction)+delta*0.5
        if abs(top.distToShape(Part.Vertex(p))[0]-thickness) > max(1e-4, thickness*1e-4):
            raise ValueError("The curved boundary cannot maintain the requested panel thickness")
    a, b = _ends(lower)
    c, d = _ends(upper)
    rim = Part.Face(Part.Wire(Part.__sortEdges__([lower, upper, Part.makeLine(a, c), Part.makeLine(b, d)])))
    ends = [Part.Face(Part.makePolygon([p, q, q+delta, p+delta, p])) for p, q in ((a, c), (b, d))]
    shape = Part.makeSolid(Part.makeShell([bottom, top, rim, rim.translated(delta)]+ends))
    if shape.Volume < 0:
        shape.reverse()
    return shape


def _sweep_rails(path, point, normal):
    """Use Init's corrected Frenet transport, including spatial B-splines."""
    if isinstance(path.Curve, Part.Line):
        delta = path.valueAt(path.LastParameter)-path.valueAt(path.FirstParameter)
        return Part.makeLine(point, point+delta), Part.makeLine(point+normal, point+normal+delta)
    section = Part.Wire([Part.makeLine(point, point+normal)])
    pipe = Part.BRepOffsetAPI.MakePipeShell(Part.Wire([path]))
    pipe.setFrenetMode(False)
    pipe.add(section)
    pipe.build()
    rails = [pipe.generated(vertex) for vertex in section.Vertexes]
    if any(len(shapes) != 1 or shapes[0].ShapeType != 'Edge' for shapes in rails):
        raise ValueError("The slot sweep must produce one continuous rail")
    return rails[0][0].Edges[0], rails[1][0].Edges[0]


def _at(edge, fraction):
    return edge.valueAt(edge.FirstParameter + fraction*(edge.LastParameter-edge.FirstParameter))


def _candidate_slots(obj, ordered_path, base_face):
    init, pose = _section(obj)
    metadata = json.loads(init.Profil.Slots)
    slots = metadata.get('items', []) if isinstance(metadata, dict) else []
    path = obj.Path.Edges[0].transformed(scope_of(obj).toMatrix(), True)
    path.Orientation = 'Forward'
    reverse = (_ends(ordered_path)[0]-path.valueAt(path.FirstParameter)).Length > TOL
    result = []
    for slot in slots:
        width = float(slot.get('mouth_width_mm') or 0)
        if not math.isfinite(width) or width <= 0 or slot.get('face') not in NORMALS:
            continue
        point = pose.multVec(App.Vector(*slot['mouth_centre_mm'], 0))
        normal = pose.Rotation.multVec(App.Vector(*NORMALS[slot['face']]))
        rail, tip = _sweep_rails(path, point, normal)
        modes = []
        for fraction in (0.05, 0.5, 0.95):
            p = _at(path, fraction)
            tangent = path.tangentAt(path.FirstParameter+fraction*(path.LastParameter-path.FirstParameter))
            if reverse:
                tangent = -tangent
            surface_normal = _normal(base_face, p)
            n = (_at(tip, fraction)-_at(rail, fraction)).normalize()
            dot = n.dot(surface_normal)
            modes.append('Side+' if dot > 1-1e-4 else 'Side-' if dot < -1+1e-4 else
                         'Inner' if abs(dot) < 1e-4 and n.dot(surface_normal.cross(tangent)) > 1-1e-4 else '')
        if not modes[0] or len(set(modes)) != 1:
            continue
        mode = modes[0]
        tangent = path.tangentAt(path.FirstParameter) * (-1 if reverse else 1)
        outward = -normal if mode == 'Inner' else tangent.cross(normal*(1 if mode == 'Side+' else -1)).normalize()
        if reverse:
            rail.reverse()
        result.append(dict(source=obj, slot=slot['id'], width=width, mode=mode,
                           path=path, point=point, normal=normal, outward=outward,
                           reverse=reverse, rail=rail, tip=tip,
                           reach=2*init.Profil.Shape.BoundBox.DiagonalLength))
    return result


def _corner(first, second):
    a, b = _ends(first['rail'])[1], _ends(second['rail'])[0]
    if (a-b).Length <= TOL:
        return (a+b)*0.5
    edges = []
    for choice in (first, second):
        edge = choice['rail']
        if isinstance(edge.Curve, Part.Line):
            p, q = _ends(edge)
            direction = (q-p).normalize()
            edge = Part.makeLine(p-direction*choice['reach'], q+direction*choice['reach'])
        edges.append(edge)
    points = [v.Point for v in edges[0].section(edges[1]).Vertexes]
    # Consecutive collinear segments may meet across a machining clearance.
    if edges[0].common(edges[1]).Length > TOL:
        points.append((a+b)*0.5)
    points = [p for p in points if (p-a).Length <= first['reach'] and (p-b).Length <= second['reach']]
    return min(points, key=lambda p: (p-a).Length+(p-b).Length) if points else None


def _boundary(choices, extension=0, normal_offset=0, *, with_edges=False):
    if extension or normal_offset:
        expanded = []
        for choice in choices:
            choice = dict(choice)
            normal = choice['normal']
            if choice['mode'] == 'Inner':
                tangent = choice['path'].tangentAt(choice['path'].FirstParameter) * (-1 if choice['reverse'] else 1)
                normal = tangent.cross(normal).normalize()
            rail, tip = _sweep_rails(choice['path'], choice['point']+choice['outward']*extension+normal*normal_offset,
                                    choice['normal'])
            if choice['reverse']:
                rail.reverse()
            choice['rail'] = rail
            choice['tip'] = tip
            choice['reach'] += abs(extension)*2
            expanded.append(choice)
        choices = expanded
    corners = [_corner(first, second) for first, second in zip(choices, choices[1:]+choices[:1])]
    if any(point is None for point in corners):
        raise ValueError("Selected slots do not form a continuous boundary")
    edges = []
    for index, choice in enumerate(choices):
        start, end = corners[index-1], corners[index]
        if (end-start).Length <= TOL:
            raise ValueError("Slot boundary has collapsed")
        rail = choice['rail']
        if isinstance(rail.Curve, Part.Line):
            # Do not allow a large inward extension to invert a whole side.
            if (end-start).dot(_ends(rail)[1]-_ends(rail)[0]) <= 0:
                raise ValueError("Extension inverts the slot boundary")
            edge = Part.makeLine(start, end)
        else:
            first, last = rail.Curve.parameter(start), rail.Curve.parameter(end)
            edge = rail.Curve.toShape(min(first, last), max(first, last))
            if first > last:
                edge.reverse()
        edges.append(edge)
    face = _surface(edges)
    if choices[0]['mode'].startswith('Side'):
        # Face orientation determines which side receives the board thickness.
        point = _at(choices[0]['rail'], 0.5)
        choice = choices[0]
        normal = (_at(choice['tip'], 0.5)-_at(choice['rail'], 0.5)).normalize()
        if _normal(face, point).dot(normal) < 0:
            face.reverse()
    return (face, edges) if with_edges else face


def board_plans(items):
    """Return only continuous slot combinations; dimensions remain editable."""
    sources = board_inputs(items)
    ordered = _ordered_paths(sources)
    base = _surface([edge for _, edge in ordered])
    first = ordered[0][1]
    midpoint = _at(first, 0.5)
    tangent = first.tangentAt((first.FirstParameter+first.LastParameter)/2)
    if first.Orientation == 'Reversed':
        tangent = -tangent
    inside = base.Surface.projectPoint(midpoint+_normal(base, midpoint).cross(tangent)*0.01)
    if base.distToShape(Part.Vertex(inside))[0] > TOL:
        base.reverse()
    candidates = [_candidate_slots(obj, path, base) for obj, path in ordered]
    plans = {}

    def visit(choices):
        if len(choices) == len(candidates):
            if _corner(choices[-1], choices[0]) is None:
                return
            try:
                face = _boundary(choices)
            except (Part.OCCError, ValueError):
                return
            key = choices[0]['mode'] + ' | ' + ', '.join(
                choice['source'].Name+':'+choice['slot'] for choice in sorted(choices, key=lambda c: c['source'].Name))
            plans[key] = dict(mode=choices[0]['mode'], choices=choices, face=face,
                              thickness=min(choice['width'] for choice in choices))
            if len(plans) > 4096:
                raise ValueError("More than 4096 slot combinations; use profiles with fewer compatible slots")
            return
        for choice in candidates[len(choices)]:
            if choices and (choice['mode'] != choices[0]['mode'] or _corner(choices[-1], choice) is None):
                continue
            visit(choices+[choice])

    visit([])
    if not plans:
        raise ValueError("No continuous inner or side slot combination; check profile alignment, offsets and rotation")
    return dict(sorted(plans.items()))


def board_shape(plan, thickness, extension=0, obstacles=()):
    if not math.isfinite(thickness) or thickness <= 0 or not math.isfinite(extension):
        raise ValueError("Thickness must be finite and positive; Extension must be finite")
    face = plan['face'].copy()
    if isinstance(face.Surface, Part.Cylinder) and extension:
        u1, u2, v1, v2 = face.ParameterRange
        angle = extension/face.Surface.Radius
        if u2-u1+2*angle <= TOL or v2-v1+2*extension <= TOL or u2-u1+2*angle >= 2*math.pi:
            raise ValueError("Extension collapses or wraps the cylindrical boundary")
        expanded = face.Surface.toShape(u1-angle, u2+angle, v1-extension, v2+extension)
        expanded.Orientation = face.Orientation
        face = expanded
    elif extension and not isinstance(face.Surface, Part.SurfaceOfExtrusion):
        face = _boundary(plan['choices'], extension)
    anchors = []
    u1, u2, v1, v2 = face.ParameterRange
    for u in (0.25, 0.5, 0.75):
        for v in (0.25, 0.5, 0.75):
            p = face.valueAt(u1+(u2-u1)*u, v1+(v2-v1)*v)
            if face.distToShape(Part.Vertex(p))[0] <= TOL:
                offset = 0 if plan['mode'] == 'Inner' else thickness/2
                anchors.append(p+_normal(face, p)*offset)
    if isinstance(face.Surface, Part.Plane):
        normal = face.normalAt(0, 0)
        if plan['mode'] == 'Inner':
            face.translate(normal*(-thickness/2))
        shape = face.extrude(normal*thickness)
    elif isinstance(face.Surface, Part.Cylinder):
        if plan['mode'] == 'Inner':
            face = face.makeOffsetShape(-thickness/2, TOL)
        shape = face.makeOffsetShape(thickness, TOL, fill=True)
    elif isinstance(face.Surface, Part.SurfaceOfExtrusion):
        shape = _spline_panel(face, thickness, extension, plan['mode'] == 'Inner')
    else:
        # Build corresponding transported surfaces and sew their ruled rims.
        # This avoids the unbounded cost of OCCT's general B-spline offsetter.
        start = -thickness/2 if plan['mode'] == 'Inner' else 0
        bottom, lower = _boundary(plan['choices'], extension, start, with_edges=True)
        top, upper = _boundary(plan['choices'], extension, start+thickness, with_edges=True)
        for u_fraction in (0.25, 0.5, 0.75):
            for v_fraction in (0.25, 0.5, 0.75):
                u1, u2, v1, v2 = bottom.ParameterRange
                p = bottom.valueAt(u1+(u2-u1)*u_fraction, v1+(v2-v1)*v_fraction)
                if bottom.distToShape(Part.Vertex(p))[0] <= TOL:
                    distance = top.distToShape(Part.Vertex(p))[0]
                    if abs(distance-thickness) > max(1e-4, thickness*1e-4):
                        raise ValueError("The curved slot boundary cannot maintain the requested panel thickness")
        rims = [Part.makeRuledSurface(a, b) for a, b in zip(lower, upper)]
        shape = Part.makeSolid(Part.makeShell([bottom, top]+rims))
        if shape.Volume < 0:
            shape.reverse()
    shape = solid(shape)
    tools = []
    for obj in obstacles:
        if obj is None:
            raise ValueError("A board obstacle is missing")
        if getattr(obj, 'ErrorMsg', ''):
            raise UpstreamError(obj.Label+': '+obj.ErrorMsg)
        if obj.Shape.isNull():
            raise ValueError("A board obstacle has no Shape: "+obj.Label)
        tool = obj.Shape.transformed(scope_of(obj).toMatrix(), True)
        if shape.BoundBox.intersect(tool.BoundBox):
            tools.append(tool)
    if tools:
        # Overlapping frame members and tangent curved supports can make a
        # single multi-tool cut incorrectly return an empty BRep in OCCT.
        for tool in tools:
            shape = shape.cut(tool, TOL)
        if len(shape.Solids) > 1:
            # Bore/slot cavities in a corner post can leave detached chips.
            # Retain the panel interior, while rejecting a split across it.
            retained = [piece for piece in shape.Solids if any(piece.isInside(p, TOL, True) for p in anchors)]
            if len(retained) != 1:
                raise ValueError("Obstacles split the board into disconnected panels")
            shape = retained[0]
        try:
            refined = shape.removeSplitter()
        except Part.OCCError:
            refined = shape
        shape = solid(refined)
    return shape
