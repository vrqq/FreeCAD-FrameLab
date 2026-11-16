"""Line frames and exact BRep operations, in Body coordinates (mm)."""

import FreeCAD as App
import Part

TOLERANCE = 1e-7


def vector(values):
    return App.Vector(*values)


def xyz(value):
    return [value.x, value.y, value.z]


def solid(shape):
    if (shape.isNull() or not shape.isValid() or len(shape.Solids) != 1
            or shape.Volume <= TOLERANCE):
        raise ValueError("The operation must produce one valid Solid")
    return shape.Solids[0]


def solids(shape):
    """Preserve all disconnected solid remnants; reject empty/invalid output."""
    if shape.isNull() or not shape.isValid() or not shape.Solids or shape.Volume <= TOLERANCE:
        raise ValueError("The operation must leave valid solid material")
    pieces = shape.Solids
    if any(not piece.isValid() or piece.Volume <= TOLERANCE for piece in pieces):
        raise ValueError("The operation produced invalid solid remnants")
    return pieces[0] if len(pieces) == 1 else Part.makeCompound(pieces)


def section_face(shape):
    """Build one planar face, preserving nested holes in closed wires."""
    if shape.isNull():
        raise ValueError("Profil has no section geometry")
    if shape.Solids:
        raise ValueError("Profil must be a planar XY section, not a solid")
    if len(shape.Faces) == 1:
        face = shape.Faces[0].copy()
    else:
        wires = [Part.Wire(edges) for edges in Part.sortEdges(shape.Edges)]
        if not wires or any(not wire.isClosed() for wire in wires):
            raise ValueError("Profil section wires must be closed")
        result = Part.makeFace(wires, "Part::FaceMakerBullseye")
        if len(result.Faces) != 1:
            raise ValueError("Profil must define one connected section with optional holes")
        face = result.Faces[0]
    if (not face.isValid() or face.Area <= TOLERANCE
            or not isinstance(face.Surface, Part.Plane)
            or abs(face.BoundBox.ZMin) > TOLERANCE
            or abs(face.BoundBox.ZMax) > TOLERANCE):
        raise ValueError("Profil must be a valid face in its local XY plane")
    return face


def line_frame(body, reference):
    link = body.BasePath
    if not link or link[0] is None:
        raise ValueError("BasePath is missing")
    source, names = link
    if not hasattr(source, "Shape"):
        raise ValueError("BasePath target has no Shape")
    if len(names) > 1:
        raise ValueError("Select exactly one straight edge")
    shape = source.Shape
    edge = shape.getElement(names[0]) if names and names[0] else shape
    if edge.ShapeType != "Edge":
        if len(edge.Edges) != 1:
            raise ValueError("BasePath must contain exactly one straight edge")
        edge = edge.Edges[0]
    if not isinstance(edge.Curve, Part.Line) or edge.Length <= TOLERANCE:
        raise ValueError("This version supports nonzero Line paths only")
    # Shape contains the source's own Placement, but not ancestor Parts.
    parent = body.getParentGeoFeatureGroup()
    scope = parent.getGlobalPlacement() if parent else App.Placement()
    transform = scope.inverse().multiply(source.getGlobalPlacement()).multiply(
        source.Placement.inverse())
    start = transform.multVec(edge.Vertexes[0].Point)
    end = transform.multVec(edge.Vertexes[-1].Point)
    z = end - start
    length = z.Length
    z.normalize()
    x = reference - z * reference.dot(z)
    if x.Length <= TOLERANCE:
        raise ValueError("ReferenceDirection must not be zero or parallel to BasePath")
    x.normalize()
    rotation = App.Rotation(x, z.cross(x), z, "ZXY")
    return App.Placement(start, rotation), length


def clip_plane(shape, origin, inward):
    """Keep the half-space toward inward, bounded beyond the input BRep."""
    inward = App.Vector(inward)
    inward.normalize()
    bb = shape.BoundBox
    radius = (bb.Center - origin).Length + bb.DiagonalLength + 1.0
    box = Part.makeBox(2 * radius, 2 * radius, 2 * radius,
                       App.Vector(-radius, -radius, 0))
    box.Placement = App.Placement(origin, App.Rotation(App.Vector(0, 0, 1), inward))
    return solid(shape.common(box).removeSplitter())


def extend_end(shape, direction, distance):
    """Extrude the current end cap, keeping all upstream machining intact."""
    if distance <= 0:
        return shape.copy()
    caps = [face for face in shape.Faces
            if isinstance(face.Surface, Part.Plane)
            and face.normalAt(0, 0).dot(direction) > TOLERANCE]
    if not caps:
        raise ValueError("Cannot unambiguously extend the current end cap")
    # A previous Miter can leave an angled face adjoining a residual flat cap.
    # Extend that connected cap as a whole. Disconnected candidates (for
    # example a blind-pocket floor) are ambiguous and must not be filled in.
    connected, pending = [caps[0]], caps[1:]
    while pending:
        adjacent = next((face for face in pending if any(
            edge.isSame(other) for known in connected
            for edge in known.Edges for other in face.Edges)), None)
        if adjacent is None:
            raise ValueError("Cannot unambiguously extend disconnected end faces")
        connected.append(adjacent)
        pending.remove(adjacent)
    extensions = [cap.extrude(direction * distance) for cap in caps]
    return solid(shape.multiFuse(extensions).removeSplitter())


def extend_to_plane(shape, direction, origin, normal):
    """Supply enough stock for every end-cap ray to reach the target plane.

    For a cap point p the required travel is n.(origin-p) / n.direction.
    Its maximum over each cap's bounding box is a conservative bound for the
    entire face, including curved rims whose extrema need not be vertices.
    The caller clips the excess stock with the plane afterward.
    """
    direction, normal = App.Vector(direction), App.Vector(normal)
    direction.normalize()
    normal.normalize()
    denominator = normal.dot(direction)
    if abs(denominator) <= TOLERANCE:
        raise ValueError("Cutting plane must intersect the path tangent")
    caps = [face for face in shape.Faces
            if isinstance(face.Surface, Part.Plane)
            and face.normalAt(0, 0).dot(direction) > TOLERANCE]
    if not caps:
        raise ValueError("Cannot identify a planar end cap to extend to the cutting plane")
    distance = 0.0
    for cap in caps:
        # GUI triangulation can underestimate curved extrema; use the BRep.
        bb = cap.optimalBoundingBox(False)
        for x in (bb.XMin, bb.XMax):
            for y in (bb.YMin, bb.YMax):
                for z in (bb.ZMin, bb.ZMax):
                    travel = normal.dot(origin - App.Vector(x, y, z)) / denominator
                    distance = max(distance, travel)
    if distance <= TOLERANCE:
        return shape.copy()
    # Let the cutting plane pass inside the temporary stock, avoiding a
    # tangent-only Boolean intersection at the farthest profile point.
    margin = max(10 * TOLERANCE, shape.BoundBox.DiagonalLength * 1e-9)
    return extend_end(shape, direction, distance + margin)
