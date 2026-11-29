"""Planar end-stock arrangements with explicit multiway conflict resolution.

Oblique section-wall projections determine each pair's diagonal. Independent
pair planes need not be concurrent in 3D: treating them as one Voronoi diagram
can leave cyclic, unowned regions. OCCT General Fuse constructs the arrangement
once. Its image map supplies exact stock membership, including coincident
boundaries. Seeded reconstruction attaches conflicted/disconnected cells to
remote-connected stock, preferring the largest existing contact. This reduces
new interface area without introducing a new cutting plane.
"""

from dataclasses import dataclass

import FreeCAD as App
import Part


def corners(member):
    b = member.cap_bounds
    return [member.frame.multVec(App.Vector(x, y, 0)) for x, y in
            ((b.XMin, b.YMin), (b.XMax, b.YMin), (b.XMax, b.YMax), (b.XMin, b.YMax))]


def pair_plane(a, b):
    """Diagonal through opposite wall intersections, perpendicular to axis span.

    Equal widths give the angular bisector; unequal widths give the matching
    oblique cut instead. Axial end offsets do not change the lateral walls.
    Opposed branches use the midpoint of their selected end planes.
    """
    ca, cb = corners(a), corners(b)
    reference = sum(ca+cb, App.Vector())/8
    cross = a.tangent.cross(b.tangent)
    if cross.Length < 1e-8:
        return reference, a.tangent
    sine_squared = cross.Length**2
    cross.normalize()
    u, v = cross.cross(a.tangent), cross.cross(b.tangent)
    us, vs = [(p-reference).dot(u) for p in ca], [(p-reference).dot(v) for p in cb]
    cosine = u.dot(v)
    anchors = [(u*(s-cosine*t)+v*(t-cosine*s))/sine_squared
               +reference
               for s, t in ((min(us), max(vs)), (max(us), min(vs)))]
    normal = (anchors[1]-anchors[0]).cross(cross).normalize()
    if normal.dot(a.tangent) < 0:
        normal = -normal
    return (anchors[0]+anchors[1])/2, normal


@dataclass
class Cell:
    shape: object
    members: set
    owner: object = None


def _adjacency(cells):
    """Shared OCCT topology gives contacts without pairwise face Booleans."""
    graph, faces = [{} for _ in cells], {}
    for i, cell in enumerate(cells):
        for face in cell.shape.Faces:
            bucket = faces.setdefault(face.hashCode(), [])
            for other, j in bucket:
                if face.isSame(other):
                    graph[i][j] = graph[i].get(j, 0.)+face.Area
                    graph[j][i] = graph[j].get(i, 0.)+face.Area
            bucket.append((face, i))
    return graph


