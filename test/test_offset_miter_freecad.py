"""Offset slot references and skew end paths: machining only shared stock."""
import itertools
import json
import math
from pathlib import Path
import unittest
from unittest.mock import patch

import FreeCAD as App
import Part

from freecad.framelab.core import create_body, rectangle_profil, link_vendor_asset
from freecad.framelab.core.geometry import placed, plane_tool
from freecad.framelab.core.transaction import finish_transaction
from freecad.framelab.post_feature import auto_miter_joint as am

TEMP = Path(__file__).resolve().parents[1]/'freecad/framelab/dev/temp'


class OffsetMiterTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.doc = App.newDocument('OffsetMiterTest')
        self.doc.UndoMode = 1

    def tearDown(self):
        finish_transaction(self.doc, abort=True)
        App.closeDocument(self.doc.Name)
        if self.previous and self.previous.Name in App.listDocuments():
            App.setActiveDocument(self.previous.Name)

    def fixture(self, count=3):
        profile = link_vendor_asset('bosch/3842993698', self.doc)
        specs = [((-62.0398, 0, 0), (42.0638, 0, 0), 'C'),
                 ((42.0638, 0, 0), (42.0638, -73.7532, 0), 'D'),
                 ((42.375983, 0, 0), (42.375983, 0, -93.463003), 'D')]
        bodies = []
        for a, b, align in specs[:count]:
            path = self.doc.addObject('Part::Feature', 'Path')
            path.Shape = Part.makeLine(App.Vector(*a), App.Vector(*b))
            bodies.append(create_body(path, profile, alignment_id=align))
        return bodies

    def world(self, body):
        return placed(body.Tip.Shape, body.getGlobalPlacement())

    def domain(self, originals):
        # Independently construct the input fixture's oriented rectangular
        # extension envelopes. Bounds outside these pairwise intersections
        # must retain precisely the original stock.
        envelopes = []
        for i, shape in enumerate(originals):
            b = shape.optimalBoundingBox(False, False)
            high = [b.XMax, b.YMax, b.ZMax]
            high[i] += 1000
            envelopes.append(Part.makeBox(high[0]-b.XMin, high[1]-b.YMin, high[2]-b.ZMin,
                                         App.Vector(b.XMin, b.YMin, b.ZMin)))
        shared = [a.common(b) for a, b in itertools.combinations(envelopes, 2)]
        return shared[0].multiFuse(shared[1:]).removeSplitter() if len(shared)>1 else shared[0]

    def valid(self, bodies):
        for body in bodies:
            self.assertEqual(body.Tip.ErrorMsg, '')
            self.assertTrue(body.Tip.Shape.isValid())
            self.assertEqual(len(body.Tip.Shape.Solids), 1)
        for a, b in itertools.combinations(map(self.world, bodies), 2):
            self.assertLess(a.common(b).Volume, 1e-3)
        for body in bodies:
            body.OutListRecursive

    def test_two_slot_aligned_members_do_not_protrude_through_outer_wall(self):
        bodies = self.fixture(2)
        originals = [self.world(b) for b in bodies]
        poses = [list(b.getGlobalPlacement().toMatrix().A) for b in bodies]
        ctrl = am.add_auto_miter_joint(bodies)
        self.assertEqual(ctrl.ErrorMsg, '')
        self.valid(bodies)
        self.assertAlmostEqual(self.world(bodies[0]).BoundBox.XMax, 52.0638, places=5)
        for body, pose in zip(bodies, poses):
            self.assertLessEqual(self.world(body).BoundBox.YMax, 1e-5)
            self.assertEqual(list(body.getGlobalPlacement().toMatrix().A), pose)
        shared = self.domain(originals)
        for body, original in zip(bodies, originals):
            output = self.world(body)
            self.assertLess(output.cut(original).cut(shared).Volume, 1e-3)
            self.assertLess(original.cut(output).cut(shared).Volume, 1e-3)

    def test_rotated_vertical_profile_bounds_first_priority_extension_at_wall(self):
        profile = link_vendor_asset('bosch/3842993696', self.doc)
        joint = App.Vector(-106.73915985584719, -610, 880)
        specs = [
            (joint, App.Vector(-1160, -610, 880), 'cornerDE', 0, App.Vector(0, 1, 0)),
            (App.Vector(-11.708495661125388, -10, 880), joint, 'cornerAB', 0, App.Vector(1, 0, 0)),
            (joint, App.Vector(joint.x, joint.y, 0), 'cornerAB', 9, App.Vector(1, 0, 0)),
        ]
        bodies = []
        for start, end, align, angle, reference in specs:
            path = self.doc.addObject('Part::Feature', 'SinkPath')
            path.Shape = Part.makeLine(start, end)
            bodies.append(create_body(path, profile, alignment_id=align, angle=angle,
                                      reference_direction=reference))
        inputs = [b.Tip for b in bodies]
        originals = [self.world(b) for b in bodies]
        poses = [list(b.getGlobalPlacement().toMatrix().A) for b in bodies]
        paths = [b.BasePath.Shape.hashCode() for b in bodies]
        results, _ = am.solve_joint(inputs, joint, joint_mode='FirstPriority', auto_ends=True)
        for result in results:
            self.assertTrue(result.isValid())
            self.assertEqual(len(result.Solids), 1)
        for a, b in itertools.combinations(results, 2):
            self.assertLess(a.common(b).Volume, 1e-4)
        # Both window members have the same actual outer wall plane, although
        # the vertical profile's path frame is not rotated with its section.
        normal = App.Vector(math.cos(math.radians(9)), -math.sin(math.radians(9)), 0)
        forbidden = plane_tool(results[0], joint, normal)
        self.assertLess(results[0].common(forbidden).Volume, 1e-5)
        self.assertAlmostEqual(results[0].BoundBox.XMax, joint.x+20*math.tan(math.radians(9)), places=5)
        remote = Part.makeBox(80, 80, 100, App.Vector(-1140, -630, 820))
        before, after = originals[0].common(remote), results[0].common(remote)
        self.assertLess(before.cut(after).Volume+after.cut(before).Volume, 1e-4)
        for i, body in enumerate(bodies):
            self.assertEqual(list(body.getGlobalPlacement().toMatrix().A), poses[i])
            self.assertEqual(body.BasePath.Shape.hashCode(), paths[i])

    def test_first_two_priority_preserves_the_pair_miter_and_has_no_reverse_cap(self):
        bodies = self.fixture()
        inputs = [b.Tip for b in bodies]
        pair, pair_records = am.solve_joint(inputs[:2], am._common_point(inputs[:2], 1e-6), auto_ends=True)
        originals = [self.world(b) for b in bodies]
        pair_domain = self.domain(originals[:2])
        poses = [list(b.getGlobalPlacement().toMatrix().A) for b in bodies]
        paths = [(b.BasePath, b.BasePath.Shape.hashCode()) for b in bodies]
        ctrl = am.add_auto_miter_joint(bodies, joint_mode='FirstTwoPriority')
        self.valid(bodies)
        for i in (0, 1):
            result = self.world(bodies[i])
            actual = result.common(pair_domain)
            expected = pair[i].common(pair_domain)
            self.assertLess(actual.cut(expected).Volume+expected.cut(actual).Volume, 1e-3)
            record = json.loads(bodies[i].Tip.ProcessData)['operations'][-1]
            actual, expected = record['seams'][0], pair_records[i]['seams'][0]
            self.assertLess((App.Vector(*actual['inward'])-App.Vector(*expected['inward'])).Length, 1e-6)
            self.assertLess(abs((App.Vector(*actual['point'])-App.Vector(*expected['point'])).dot(
                App.Vector(*expected['inward']))), 1e-6)
        a, b = (self.world(body) for body in bodies[:2])
        normal = App.Vector(1, -1, 0).normalize()
        contact = 0.
        for fa in a.Faces:
            if not isinstance(fa.Surface, Part.Plane) or fa.normalAt(0, 0).dot(normal)<1-1e-7:
                continue
            self.assertTrue(all(abs(v.Point.x-v.Point.y-52.0638)<1e-5 for v in fa.Vertexes))
            for fb in b.Faces:
                if isinstance(fb.Surface, Part.Plane) and fb.normalAt(0, 0).dot(normal)<-1+1e-7:
                    contact += fa.common(fb).Area
        self.assertGreater(contact, 1.)
        # The old tier let ALU001 re-enter outside ALU002's stock and left
        # a 133 mm² reverse-facing cap at X=52.0638 near the joint.
        reverse_caps = [f for f in a.Faces if isinstance(f.Surface, Part.Plane)
                        and f.normalAt(0, 0).x<-.999 and f.CenterOfMass.x>30]
        self.assertLess(sum(f.Area for f in reverse_caps), 1e-5)
        for body, pose, (path, key) in zip(bodies, poses, paths):
            self.assertEqual(list(body.getGlobalPlacement().toMatrix().A), pose)
            self.assertEqual(path.Shape.hashCode(), key)
        reverse = [inputs[1], inputs[0], inputs[2]]
        results, _ = am.solve_joint(reverse, am._common_point(reverse, 1e-6),
                                    joint_mode='FirstTwoPriority', auto_ends=True)
        for result, body in zip(results, (bodies[1], bodies[0], bodies[2])):
            output = self.world(body)
            self.assertLess(result.cut(output).Volume+output.cut(result).Volume, 1e-3)
        volumes = [body.Tip.Shape.Volume for body in bodies]
        ctrl.JointMode = 'Equal'; self.doc.recompute()
        ctrl.JointMode = 'FirstTwoPriority'; self.doc.recompute()
        for body, volume in zip(bodies, volumes):
            self.assertAlmostEqual(body.Tip.Shape.Volume, volume, places=4)
        names = [body.Name for body in bodies]
        path = str(TEMP/'FirstTwoPriorityRoundtrip.FCStd')
        self.doc.saveAs(path)
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(path)
        self.doc.recompute()
        bodies = [self.doc.getObject(name) for name in names]
        self.valid(bodies)
        for body, volume in zip(bodies, volumes):
            self.assertAlmostEqual(body.Tip.Shape.Volume, volume, places=4)

    def test_three_noncoincident_paths_only_change_shared_end_stock(self):
        bodies = self.fixture()
        originals = [self.world(b) for b in bodies]
        poses = [list(b.getGlobalPlacement().toMatrix().A) for b in bodies]
        paths = [(b.BasePath, b.BasePath.Shape.hashCode()) for b in bodies]
        ctrl = am.add_auto_miter_joint(bodies)
        self.assertEqual(ctrl.ErrorMsg, '')
        self.valid(bodies)
        shared = self.domain(originals)
        for body, original, pose, (path, key) in zip(bodies, originals, poses, paths):
            self.assertEqual(list(body.getGlobalPlacement().toMatrix().A), pose)
            self.assertEqual(path.Shape.hashCode(), key)
            output = self.world(body)
            self.assertLess(output.cut(original).cut(shared).Volume, 1e-3)
            self.assertLess(original.cut(output).cut(shared).Volume, 1e-3)
        reverse = list(reversed(ctrl.Inputs))
        results, _ = am.solve_joint(reverse, am._common_point(reverse, 1e-6), auto_ends=True)
        for result, body in zip(results, reversed(bodies)):
            output = self.world(body)
            self.assertLess(result.cut(output).Volume+output.cut(result).Volume, 1e-3)
        generation = ctrl.Generation
        with patch.object(am, 'solve_joint', side_effect=AssertionError('Idle recompute repeated joint solve')):
            self.doc.recompute()
        self.assertEqual(ctrl.Generation, generation)
        path = str(TEMP/'OffsetThreeMiter.FCStd')
        names = [b.Name for b in bodies]
        self.doc.saveAs(path)
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(path)
        self.doc.recompute()
        self.valid([self.doc.getObject(n) for n in names])

    def test_priority_and_clearance_keep_remote_stock_and_manual_point_is_strict(self):
        profile = rectangle_profil(self.doc, 10, 12)
        bodies = []
        for end in ((100, 0, 0), (0, 100, 0), (0, 0, 100)):
            path = self.doc.addObject('Part::Feature', 'Line')
            path.Shape = Part.makeLine(App.Vector(), App.Vector(*end))
            bodies.append(create_body(path, profile))
        inputs = [b.Tip for b in bodies]
        for mode in am.MODES:
            for clearance in (0, 1, -1):
                with self.subTest(mode=mode, clearance=clearance):
                    results, _ = am.solve_joint(inputs, App.Vector(), joint_mode=mode, clearance=clearance)
                    self.assertTrue(all(s.isValid() and len(s.Solids)==1 for s in results))
                    overlaps = [a.common(b).Volume for a,b in itertools.combinations(results,2)]
                    self.assertTrue(all(v<1e-4 for v in overlaps) if clearance>=0 else any(v>1e-4 for v in overlaps))
                    for result, source, end in zip(results, inputs, ((1,0,0),(0,1,0),(0,0,1))):
                        slab = Part.makeBox(40, 40, 10, App.Vector(-20, -20, 90))
                        slab.Placement = App.Placement(App.Vector(), App.Rotation(App.Vector(0,0,1), App.Vector(*end)))
                        original = placed(source.Shape, source.getParentGeoFeatureGroup().getGlobalPlacement())
                        self.assertAlmostEqual(result.common(slab).Volume, original.common(slab).Volume, places=5)
        with self.assertRaises(ValueError):
            am.add_auto_miter_joint(bodies, joint_point=App.Vector(1, 2, 3))

    def test_nonintersecting_extended_stock_is_rejected_without_moving_inputs(self):
        bodies = self.fixture()
        bodies[2].MapMode = 'Deactivated'
        bodies[2].Placement.Base.x += 1000
        self.doc.recompute()
        pose = tuple(bodies[2].Placement.toMatrix().A)
        names = [o.Name for o in self.doc.Objects]
        with self.assertRaisesRegex(ValueError, 'common stock'):
            am.add_auto_miter_joint(bodies)
        self.assertEqual(tuple(bodies[2].Placement.toMatrix().A), pose)
        self.assertEqual([o.Name for o in self.doc.Objects], names)
