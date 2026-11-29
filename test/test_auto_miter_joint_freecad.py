"""Only AutoMiterJoint regressions; run inside FreeCAD with real APAS sections."""

import itertools
import json
import math
from pathlib import Path
import unittest

import FreeCAD as App
import Part

from freecad.framelab.core import create_body, link_vendor_asset, add_miter, move_feature
from freecad.framelab.core.transaction import finish_transaction
from freecad.framelab.post_feature.auto_miter_joint import add_auto_miter_joint, MODES

TEMP = Path(__file__).resolve().parents[1] / 'freecad/framelab/dev/temp'


class AutoMiterTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.doc = App.newDocument('AutoMiterTest')
        self.doc.UndoMode = 1

    def tearDown(self):
        if self.doc.Name in App.listDocuments():
            finish_transaction(self.doc, abort=True)
            App.closeDocument(self.doc.Name)
        if self.previous and self.previous.Name in App.listDocuments():
            App.setActiveDocument(self.previous.Name)

    def members(self, directions=((1, 0, 0), (0, 1, 0), (0, 0, 1)), *, ends=(False, False, False),
                world=None, scopes=False):
        result = []
        for index, (model, direction) in enumerate(zip(('2020', '2040', '2020'), directions)):
            line = self.doc.addObject('Part::Feature', 'Line')
            start, finish = App.Vector(), App.Vector(*direction)
            finish.normalize(); finish *= 120
            if ends[index]:
                start, finish = finish, start
            line.Shape = Part.makeLine(start, finish)
            parent = None
            if scopes:
                parent = self.doc.addObject('App::Part', 'Scope')
                parent.addObject(line)
                parent.Placement = world
            body = create_body(line, link_vendor_asset('apas/ALU_P6_' + model, self.doc), parent=parent)
            if world and not scopes:
                body.MapMode = 'Deactivated'
                body.Placement = world.multiply(body.Placement)
            result.append(body.Tip)
        self.doc.recompute()
        return result

    def outputs(self, inputs):
        return [f.getParentGeoFeatureGroup().Tip for f in inputs]

    def world_shape(self, feature):
        shape = feature.Shape.copy()
        shape.Placement = feature.getParentGeoFeatureGroup().getGlobalPlacement().multiply(shape.Placement)
        return shape

    def valid(self, controller, outputs):
        self.assertEqual(controller.ErrorMsg, '')
        for output in outputs:
            self.assertEqual(output.ErrorMsg, '')
            self.assertTrue(output.Shape.isValid())
            self.assertEqual(len(output.Shape.Solids), 1)
            self.assertGreater(output.Shape.Volume, 0)

    def assert_seams(self, outputs, gap=0, exact_distance=True):
        for a, b in itertools.combinations(map(self.world_shape, outputs), 2):
            if gap < 0:
                self.assertGreater(a.common(b).Volume, 1e-3)
            else:
                self.assertLess(a.common(b).Volume, 1e-4)
                if exact_distance:
                    self.assertAlmostEqual(a.distToShape(b)[0], gap, places=4)
                else:
                    self.assertGreater(a.distToShape(b)[0], 1e-5)

    def test_three_apas_members_all_joint_modes(self):
        inputs = self.members()
        ctrl = add_auto_miter_joint(inputs)
        outputs = self.outputs(inputs)
        volumes = {}
        for mode in MODES:
            ctrl.JointMode = mode
            self.doc.recompute()
            self.valid(ctrl, outputs)
            self.assert_seams(outputs)
            volumes[mode] = [o.Shape.Volume for o in outputs]
            for f, o in zip(inputs, outputs):
                self.assertEqual(o.BaseFeature, f)
                self.assertEqual(o.Controller, ctrl)
                self.assertEqual(json.loads(o.ProcessData)['operations'][-1]['joint_mode'], mode)
        self.assertGreater(volumes['FirstPriority'][0], volumes['Equal'][0])
        self.assertLess(volumes['FirstPriority'][1], volumes['Equal'][1])
        self.assertLess(volumes['FirstPriority'][2], volumes['Equal'][2])
        self.assertGreater(sum(volumes['FirstTwoPriority'][:2]), sum(volumes['Equal'][:2]))
        self.assertLess(volumes['FirstTwoPriority'][2], volumes['Equal'][2])
        # The two 2020 members are interchangeable in Equal mode.
        self.assertAlmostEqual(volumes['Equal'][0], volumes['Equal'][2], places=4)

    def test_equal_end_cap_fills_bisectors_and_preserves_bores(self):
        inputs = self.members()
        ctrl = add_auto_miter_joint(inputs)
        self.valid(ctrl, self.outputs(inputs))
        directions = [App.Vector(*v) for v in ((1, 0, 0), (0, 1, 0), (0, 0, 1))]
        for i, (source, output) in enumerate(zip(inputs, self.outputs(inputs))):
            normals = [(directions[i] - t).normalize() for j, t in enumerate(directions) if j != i]
            output_shape = self.world_shape(output)
            cap = [f for f in output_shape.Faces if f.normalAt(0, 0).dot(-directions[i]) > 1e-6]
            self.assertGreaterEqual(len(cap), 2)
            # Every outward face reaches one of the prescribed planes. No
            # truncated original cap is allowed to leave a missing wedge.
            for face in cap:
                self.assertTrue(any(all(abs(v.Point.dot(n)) < 1e-5 for v in face.Vertexes) for n in normals))
            projected_area = sum(f.Area * abs(f.normalAt(0, 0).dot(directions[i])) for f in cap)
            self.assertAlmostEqual(projected_area, source.Profil.Shape.Area, places=4)
            # Remote stock is unchanged, including the real DXF bores/slots.
            slab = Part.makeBox(300, 300, 10, App.Vector(-150, -150, 50))
            slab.Placement = App.Placement(App.Vector(), App.Rotation(App.Vector(0, 0, 1), directions[i]))
            self.assertAlmostEqual(output_shape.common(slab).Volume,
                                   self.world_shape(source).common(slab).Volume, places=4)

    def test_clearance_both_signs_in_all_modes(self):
        inputs = self.members()
        ctrl = add_auto_miter_joint(inputs)
        for mode in MODES:
            ctrl.JointMode, ctrl.Clearance = mode, 0
            self.doc.recompute()
            original = [self.world_shape(o) for o in self.outputs(inputs)]
            contacts = []
            for i, j in itertools.combinations(range(3), 2):
                candidates = []
                for a in original[i].Faces:
                    if not isinstance(a.Surface, Part.Plane):
                        continue
                    n = a.normalAt(0, 0)
                    for b in original[j].Faces:
                        if (isinstance(b.Surface, Part.Plane) and n.dot(b.normalAt(0, 0)) < -0.999999
                                and abs(n.dot(a.CenterOfMass - b.CenterOfMass)) < 1e-6):
                            area = a.common(b).Area
                            if area > 1e-5:
                                candidates.append((area, a, b))
                # A priority member can separate the other two so that they
                # meet only along an edge. Only actual face seams have two
                # opposing cutting planes whose offsets can be measured.
                if candidates:
                    _, a, b = max(candidates, key=lambda item: item[0])
                    contacts.extend(((i, a.CenterOfMass, a.normalAt(0, 0)),
                                     (j, b.CenterOfMass, b.normalAt(0, 0))))
            self.assertGreaterEqual(len(contacts), 4)
            for clearance in (1, -1):
                with self.subTest(mode=mode, clearance=clearance):
                    ctrl.Clearance = clearance
                    self.doc.recompute()
                    outputs = self.outputs(inputs)
                    self.valid(ctrl, outputs)
                    self.assert_seams(outputs, clearance, exact_distance=mode == 'Equal')
                    # Check the specified half-clearance movement on BOTH
                    # sides of real shared faces, rather than imposing a
                    # different global Euclidean-gap rule at exposed corners.
                    for index, point, normal in contacts:
                        faces = self.world_shape(outputs[index]).Faces
                        tangent = App.Vector(*json.loads(outputs[index].ProcessData)['operations'][-1]['inward_tangent'])
                        # On a priority member's outer sidewall a negative
                        # cutting allowance moves the plane outside stock.
                        # Tangent extension cannot create wider stock, so its
                        # physical sidewall remains and the mate overlaps it.
                        movement = (0 if clearance < 0 and abs(normal.dot(tangent)) < 1e-6
                                    else clearance / 2)
                        self.assertTrue(any(isinstance(f.Surface, Part.Plane)
                                            and normal.dot(f.normalAt(0, 0)) > .999999
                                            and abs(normal.dot(f.CenterOfMass - point) + movement) < 1e-5
                                            for f in faces), (mode, clearance, index, point, normal))

    def test_oblique_spatial_joint_mixed_ends_and_part_scopes(self):
        placement = App.Placement(App.Vector(83, -47, 29), App.Rotation(App.Vector(1, 2, 3), 37))
        inputs = self.members(((1, 0, 0), (.2, 1, 0), (.15, .25, 1)),
                             ends=(False, True, False), world=placement, scopes=True)
        ctrl = add_auto_miter_joint(inputs, joint_point=placement.Base)
        self.valid(ctrl, self.outputs(inputs))
        self.assert_seams(self.outputs(inputs))
        self.assertEqual([json.loads(o.ProcessData)['operations'][-1]['side'] for o in self.outputs(inputs)],
                         ['Start', 'End', 'Start'])
        # Moving just one assembly invalidates ALL coupled outputs, not only
        # the moved member. Restore it and every output must recover.
        parent = inputs[1].getParentGeoFeatureGroup().getParentGeoFeatureGroup()
        parent.Placement.Base += App.Vector(5, 0, 0)
        self.doc.recompute()
        self.assertTrue(ctrl.ErrorMsg)
        self.assertTrue(all(o.Shape.isNull() and o.ErrorMsg for o in self.outputs(inputs)))
        parent.Placement = placement
        self.doc.recompute()
        self.valid(ctrl, self.outputs(inputs))

    def test_body_transforms_and_upstream_change_propagation(self):
        placement = App.Placement(App.Vector(-30, 20, 45), App.Rotation(App.Vector(2, 1, 3), 23))
        inputs = self.members(world=placement)
        ctrl = add_auto_miter_joint(inputs)
        self.valid(ctrl, self.outputs(inputs))
        self.assertLess((ctrl.JointPoint - placement.Base).Length, 1e-6)
        before = [o.Shape.Volume for o in self.outputs(inputs)]
        generation = ctrl.Generation
        inputs[1].Profil = link_vendor_asset('apas/ALU_P6_2060', self.doc)
        self.doc.recompute()
        self.valid(ctrl, self.outputs(inputs))
        self.assertGreater(ctrl.Generation, generation)
        self.assertNotAlmostEqual(self.outputs(inputs)[1].Shape.Volume, before[1], places=3)
        self.assertAlmostEqual(inputs[1].Shape.Volume, inputs[1].Profil.Shape.Area * 120, places=4)
        self.assertEqual(json.loads(self.outputs(inputs)[1].ProcessData)['profil'], inputs[1].Profil.AssetId)
        # Recompute with no changes does not repeat the costly joint solver.
        generation = ctrl.Generation
        self.doc.recompute()
        self.assertEqual(ctrl.Generation, generation)

    def test_two_member_priority_order_and_equal_first_two(self):
        inputs = self.members()[:2]
        ctrl = add_auto_miter_joint(inputs)
        initial = [o.Shape.Volume for o in self.outputs(inputs)]
        ctrl.JointMode = 'FirstTwoPriority'; self.doc.recompute()
        for value, obj in zip(initial, self.outputs(inputs)):
            self.assertAlmostEqual(value, obj.Shape.Volume, places=5)
        ctrl.JointMode = 'FirstPriority'; self.doc.recompute()
        first = [o.Shape.Volume for o in self.outputs(inputs)]
        ctrl.MemberOrder = list(reversed(ctrl.MemberOrder)); self.doc.recompute()
        self.valid(ctrl, self.outputs(inputs))
        self.assertLess(self.outputs(inputs)[0].Shape.Volume, first[0])
        self.assertGreater(self.outputs(inputs)[1].Shape.Volume, first[1])

    def test_invalid_inputs_angles_and_transaction_rollback(self):
        inputs = self.members()
        names = [o.Name for o in self.doc.Objects]
        for values, params in ((inputs[:1], {}), ([inputs[0], inputs[0]], {}),
                               (inputs, {'joint_point': App.Vector(1, 2, 3)}),
                               (inputs, {'joint_mode': 'Unknown'}), (inputs, {'tolerance': -1})):
            with self.assertRaises(ValueError):
                add_auto_miter_joint(values, **params)
            self.assertEqual([o.Name for o in self.doc.Objects], names)
            self.assertEqual(self.outputs(inputs), inputs)
        line = inputs[1].getParentGeoFeatureGroup().BasePath
        inputs[1].ReferenceDirection = App.Vector(0, 0, 1)
        for degrees in (0, 5, 10, 170, 175, 180):
            angle = math.radians(degrees)
            line.Shape = Part.makeLine(App.Vector(), App.Vector(120 * math.cos(angle), 120 * math.sin(angle), 0))
            self.doc.recompute()
            with self.assertRaisesRegex(ValueError, 'angle'):
                add_auto_miter_joint(inputs)
            self.assertEqual([o.Name for o in self.doc.Objects], names)

    def test_restore_undo_and_cycle_rejection(self):
        inputs = self.members()
        inputs[0] = add_miter(inputs[0].getParentGeoFeatureGroup(), side='End')
        ctrl = add_auto_miter_joint(inputs)
        ctrl_name = ctrl.Name
        self.doc.undo()
        self.assertIsNone(self.doc.getObject(ctrl_name))
        self.assertEqual(self.outputs(inputs), inputs)
        self.doc.redo(); self.doc.recompute()
        ctrl = self.doc.getObject(ctrl_name)
        self.valid(ctrl, self.outputs(inputs))
        # Inputs follow each member's new predecessor after a move.
        joint = inputs[0].getParentGeoFeatureGroup().Tip
        move_feature(joint, 1)
        self.assertEqual(joint.BaseFeature, ctrl.Inputs[0])
        self.doc.recompute()
        self.valid(ctrl, [o for o in self.doc.Objects if getattr(o, 'FeatureType', '') == 'AutoMiterJoint'])
        expected = {o.Name: o.Shape.Volume for o in self.doc.Objects if getattr(o, 'FeatureType', '') == 'AutoMiterJoint'}
        self.doc.saveAs(str(TEMP / 'framelab_auto_miter_joint.FCStd'))
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(str(TEMP / 'framelab_auto_miter_joint.FCStd'))
        self.doc.recompute()
        ctrl = self.doc.getObject(ctrl_name)
        outputs = [self.doc.getObject(name) for name in expected]
        self.valid(ctrl, outputs)
        for output in outputs:
            self.assertAlmostEqual(output.Shape.Volume, expected[output.Name], places=4)
