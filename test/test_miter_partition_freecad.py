"""Geometric acceptance examples for two-/three-way end-stock arrangements."""
import itertools
import json
import math
from pathlib import Path
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import FreeCAD as App
import Part

from freecad.framelab.core import create_body, rectangle_profil, link_vendor_asset
from freecad.framelab.core.geometry import placed
from freecad.framelab.core.transaction import finish_transaction
from freecad.framelab.post_feature import auto_miter_joint as am

TEMP = Path(__file__).resolve().parents[1]/'freecad/framelab/dev/temp'


def radial(angle):
    return (math.cos(math.radians(angle)), math.sin(math.radians(angle)), 0)


# Section X is along the supplied reference, Y completes the path frame.
# Axial offsets change end planes without translating a completed member.
CASES = {
    'two_90': dict(directions=[radial(0), radial(90)]),
    'two_35': dict(directions=[radial(0), radial(35)]),
    'two_135': dict(directions=[radial(0), radial(135)]),
    'two_180': dict(directions=[radial(0), radial(180)]),
    'two_2040_2020': dict(directions=[radial(0), radial(90)], sizes=[(20, 40), (20, 20)]),
    'two_spatial': dict(directions=[(1, 0, 0), (0, 1, 1)], reference=(0, -1, 1)),
    'three_120': dict(directions=[radial(0), radial(120), radial(240)]),
    'three_orthogonal': dict(directions=[(1, 0, 0), (0, 1, 0), (0, 0, 1)], reference=None),
    'three_2040_110_240': dict(directions=[radial(0), radial(110), radial(240)],
                               sizes=[(20, 40), (20, 20), (20, 20)]),
    'three_2040_70_210': dict(directions=[radial(0), radial(70), radial(210)],
                              sizes=[(20, 40), (20, 20), (20, 20)]),
    'three_T': dict(directions=[radial(0), radial(90), radial(270)],
                    sizes=[(20, 40), (20, 20), (20, 20)]),
    'three_no_triple_volume': dict(directions=[radial(0), radial(90), radial(270)],
                                 sizes=[(20, 40), (20, 20), (20, 20)],
                                 shifts=[(0, 0, 0), (-10, 0, 0), (10, 0, 0)]),
}


def fixture(doc, case, *, offsets=False, vendor=False, parent=None):
    directions = [App.Vector(*v).normalize() for v in case['directions']]
    sizes = case.get('sizes', [(20, 20)]*len(directions))
    shifts = case.get('shifts', [(0, 0, 0)]*len(directions))
    reference = case.get('reference', (0, 0, 1))
    bodies = []
    for i, (direction, size, shift) in enumerate(zip(directions, sizes, shifts)):
        profil = (link_vendor_asset('bosch/'+('3842993696' if size[1] == 40 else '3842993694'), doc)
                  if vendor else rectangle_profil(doc, *size))
        path = doc.addObject('Part::Feature', 'Path')
        if parent:
            parent.addObject(path)
        start = App.Vector(*shift)+direction*((3, -4, 2)[i] if offsets else 0)
        far = App.Vector(*shift)+direction*180
        # Mix Start/End selection, so extension cannot accidentally rely on
        # wire order or assume the first path vertex is the local joint end.
        path.Shape = Part.makeLine(far, start) if i % 2 else Part.makeLine(start, far)
        body = create_body(path, profil, parent=parent, reference_direction=reference,
                           alignment_id='middle' if vendor else 'center')
        body.Label = f'ALU{i+1}_{size[0]}x{size[1]}'
        bodies.append(body)
    return bodies


def union(shapes):
    return shapes[0].fuse(tuple(shapes[1:])).removeSplitter() if len(shapes)>1 else shapes[0]


def world(body):
    return placed(body.Tip.Shape, body.getGlobalPlacement())


class MiterPartitionTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.doc = App.newDocument('MiterAcceptance')

    def tearDown(self):
        finish_transaction(self.doc, abort=True)
        App.closeDocument(self.doc.Name)
        if self.previous and self.previous.Name in App.listDocuments():
            App.setActiveDocument(self.previous.Name)

    def check(self, bodies, results, members, shared, *, filled=True):
        for i, (body, result, member) in enumerate(zip(bodies, results, members)):
            self.assertTrue(result.isValid(), body.Label)
            self.assertEqual(len(result.Solids), 1)
            refined = result.removeSplitter()
            self.assertEqual((len(result.Faces), len(result.Edges)),
                             (len(refined.Faces), len(refined.Edges)), 'Redundant same-domain boundaries')
            # Original geometry outside shared end stock is immutable.
            for piece in member.shape.cut(shared).Solids:
                if piece.common(member.remote).Area > 1e-5:
                    self.assertLess(piece.cut(result).Volume, 1e-4)
            self.assertLess(result.cut(member.shape).cut(shared).Volume, 1e-4)
            self.assertAlmostEqual(result.common(member.remote).Area, member.remote.Area, places=4)
        for a, b in itertools.combinations(results, 2):
            self.assertLess(a.common(b).Volume, 1e-4)
        if filled:
            expected = union([m.shape for m in members]+[shared])
            actual = union(results)
            self.assertLess(shared.cut(actual).Volume+actual.cut(expected).Volume, 1e-3,
                            'Unallocated stock or detached joint material')
            # Only genuinely unpaired parts of the ORIGINAL end may remain
            # exposed. Every newly machined end-facing patch must be covered.
            for i, (result, member) in enumerate(zip(results, members)):
                peers = union([s for j, s in enumerate(results) if j != i])
                original_caps = Part.makeCompound(member.caps)
                exposure = 0.
                for face in result.Faces:
                    if isinstance(face.Surface, Part.Plane) and face.normalAt(0, 0).dot(member.tangent)<-1e-5:
                        uncovered = face.cut(peers)
                        # Maximum-space priority intentionally makes butt
                        # cuts flush with a mate's outer longitudinal wall.
                        # Such a boundary is required, not a dangling cap.
                        flush = False
                        for j, peer in enumerate(members):
                            if i == j:
                                continue
                            b = peer.cap_bounds
                            for axis, low, high in ((App.Vector(1, 0, 0), b.XMin, b.XMax),
                                                    (App.Vector(0, 1, 0), b.YMin, b.YMax)):
                                normal = peer.frame.Rotation.multVec(axis)
                                for distance in (low, high):
                                    origin = peer.frame.multVec(axis*distance)
                                    flush |= all(abs((v.Point-origin).dot(normal))<1e-5 for v in face.Vertexes)
                        if not flush:
                            exposure += uncovered.cut(original_caps).Area
                self.assertLess(exposure, 1e-3, 'New exposed end faces')

    def run_matrix(self, names, *, vendor=False):
        report = []
        for name in names:
            for offsets in (False, True):
                with self.subTest(case=name, offsets=offsets, vendor=vendor):
                    bodies = fixture(self.doc, CASES[name], offsets=offsets, vendor=vendor)
                    inputs = [b.Tip for b in bodies]
                    point = am._common_point(inputs, 1e-6)
                    members = [am._member(f, point, 1e-6, True) for f in inputs]
                    originals = [m.shape for m in members]
                    # Independent stock domain: extrude whole solid end caps,
                    # then intersect every pair (no solver partition masks).
                    stock = []
                    for m in members:
                        b = m.cap_bounds
                        stock.append(placed(Part.makeBox(b.XLength, b.YLength, m.bounds.ZMax+300,
                                            App.Vector(b.XMin, b.YMin, -300)), m.frame))
                    overlaps = [a.common(b) for a, b in itertools.combinations(stock, 2) if a.common(b).Solids]
                    shared = union(overlaps)
                    poses = [list(b.getGlobalPlacement().toMatrix().A) for b in bodies]
                    paths = [b.BasePath.Shape.hashCode() for b in bodies]
                    for mode in am.MODES:
                        with self.subTest(mode=mode):
                            started = time.perf_counter()
                            results, records = am.solve_joint(inputs, point, joint_mode=mode, auto_ends=True)
                            self.check(bodies, results, members, shared, filled=not vendor)
                            self.assertEqual([list(b.getGlobalPlacement().toMatrix().A) for b in bodies], poses)
                            self.assertEqual([b.BasePath.Shape.hashCode() for b in bodies], paths)
                            report.append(dict(case=name, offsets=offsets, vendor=vendor, mode=mode,
                                               seconds=time.perf_counter()-started,
                                               conflicts=records[0]['cyclic_cells'],
                                               faces=[len(s.Faces) for s in results]))
                    for body, original in zip(bodies, originals):
                        self.assertAlmostEqual(world(body).Volume, original.Volume, places=5)
        TEMP.mkdir(exist_ok=True)
        (TEMP/('miter_vendor_matrix.json' if vendor else 'miter_stock_matrix_'+names[0]+'.json')).write_text(json.dumps(report, indent=2))

    def test_two_body_styles_all_modes_and_end_offsets(self):
        self.run_matrix([name for name in CASES if name.startswith('two_')])

    def test_three_body_styles_all_modes_and_end_offsets(self):
        self.run_matrix([name for name in CASES if name.startswith('three_')])

    def test_bosch_slotted_stock_all_modes_and_end_offsets(self):
        self.run_matrix(['two_90', 'two_2040_2020', 'three_120', 'three_orthogonal',
                         'three_2040_110_240'], vendor=True)

    def test_nearly_opposed_plane_is_finite(self):
        from freecad.framelab.core.miter_partition import pair_plane
        for angle in (35, 90, 120, 135, 179.9999992, 180):
            members = []
            for direction in (radial(0), radial(angle)):
                tangent = App.Vector(*direction)
                x = App.Vector(0, 0, 1)
                frame = App.Placement(App.Vector(), App.Rotation(x, tangent.cross(x), tangent, 'ZXY'))
                members.append(SimpleNamespace(tangent=tangent, frame=frame,
                                               cap_bounds=App.BoundBox(-10, -10, 0, 10, 10, 0)))
            point, normal = pair_plane(*members)
            self.assertLess(point.Length, 1e-6)
            expected = (members[0].tangent-members[1].tangent).normalize()
            self.assertLess((normal-expected).Length, 1e-6)

    def test_order_rigid_motion_and_stock_cache(self):
        parent = self.doc.addObject('App::Part', 'Assembly')
        bodies = fixture(self.doc, CASES['three_2040_110_240'], offsets=True, parent=parent)
        inputs = [b.Tip for b in bodies]
        point = am._common_point(inputs, 1e-6)
        expected, _ = am.solve_joint(inputs, point, auto_ends=True)
        reverse, _ = am.solve_joint(inputs[::-1], am._common_point(inputs[::-1], 1e-6), auto_ends=True)
        for a, b in zip(expected, reverse[::-1]):
            self.assertLess(a.cut(b).Volume+b.cut(a).Volume, 1e-4)
        transform = App.Placement(App.Vector(10000, -20000, 30000), App.Rotation(App.Vector(1, 2, 3), 37))
        parent.Placement = transform
        self.doc.recompute()
        moved, _ = am.solve_joint(inputs, am._common_point(inputs, 1e-6), auto_ends=True)
        for a, b in zip(expected, moved):
            a = placed(a, transform)
            self.assertLess(a.cut(b).Volume+b.cut(a).Volume, 1e-3)
        parent.Placement = App.Placement()
        self.doc.recompute()
        with patch.object(am, 'extend_end', wraps=am.extend_end) as extend:
            ctrl = am.add_auto_miter_joint(inputs)
            self.assertEqual(extend.call_count, 3)
            for mode in am.MODES:
                ctrl.JointMode = mode
                self.doc.recompute()
                self.assertEqual(ctrl.ErrorMsg, '')
                cold, _ = am.solve_joint(inputs, ctrl.JointPoint, joint_mode=mode, auto_ends=True)
                # Ignore these explicit uncached reference solves in the
                # extension count, while comparing controller/cold geometry.
                for body, shape in zip(bodies, cold):
                    self.assertLess(world(body).cut(shape).Volume+shape.cut(world(body)).Volume, 1e-4)
            self.assertEqual(extend.call_count, 12)
            generation = ctrl.Generation
            ctrl.touch(); self.doc.recompute()
            self.assertEqual(ctrl.Generation, generation)
            self.assertEqual(extend.call_count, 12)
            inputs[0].XYOffset = App.Vector(0, 1, 0)
            self.doc.recompute()
            self.assertEqual(ctrl.ErrorMsg, '')
            self.assertEqual(extend.call_count, 15)
