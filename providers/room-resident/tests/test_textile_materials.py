"""Cross-language SI material, persistence and physical calibration checks."""
from copy import deepcopy
import json
import math
from pathlib import Path
import subprocess
import unittest

import textile_materials as tm
import textiles

ROOT = Path(__file__).resolve().parents[1]


class MaterialTests(unittest.TestCase):
    def test_generated_data_matches_every_supply(self):
        self.assertEqual((ROOT/'web/textile_presets.js').read_text(), tm.browser_module())
        for key, data in tm.MATERIALS.items():
            self.assertEqual(tm.compose(key, {}), data)
            fresh = textiles.material(dict(material=key))
            fresh['response']['bending'][0][0] = 0
            self.assertGreater(data['response']['bending'][0][0], 0)
            self.assertEqual(fresh['provenance']['default'], 'assumed')

    def test_add_new_family_without_legacy_coefficients(self):
        c = dict(family='new interlock', threadsPerMetre=[1150,900], diameterM=[.0003,.0002],
                 linearDensityTex=[18,21], yarnModulusPa=[8e8,7e8], fibres={'linen':.6,'cotton':.4},
                 twistPerMetre=[600,500], crimp=[.1,.07], packing=.7, porosity=.4,
                 structure='two needle beds', repeat=[[1,0],[0,1]])
        p = dict(density=.22, thickness=.0007, roughness=.5, construction=c,
                 response=deepcopy(tm.MATERIALS['jersey']['response']))
        p['response']['membrane'] = tm.symmetric(300,250,14,30,-6,4)
        state = {}
        textiles.supply(state, dict(kind='panel',material='sample',properties=p))
        m = state['textiles']['pieces'][0]['material']
        self.assertEqual(m['construction'], c)
        self.assertEqual(m['response'], p['response'])
        self.assertNotIn('warp', m)
        for k,v in [('porosity',1.5),('diameterM',[0,.0002]),('fibres',{'wool':.9}),
                    ('repeat', [[0,1],[1]]),('crimp',[0,float('nan')]),('packing',True)]:
            with self.subTest(k=k), self.assertRaises(ValueError):
                tm.compose('other',dict(p,construction={**c,k:v}))
        with self.assertRaises(ValueError):
            tm.compose('other',dict(p,provenance={'default':'measured'}))
        custom=tm.compose('other',dict(p,provenance=dict(default='assumed',measured=['density'],
                          source='coupon a',uncertainty='±1 g/m²')))
        self.assertEqual(custom['provenance']['reportedBy'],'owner')

    def test_reject_invalid_energy_and_dissipation(self):
        # The second matrix is positive definite in tension, indefinite when
        # the two axial terms are weakened for compression.
        for field,value in [('membrane',tm.symmetric(1,1,1,2)), ('membrane',tm.symmetric(1,1,1,.7)),
                            ('membrane',tm.symmetric(1,1,1,.4,.4,-.4)), ('bending',tm.symmetric(1,1,0)),
                            ('bending',[[1,2,0],[3,1,0],[0,0,1]]),('viscosity',-1),
                            ('compression',[.3,.1,.4]),('relaxationFraction',1),('hardening',[0,-1,0]),
                            ('relaxationTime',0),('drag',float('inf')),('kineticFriction',1.2)]:
            r = dict(tm.MATERIALS['cotton']['response'], **{field:value})
            with self.subTest(field=field,value=value), self.assertRaises(ValueError):
                textiles.material(dict(properties={'response':r}))

    def test_legacy_nonmutating_and_consistent_in_browser(self):
        for name in ('cotton','old custom'):
            fields = dict(tm.LEGACY['cotton'], warp=.3, bend=.04, damping=.07, friction=.71)
            old = dict(fields,name=name,color='#112233',pattern='check')
            js = """
import fs from 'node:fs';
import {resolveMaterial} from './web/textile_presets.js';
const before=JSON.parse(fs.readFileSync(0,'utf8'));
const mat=resolveMaterial(before);
console.log(JSON.stringify([before,mat.response]));
"""
            a = subprocess.check_output(['node','--input-type=module','-e',js],cwd=ROOT,
                                        input=json.dumps(old),text=True)
            unchanged, resolved = json.loads(a)
            self.assertEqual(old,unchanged)
            expected = tm.compose(name,fields)['response']
            for k in expected:
                if isinstance(expected[k],float):
                    self.assertAlmostEqual(resolved[k],expected[k])
                else:
                    self.assertEqual(resolved[k],expected[k])
            self.assertAlmostEqual(math.exp(-resolved['drag']/45),.93)

    def test_kes_fit_memoryless_control_and_transfer_to_other_axis(self):
        output = subprocess.check_output(['node','benchmarks/textile_calibration.mjs'],cwd=ROOT,text=True)
        rows = {x['name']:x['directions'] for x in map(json.loads,output.splitlines())}
        self.assertEqual(set(tm.KES),set(rows))
        for name,pair in rows.items():
            self.assertEqual([q['axis'] for q in pair],['warp','weft'])
            for q in pair:
                self.assertAlmostEqual(q['peakNPerM'],500)
                self.assertLess(abs(q['integralErrorJm2']),.00015)
                self.assertLess(abs(q['workJm2']/q['targetWorkJm2']-1),.0011)
                self.assertAlmostEqual(q['bendingNm'],q['targetBendingNm'],places=12)
                self.assertAlmostEqual(q['shearNPerM'],sum(r['targetShearNPerM'] for r in pair)/2)
                errors = []
                for row in q['coupons']:
                    self.assertLess(abs(row['peakNPerM']-500),.00001)
                    self.assertLess(abs(row['shearNPerM']/q['shearNPerM']-1),.0005)
                    self.assertLess(row['spuriousMembraneJ'],1e-23)
                    errors.append(abs(row['bendingNm']/q['targetBendingNm']-1))
                self.assertLessEqual(errors[-1],.032)
                self.assertEqual(errors,sorted(errors,reverse=True))
                # Quantify the failure to capture RT. This is a diagnostic
                # regression, never an acceptance test for physical fidelity.
                self.assertAlmostEqual(q['recoveryErrorPoints'],100-q['targetReturnedPercent'])
                cyclic = q['cyclic']
                self.assertAlmostEqual(cyclic['peakNPerM'], 500)
                self.assertLess(abs(cyclic['errorPoints']), .001)
                self.assertGreater(cyclic['energyJm2']['softening'], 0)
                self.assertAlmostEqual(cyclic['energyJm2']['stored'], 0)
                self.assertLess(abs(cyclic['loading']-cyclic['returned']-
                                    cyclic['energyJm2']['softening']), .0003)
                self.assertLess(abs(q['transfer']['errorPoints']), 5)
                self.assertGreater(abs(q['transfer']['errorPoints']), 2)
        with self.assertRaises(ValueError):
            tm.fit_loading(.08,.49,500)

    def test_passive_tensile_history_and_material_edit(self):
        with self.assertRaises(ValueError):
            tm.fit_tensile_softening(.64, .01)
        for bad in ([-.1, .4], [.1, 1], [.1], [True, 0]):
            with self.assertRaises(ValueError):
                tm.check_response(dict(tm.MATERIALS['kes_plain']['response'], tensileSoftening=bad))
        # A positive virgin/negative unloading tangent must not be admitted.
        with self.assertRaisesRegex(ValueError, 'unloading'):
            tm.check_response(dict(tm.MATERIALS['kes_plain']['response'],
                                   membrane=tm.symmetric(1, 1, 1, .35)))
        with self.assertRaisesRegex(ValueError, 'memory'):
            tm.check_response(dict(tm.MATERIALS['kes_plain']['response'], relaxationFraction=.1))
        s = {}
        textiles.supply(s, dict(kind='panel', material='cotton'))
        piece = s['textiles']['pieces'][0]
        piece['relaxedStrain'] = [.03, -.02, .002]
        def change(key):
            textiles.supply(s, dict(kind='material', id=piece['id'], material=key))
            return s['textiles']['pieces'][0]
        piece = change('kes_plain')
        self.assertNotIn('relaxedStrain', piece)
        self.assertEqual(piece['inactiveStrain'], [.03, -.02, .002])
        piece['relaxedStrain'] = [.08, .13, 0]
        piece = change('jersey')
        self.assertEqual(piece['relaxedStrain'], [.03, -.02, .002])
        self.assertEqual(piece['inactiveStrain'], [.08, .13, 0])
        piece = change('kes_twill')
        self.assertEqual(piece['relaxedStrain'], [.08, .13, 0])
        self.assertEqual(piece['inactiveStrain'], [.03, -.02, .002])

    def test_thread_and_feed_are_physical_supply_properties(self):
        state = {}
        textiles.supply(state,dict(kind='kit',threadAxialN=8,threadStrengthN=9,stitchPitchM=.002))
        tools={t['kind']:t for t in state['textiles']['tools']}
        self.assertEqual(tools['needle']['threadStrengthN'],9)
        self.assertEqual(tools['machine']['threadAxialN'],8)
        self.assertEqual(tools['machine']['pitch'],.002)
        with self.assertRaises(ValueError):
            textiles.supply(state,dict(kind='needle',threadStrengthN=-1))
        with self.assertRaises(ValueError):
            textiles.supply(state,dict(kind='machine',stitchPitchM=float('nan')))

    def test_packet_history_and_tactile_estimates(self):
        s = {}
        textiles.supply(s,dict(kind='kit'))
        old = s['textiles']
        q = deepcopy(old)
        q['seq'] += 1
        q['observation'] = dict(touches=dict(left=dict(forceEstimateN=.15,slipM=.001,uncertainty='proxy')))
        m = q['pieces'][0]
        u,v = m['width'],m['length']
        p = [[0,0,0],[u,0,0],[u,0,v],[0,0,v]]
        m.update(root=m['id'],p=p,prev=p,uv=[[x,z] for x,y,z in p],faces=[[0,1,2],[2,3,0]],
                 mass=u*v*m['material']['density'],stepSeconds=1/45,relaxedStrain=[0,.1,0,0,.1,.4],
                 contactEstimate=dict(forceN=.23,model='impulse',uncertainty='unvalidated'))
        q['seams'] = [dict(id='seam-10',kind='stitch',tool=next(t['id'] for t in q['tools'] if t['kind']=='needle'),
                           a=dict(id=m['id'],uv=[0,0]),b=dict(id=m['id'],uv=[0,v]),strain=.01,
                           forceEstimateN=.02,spacingM=.003,stiffnessNPerM=2,strengthN=1)]
        self.assertTrue(textiles.validate(old,q))
        self.assertEqual(textiles.feedback(q)['joins']['seam-10'],.01)
        self.assertEqual(textiles.feedback(q)['seamMechanics']['seam-10']['forceEstimateN'],.02)
        self.assertEqual(textiles.feedback(q)['touches']['left']['slipM'],.001)
        self.assertEqual(textiles.observe(dict(textiles=q))['pieces'][0]['contactEstimate']['forceN'],.23)
        for row,k,v in [(m,'stepSeconds',0),(m,'relaxedStrain',[0]*3),(m,'relaxedStrain',[float('nan')]*6),
                        (m['contactEstimate'],'forceN',-1),(q['seams'][0],'strengthN',0),
                        (q['observation']['touches']['left'],'slipM',float('inf'))]:
            prior = row[k]
            row[k] = v
            self.assertFalse(textiles.validate(old,q))
            row[k] = prior
        m['material']['response']['hardening'][0] = -1
        self.assertFalse(textiles.validate(old,q))

    def test_offline_coupled_fit_known_synthetic_law(self):
        try:
            from benchmarks.fit_textile import fit
        except ModuleNotFoundError as exc:
            if exc.name == 'numpy':
                self.skipTest('NumPy is required by offline fitting only')
            raise
        # Mixed terms and both signs, with a withheld mixed load. These are
        # generated numerical checks, never evidence of physical calibration.
        inputs = [[.02,0,0],[0,.01,0],[0,0,.05],[.05,0,0],[0,.04,0],[0,0,-.1],[.03,.01,-.05]]
        data = dict(name='fixture',base='cotton',source='synthetic',membrane=[],bending=[])
        for i,(u,v,s) in enumerate(inputs):
            data['membrane'].append(dict(strain=[u,v,s],
                resultantNPerM=[55*u+3*v-2*s+700*u**3,3*u+80*v+4*s+80*v**3,-2*u+4*v+16*s+40*s**3],
                sigma=[.01,.01,.02],holdout=i==6))
            data['bending'].append(dict(curvaturePerM=[u,v,s],
                momentN=[(5*u+v)*1e-6,(u+3*v)*1e-6,s*1e-6],sigma=[1e-9]*3,holdout=i==6))
        result = fit(data)
        response = result['supply']['properties']['response']
        self.assertAlmostEqual(response['membrane'][2][0],-2)
        self.assertAlmostEqual(response['membrane'][0][1],3)
        self.assertAlmostEqual(response['bending'][1][0],1e-6)
        self.assertAlmostEqual(response['hardening'][0],700)
        for group in result['diagnostics'].values():
            self.assertEqual(group['holdout']['components'],3)
            self.assertLess(group['holdout']['rmsSigma'],1e-9)
        textiles.supply({},result['supply'])
        with self.assertRaises(ValueError):
            fit(dict(data,membrane=data['membrane'][:3]))