def partition(envelopes, planes, tiers, tolerance, keys, members):
    """Return shared/owned cells, cyclic/repair counts and discarded volume.

    All shapes are world-space closed convex stock envelopes. A last tier
    competes only among available stock; a higher tier retains its coherent
    miter before lower tiers fill the remainder. The caller preserves original
    material outside shared stock and applies these masks to real, holed stock.
    """
    count = len(envelopes)
    bounds = envelopes[0].BoundBox
    for shape in envelopes[1:]:
        bounds.add(shape.BoundBox)
    # Only faces split stock; large halfspace solids would create irrelevant
    # outside cells.
    tools = []
    for (i, j), (point, normal) in planes.items():
        if i < j:
            radius = (bounds.Center-point).Length+bounds.DiagonalLength+1
            tool = Part.makePlane(2*radius, 2*radius)
            tool.Placement = App.Placement(point, App.Rotation(App.Vector(0, 0, 1), normal))
            tool.translate(tool.Placement.Rotation.multVec(App.Vector(-radius, -radius, 0)))
            tools.append(tool)
    _, images = envelopes[0].generalFuse(envelopes[1:]+tools, tolerance)
    cells = []
    for i, pieces in enumerate(images[:count]):
        for shape in pieces:
            for piece in shape.Solids:
                cell = next((c for c in cells if c.shape.isSame(piece)), None)
                if cell is None:
                    cell = Cell(piece, set()); cells.append(cell)
                cell.members.add(i)
    shared = [c for c in cells if len(c.members)>1]
    # End-stock connectivity, rather than requiring a common triple volume.
    connected, pending = {0}, [0]
    while pending:
        i = pending.pop()
        for cell in shared:
            if i in cell.members:
                fresh = cell.members-connected
                connected.update(fresh); pending.extend(fresh)
    if len(connected) != count:
        raise ValueError('The extended member ends have no common stock (disconnected joint)')
    conflicts = []
    for cell in shared:
        p = cell.shape.CenterOfMass
        for rank, tier in enumerate(tiers):
            available = cell.members.intersection(tier)
            rivals = tier if rank < len(tiers)-1 else available
            # A Condorcet winner owns this atom. A cyclic tournament is handled
            # below; dropping that atom would leave a hole at a three-way seam.
            winners = [i for i in available if all(i == j or
                       (p-planes[i, j][0]).dot(planes[i, j][1]) >= -tolerance for j in rivals)]
            if winners:
                cell.owner = min(winners, key=lambda i: keys[i])
                break
            if available and rank == len(tiers)-1:
                conflicts.append(cell)
    for cell in cells:
        if len(cell.members) == 1:
            cell.owner = next(iter(cell.members))
    graph = _adjacency(cells)
    connected = [set() for _ in members]
    for owner, member in enumerate(members):
        seed = max((i for i, c in enumerate(cells) if owner in c.members),
                   key=lambda i: (cells[i].shape.CenterOfMass-member.frame.Base).dot(member.tangent))
        if cells[seed].owner != owner:
            raise ValueError('Joint stock reaches another member\'s remote end')
        connected[owner].add(seed)
        pending = [seed]
        while pending:
            for j in graph[pending.pop()]:
                if cells[j].owner == owner and j not in connected[owner]:
                    connected[owner].add(j); pending.append(j)
    # Seeded graph reconstruction repairs both cyclic pair preferences and
    # disconnected wedges. Each accepted cell attaches by a real face to its
    # member's remote-connected region. No floating stock is silently dropped.
    # Isolated SINGLE-stock extensions are construction offcuts outside the
    # machining domain, not holes to fill. Preserve original outside stock in
    # the caller; reconstruct only shared cells here.
    unclaimed = {i for i, c in enumerate(cells) if len(c.members)>1}-set.union(*connected)
    repairs, discarded = len(unclaimed), 0.
    ranks = {i: rank for rank, tier in enumerate(tiers) for i in tier}
    while unclaimed:
        front = []
        for index in sorted(unclaimed):
            cell, point = cells[index], cells[index].shape.CenterOfMass
            for i in sorted(cell.members, key=lambda i: keys[i]):
                if ranks[i] < len(tiers)-1 and any(j != i and
                        (point-planes[i, j][0]).dot(planes[i, j][1]) < -tolerance for j in tiers[ranks[i]]):
                    continue
                contact = sum(area for j, area in graph[index].items() if j in connected[i])
                if contact > tolerance**2:
                    front.append((-ranks[i], contact, keys[i], index, i))
        if not front:
            # Forks pointing into one hemisphere can have isolated overlaps
            # behind ALL actual ends. They are excess construction stock,
            # not material needed to bridge a joint. Do not grow floating ears.
            for index in unclaimed:
                cell = cells[index]
                if any(cell.shape.common(members[i].shape).Volume > tolerance**2
                       for i in cell.members):
                    raise ValueError('Cannot connect joint stock to the remote member ends')
                discarded += cell.shape.Volume
            break
        _, _, _, index, owner = max(front, key=lambda item: (item[0], item[1], item[2]))
        cells[index].owner = owner
        connected[owner].add(index); unclaimed.remove(index)
        pending = [index]
        while pending:
            for j in graph[pending.pop()]:
                if cells[j].owner == owner and j not in connected[owner]:
                    connected[owner].add(j); pending.append(j)
                    unclaimed.discard(j)
    assigned = [[cells[j].shape for j in sorted(indices)] for indices in connected]
    return [c.shape for c in shared], assigned, len(conflicts), repairs, discarded
