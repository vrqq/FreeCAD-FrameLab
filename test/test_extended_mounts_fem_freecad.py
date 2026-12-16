"""Native geometric and FEM contracts for extended connectors, FreeCAD 1.1.4."""
import importlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import FreeCAD as App
import FreeCADGui as Gui
import Part
import ObjectsFem

from freecad.framelab.core import mechanics
from freecad.framelab.core.profil import rectangle_profil, create_profil
from freecad.framelab.core.vendor import link_vendor_asset
from freecad.framelab.core.mount_geometry import mounting_plans, pose
from freecad.framelab.core.transaction import finish_transaction
from freecad.framelab.dev.spike_ALUAutoMount import create_fixture
from freecad.framelab.dev.spike_ExtendedMounts import angular_fixture
from freecad.framelab.post_feature import alu_auto_mount as am
from freecad.framelab.gui.mount_panel import MountPanel

TEMP = Path(__file__).resolve().parents[1]/'freecad/framelab/dev/temp'


class ExtendedMountTests(unittest.TestCase):
    def setUp(self):
        self.previous = App.ActiveDocument
        self.doc = None

    def fixture(self, *, corner=False, angle=None, bosch=False):
        if self.doc:
            App.closeDocument(self.doc.Name)
        if angle:
            self.doc, self.assembly, self.bodies = angular_fixture(angle)
        else:
            paths = (((0, 0, 10), (80, 0, 10)), ((0, 0, -80), (0, 0, 0))) if corner else None
            self.doc, self.assembly, self.bodies = create_fixture('ExtendedTest', paths=paths,
                profil_id='bosch/3842993694' if bosch else 'apas/ALU_P6_2020')
        return self.bodies

    def tearDown(self):
        if Gui.Control.activeDialog():
            Gui.Control.closeDialog()
        if self.doc:
            finish_transaction(self.doc, abort=True)
            App.closeDocument(self.doc.Name)
        if self.previous and self.previous.Name in App.listDocuments():
            App.setActiveDocument(self.previous.Name)

    def clean(self):
        self.doc.recompute()
        self.assertEqual([(o.Name, o.State) for o in self.doc.Objects if 'Touched' in o.State or 'Invalid' in o.State], [])
        for obj in self.doc.Objects:
            obj.OutListRecursive

    def solved(self, ctrl):
        self.assertEqual(self.assembly.solve(), 0)
        self.doc.recompute()
        self.assertEqual(ctrl.ErrorMsg, '')
        for joint in ctrl.Listener:
            self.assertFalse(joint.Suppressed)
            a = joint.Reference1[0].getGlobalPlacement().multiply(joint.Placement1)
            b = joint.Reference2[0].getGlobalPlacement().multiply(joint.Placement2)
            self.assertLess((a.Base-b.Base).Length, 1e-6)
            self.assertLess(a.Rotation.inverted().multiply(b.Rotation).Angle, 1e-6)
        connector = ctrl.Arg.Connector.Shape.transformed(pose(json.loads(ctrl.Arg.Plan)['connector_pose']).toMatrix(), True)
        for source in ctrl.Arg.Inputs:
            stock = source.Shape.transformed(source.getParentGeoFeatureGroup().getGlobalPlacement().toMatrix(), True)
            self.assertLess(connector.common(stock).Volume, 1e-6)

    def test_l_side_plate_both_sides_corner_and_middle_all_positions(self):
        for corner in (False, True):
            self.fixture(corner=corner)
            asset = link_vendor_asset('framelab/LPlate_P6', self.doc)
            plans = mounting_plans(self.bodies, asset)
            self.assertEqual(len(plans), 2 if corner else 4)
            ctrl = am.add_alu_auto_mount(self.bodies, 'framelab/LPlate_P6', fasteners={
                'Slot'+str(i): ('framelab/TBolt_M6x16', 'framelab/Nut_M6') for i in (1, 2)})
            for position in plans:
                am.update_alu_auto_mount(ctrl, position=position)
                self.assertEqual(len(ctrl.Listener), 5)
                self.solved(ctrl)
            self.clean()

    def test_inner_r_corner_uses_available_finite_slot(self):
        self.fixture(corner=True, bosch=True)
        ctrl = am.add_alu_auto_mount(self.bodies, 'bosch/3842535575')
        self.assertEqual(len(ctrl.Listener), 2)
        self.solved(ctrl); self.clean()

    def test_l_plate_flush_corner_and_reversed_first_path(self):
        for start, end in (((-10, 0, 10), (80, 0, 10)), ((80, 0, 10), (-10, 0, 10))):
            if self.doc:
                App.closeDocument(self.doc.Name)
            self.doc, self.assembly, self.bodies = create_fixture('FlushCorner',
                paths=((start, end), ((0, 0, -80), (0, 0, 0))))
            ctrl = am.add_alu_auto_mount(self.bodies, 'framelab/LPlate_P6')
            self.solved(ctrl); self.clean()

    def test_45_and_135_external_brackets_with_real_fasteners(self):
        for angle in (45, 135):
            self.fixture(angle=angle)
            ctrl = am.add_alu_auto_mount(self.bodies, f'framelab/Bracket{angle}_P6', fasteners={
                'leg_'+str(i): ('bosch/example-m4x8', 'bosch/3842523135') for i in (1, 2)})
            self.assertEqual(len(ctrl.Listener), 5)
            self.solved(ctrl); self.clean()
            asset = ctrl.Arg.Connector.Asset
            self.assertTrue(asset.Shape.isValid())
            self.assertEqual(len(asset.Shape.Solids), 1)

    def test_angle_mismatch_is_rejected_without_partial_outputs(self):
        self.fixture(angle=135)
        count = len(self.doc.Objects)
        with self.assertRaisesRegex(ValueError, 'angle'):
            am.add_alu_auto_mount(self.bodies, 'framelab/Bracket45_P6')
        self.assertEqual(len(self.doc.Objects), count)
        self.clean()

    def test_profiles_both_horizontal_and_assembly_rotation(self):
        self.fixture()
        self.assembly.Placement = App.Placement(App.Vector(17, -25, 9), App.Rotation(App.Vector(1, 0, 0), 90))
        self.doc.recompute()
        for body in self.bodies:
            a, b = body.Tip.Proxy.path_endpoints(body.Tip)
            self.assertAlmostEqual(a.z, b.z)
        ctrl = am.add_alu_auto_mount(self.bodies, 'framelab/LPlate_P6')
        self.solved(ctrl)
        self.assembly.Placement.Rotation = App.Rotation(App.Vector(1, 2, 3), 38)
        self.doc.recompute()
        self.solved(ctrl); self.clean()

    def test_panel_uses_neutral_profile_labels(self):
        self.fixture()
        panel = MountPanel(bodies=self.bodies)
        labels = [panel.layout.labelForField(combo).text() for combo in (panel.crossbar, panel.stem)]
        self.assertEqual(labels, ['型材 1 / Profile 1', '型材 2 / Profile 2'])
        panel.reject()

    def test_rectangle_integrals_units_centroid_and_live_section(self):
        self.doc = App.newDocument('SectionMechanics')
        source = self.doc.addObject('Part::Feature', 'SectionSource')
        source.Shape = Part.makePlane(20, 10, App.Vector(5, 7, 0))
        profil = create_profil(self.doc, source)
        self.assertAlmostEqual(profil.SectionArea.Value, 200)
        self.assertAlmostEqual(profil.Ixx.Value, 20*10**3/12)
        self.assertAlmostEqual(profil.Iyy.Value, 10*20**3/12)
        self.assertAlmostEqual(profil.Ixy.Value, 0)
        self.assertAlmostEqual(profil.WxPositive.Value, 20*10**2/6)
        self.assertAlmostEqual(profil.SectionCentroid.x, 15)
        self.assertEqual(profil.Ixx.Unit, App.Units.Quantity('1 cm^4').Unit)
        source.Shape = Part.makePlane(40, 10)
        self.doc.recompute()
        self.assertAlmostEqual(profil.SectionArea.Value, 400)
        self.assertAlmostEqual(profil.Iyy.Value, 10*40**3/12)
        with patch.object(mechanics, 'section_properties', wraps=mechanics.section_properties) as integrate:
            self.doc.recompute()
            self.assertEqual(integrate.call_count, 0)
        self.clean()

    def test_vendor_values_remain_separate_and_bosch_fem_values_are_direct(self):
        self.fixture()
        profil = self.bodies[0].Group[0].Profil
        self.assertAlmostEqual(profil.ReportedIxx.Value, 9400)
        self.assertGreater(abs(profil.Ixx.Value/profil.ReportedIxx.Value-1), .2)
        self.assertTrue(json.loads(profil.SectionAudit)['warning'])
        self.assertEqual(profil.ReportedLinearMass.Unit, App.Units.Quantity('1 kg/m').Unit)
        self.assertEqual(profil.getTypeIdOfProperty('SectionArea'), 'App::PropertyArea')
        self.assertEqual(profil.getTypeIdOfProperty('WxPositive'), 'App::PropertyVolume')
        self.assertFalse(hasattr(profil, 'Density'))
        with self.assertRaisesRegex(ValueError, 'unknown'):
            mechanics.create_fem_material(self.bodies[0])
        bosch = link_vendor_asset('bosch/3842993694', self.doc)
        self.assertAlmostEqual(bosch.ReportedArea.Value, 160)
        self.assertAlmostEqual(bosch.ReportedLinearMass.getValueAs('kg/m').Value, .4)
        self.assertAlmostEqual(bosch.Area.Value, 160)
        self.assertAlmostEqual(bosch.Ix.Value, 7000)
        self.assertAlmostEqual(bosch.Iy.Value, 7000)
        self.assertAlmostEqual(bosch.Density.getValueAs('kg/m^3').Value, 2700)
        self.assertAlmostEqual(bosch.LinearDensity.getValueAs('kg/m').Value, .4)
        self.assertIn("Young's modulus", bosch.MaterialStatus)
        with self.assertRaisesRegex(ValueError, 'unknown'):
            mechanics.material_dictionary(bosch)

    def test_unsymmetric_section_preserves_centroidal_product_of_inertia(self):
        self.doc = App.newDocument('UnsymmetricSection')
        face = Part.Face(Part.makePolygon([App.Vector(), App.Vector(20, 0, 0),
                         App.Vector(0, 10, 0), App.Vector()]))
        profil = create_profil(self.doc, face)
        self.assertAlmostEqual(profil.Ixy.Value, -20**2*10**2/72)
        self.assertNotAlmostEqual(profil.WxPositive.Value, profil.WxNegative.Value)
        self.clean()

    def test_hardware_mass_material_and_native_fem_roundtrip(self):
        self.fixture(bosch=True)
        ctrl = am.add_alu_auto_mount(self.bodies, 'bosch/3842523511')
        asset = ctrl.Arg.Connector.Asset
        self.assertAlmostEqual(asset.ReportedMass.Value, .013)
        self.assertEqual(asset.getTypeIdOfProperty('ReportedMass'), 'App::PropertyMass')
        mechanics.set_material(asset, name='Explicit hardware test', youngs_modulus='200 GPa',
            poisson_ratio=.3, density='7800 kg/m^3', source='Explicit test inputs, not a Bosch material claim')
        body = ctrl.Arg.Connector.getParentGeoFeatureGroup()
        material, solid = mechanics.create_fem_material(body)
        self.assertAlmostEqual(solid.Shape.Volume, asset.Shape.Volume)
        path = str(TEMP/'HardwareFEMRoundtrip.FCStd')
        names = asset.Name, body.Name
        self.doc.recompute(); self.doc.saveAs(path)
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(path)
        asset, body = [self.doc.getObject(n) for n in names]
        self.assertEqual(asset.AssetVolume.Unit, App.Units.Quantity('1 mm^3').Unit)
        self.assertEqual(asset.Density.Unit, App.Units.Quantity('1 kg/m^3').Unit)
        self.assertEqual(mechanics.material_dictionary(asset)['Density'], '7800 kg/m^3')
        self.clean()

    def material(self):
        profil = self.bodies[0].Group[0].Profil
        mechanics.set_material(profil, name='Al development input', youngs_modulus='70 GPa', poisson_ratio=.33,
                               density='2700 kg/m^3', source='Explicit test inputs, not vendor-certified')
        return profil

    def test_material_units_reject_bad_dimensions_and_nonfinite_inputs(self):
        self.fixture()
        profil = self.bodies[0].Group[0].Profil
        for young, density, nu in [('70 mm', '2700 kg/m^3', .33), ('70 GPa', '1 kg/m', .33),
                                   ('70 GPa', '2700 kg/m^3', .5), ('70 GPa', '2700 kg/m^3', float('nan'))]:
            with self.assertRaises(ValueError):
                mechanics.set_material(profil, name='Bad', youngs_modulus=young, density=density, poisson_ratio=nu, source='test')
        self.assertFalse(hasattr(profil, 'Density'))

    def test_fem_native_material_live_solids_output_vertices_filtered_roundtrip(self):
        self.fixture()
        ctrl = am.add_alu_auto_mount(self.bodies, 'framelab/LPlate_P6')
        profil = self.material()
        analysis = ObjectsFem.makeAnalysis(self.doc, 'Analysis')
        material, solid = mechanics.create_fem_material(self.bodies[0], analysis=analysis)
        self.assertEqual(material.Proxy.Type, 'Fem::MaterialCommon')
        self.assertEqual(material.Category, 'Solid')
        self.assertIn(material, analysis.Group)
        self.assertEqual(material.References, [(solid, ('Solid1',))])
        self.assertAlmostEqual(App.Units.Quantity(material.Material['YoungsModulus']).getValueAs('MPa').Value, 70000)
        self.assertAlmostEqual(App.Units.Quantity(material.Material['Density']).getValueAs('kg/m^3').Value, 2700)
        self.assertLess(len(solid.Shape.Vertexes), len(self.bodies[0].Tip.Shape.Vertexes))
        original = solid.Shape.Volume
        self.doc.getObject('ALU1Path').Shape = Part.makeLine(App.Vector(-80, 0, 10), App.Vector(80, 0, 10))
        self.doc.recompute()
        self.assertGreater(solid.Shape.Volume, original)
        self.assembly.Placement = App.Placement(App.Vector(15, 30, 70), App.Rotation(App.Vector(1, 2, 3), 42))
        self.doc.recompute()
        expected = self.bodies[0].Tip.Shape.Solids[0].transformed(self.bodies[0].getGlobalPlacement().toMatrix(), True)
        self.assertLess((solid.Shape.CenterOfMass-expected.CenterOfMass).Length, 1e-6)
        path = str(TEMP/'ExtendedFEMRoundtrip.FCStd')
        self.doc.recompute(); self.doc.saveAs(path)
        names = profil.Name, material.Name, solid.Name
        App.closeDocument(self.doc.Name)
        self.doc = App.openDocument(path)
        profil, material, solid = [self.doc.getObject(n) for n in names]
        self.assertEqual(profil.Ixx.Unit, App.Units.Quantity('1 mm^4').Unit)
        self.assertEqual(profil.Density.Unit, App.Units.Quantity('1 kg/m^3').Unit)
        self.assertEqual(material.References, [(solid, ('Solid1',))])
        self.doc.recompute()
        self.assertTrue(solid.Shape.isValid())
        self.clean()
