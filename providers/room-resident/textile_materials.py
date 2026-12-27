"""Room textile definitions. SI except explicitly named construction units."""
import json
import math
from copy import deepcopy
from pathlib import Path

FIELDS = ('density','thickness','warp','weft','shear','bend','friction','damping','roughness')
LEGACY = {name:dict(zip(FIELDS,values)) for name,values in {
    'cotton':(.16,.00052,.92,.83,.49,.064,.48,.032,.83),
    'denim':(.42,.0012,.99,.95,.76,.24,.71,.043,.93),
    'silk':(.06,.00021,.84,.78,.29,.009,.18,.016,.34),
    'satin':(.12,.00038,.91,.76,.31,.028,.22,.021,.22),
    'jersey':(.18,.0007,.64,.34,.21,.025,.58,.048,.78),
    'elastane':(.21,.0006,.32,.22,.16,.016,.5,.057,.52),
    'knit':(.27,.0018,.55,.29,.18,.038,.64,.052,.89),
    'wardrobe':(.18,.0007,.64,.34,.21,.025,.58,.048,.78),
    'quilt':(.55,.020,.94,.94,.64,.05,.64,.026,.85),
}.items()}


def symmetric(a, b, shear, cross=0, us=0, vs=0):
    return [[a, cross, us], [cross, b, vs], [us, vs, shear]]


# Repeat rows are over/under appearance cues only, with loop motifs for knits.
# No mechanical stiffness, density or friction is inferred from a weave label.
PLAIN = [[1, 0], [0, 1]]
TWILL = [[1, 1, 0], [0, 1, 1], [1, 0, 1]]
SATIN = [[int(i != 2*j % 5) for i in range(5)] for j in range(5)]
JERSEY = [[1, 0, 0, 1], [0, 1, 1, 0], [1, 1, 1, 1]]
RIB = [[1, 1, 0, 0], [0, 1, 0, 1], [1, 1, 0, 0]]


def preset(key, family, repeat, counts, membrane, bending, hardening, compression, viscosity, relaxation, fraction):
    old = LEGACY[key]
    response = dict(membrane=symmetric(*membrane), bending=symmetric(*[x*1e-6 for x in bending]),
                    hardening=hardening, compression=[*compression, 1], viscosity=viscosity,
                    staticFriction=old['friction']*1.2, kineticFriction=old['friction'],
                    drag=round(-45*math.log1p(-old['damping']), 13), relaxationTime=relaxation, relaxationFraction=fraction)
    return dict(old, name=key, construction=dict(family=family, repeat=repeat, threadsPerMetre=counts),
                response=response, provenance=dict(default='assumed'))


# membrane [Cuu,Cvv,Css,Cuv,Cus,Cvs] in N/m, bending in µN m in
# the same component order, hardening [hu,hv,hs] in N/m. All provisional.
MATERIALS = {v['name']: v for v in [
    preset('cotton','plain',PLAIN,[2800,2200],[2700,1600,59,140],[7,5,2,1],[120000,75000,180],[.46,.4],.004,.25,.08),
    preset('denim','twill',TWILL,[3200,1700],[5500,3100,120,380,4,-3],[36,25,9,4],[380000,240000,420],[.6,.5],.006,.38,.12),
    preset('silk','plain',PLAIN,[4600,3600],[1700,1100,20,80],[1.2,.7,.28,.1],[46000,39000,95],[.39,.28],.002,.18,.06),
    preset('satin','satin',SATIN,[4200,3000],[2100,900,23,70,2,-1],[3,1.5,.9,.4],[84000,40000,125],[.42,.33],.003,.22,.08),
    preset('jersey','jersey',JERSEY,[1300,1500],[340,120,16,40],[4,2,.9,.4],[1500,840,65],[.42,.32],.007,.25,.18),
    preset('elastane','stretch knit',JERSEY,[1700,2100],[110,65,10,17],[2.4,1.5,.6,.2],[440,190,48],[.46,.44],.004,.14,.08),
    preset('knit','rib knit',RIB,[900,1250],[270,72,12,21],[8,3,1.5,.6],[1100,370,60],[.37,.25],.008,.32,.22),
    preset('wardrobe','jersey',JERSEY,[1300,1500],[340,120,16,40],[4,2,.9,.4],[1500,840,65],[.42,.32],.007,.25,.18),
    preset('quilt','quilted',PLAIN,[2600,2300],[3800,3300,90,300],[150,120,35,15],[125000,120000,315],[.5,.5],.009,.5,.22),
]}


# Jankoska & Demboski, 2017, Tables 1–2, DOI 10.35530/IT.068.01.1278.
# Direction order throughout is [warp, weft]. Keep raw quantities visible for
# audit. WT checks consistency. RT calibrates cyclic tensile work loss.
KES = {
    'kes_plain': dict(family='plain', repeat=PLAIN, gPerM2=200, countPerCm=[29, 20],
                      EM=[4.526, 14.828], LT=[.613, .598], WT=[6.93, 22.19],
                      RT=[65.65, 63.27], twoHB=[.029, .054], twoHG=[.773, 1.345],
                      twoHG5=[3.010, 3.110], B=[.077, .131], G=[1.143, 1.634], SMD=10.856),
    'kes_twill': dict(family='twill', repeat=TWILL, gPerM2=250, countPerCm=[35.4, 24.4],
                      EM=[3.198, 18.780], LT=[.746, .514], WT=[5.97, 24.13],
                      RT=[57.86, 62.07], twoHB=[.040, .096], twoHG=[.751, 1.587],
                      twoHG5=[2.370, 2.980], B=[.089, .188], G=[.820, 1.258], SMD=3.891),
}


def fit_loading(extension, linearity, peak):
    """Fit stress = C e + h e³ to peak and normalized work LT, in N/m."""
    if not (all(map(math.isfinite, (extension, linearity, peak))) and extension > 0 and .5 < linearity <= 1 and peak > 0):
        raise ValueError('Need positive extension and load and 0.5 < LT <= 1 for a stable cubic')
    return (2*linearity - 1)*peak/extension, 2*(1-linearity)*peak/extension**3


def fit_tensile_softening(linearity, resilience):
    """Both arguments are dimensionless fractions.

    On return from peak Q, blend the virgin stress with its product
    by (e/Q)^3. In units of peak force times peak strain, the loading
    work is LT/2 and the latter branch integrates to a/5 + b/7.
    """
    if not (.5 < linearity <= 1 and 0 < resilience <= 1):
        raise ValueError('Require 0.5 < LT <= 1 and 0 < RT <= 1')
    a = 2*linearity - 1
    loss = (1-resilience)/(1-(a/5+(1-a)/7)/(linearity/2))
    if not 0 <= loss < 1:
        raise ValueError('Measured return outside stable tensile softening range')
    return loss


def fit_kes(key, sample):
    # The tabulated cN/cm convention gives ~500 N/m from 2 WT/(EM LT).
    # See TEXTILE_MATERIALS.md for the gf/cm discrepancy on the graph.
    (cu, hu), (cv, hv) = [fit_loading(e/100, lt, 500) for e, lt in zip(sample['EM'], sample['LT'])]
    shear = sum(sample['G'])/2 * 180/math.pi
    bu, bv = [x*1e-4 for x in sample['B']]
    response = dict(membrane=symmetric(cu, cv, shear), hardening=[hu, hv, 0],
                    bending=symmetric(bu, bv, .25*math.sqrt(bu*bv)),
                    compression=[.5, .5, 1], viscosity=0, relaxationTime=.25,
                    relaxationFraction=0, drag=1.5, staticFriction=.52, kineticFriction=.4,
                    tensileSoftening=[fit_tensile_softening(lt, rt/100)
                                      for lt, rt in zip(sample['LT'], sample['RT'])])
    construction = dict(family=sample['family'], repeat=sample['repeat'],
                        threadsPerMetre=[100*x for x in sample['countPerCm']],
                        linearDensityTex=[36, 36], twistPerMetre=[700, 700],
                        structure='18 tex × 2, Z700/S700', fibres=['wool', 'PES', 'Lycra'],
                        surfaceRoughnessM=sample['SMD']*1e-6)
    provenance = dict(default='assumed', source='10.35530/IT.068.01.1278 Tables 1–2',
                      measured=['density','construction except repeat','bending uu,vv'],
                      inferred=['membrane diagonal','hardening u,v','tensileSoftening u,v'],
                      uncertainty='No replicate intervals given. See TEXTILE_MATERIALS.md for unit ambiguity.')
    return dict(name=key, density=sample['gPerM2']/1000, thickness=.0008,
                friction=.4, damping=round(-math.expm1(-1.5/45), 14), roughness=.76,
                response=response, construction=construction, provenance=provenance)


MATERIALS.update((key, fit_kes(key, sample)) for key, sample in KES.items())


def finite(x):
    try:
        return type(x) in (int, float) and math.isfinite(x)
    except OverflowError:
        return False


def require(condition, message):
    if not condition:
        raise ValueError(message)


def vector(v, n):
    return isinstance(v, list) and len(v) == n and all(finite(x) for x in v)


def check_matrix(matrix, name, factors=(1, 1, 1)):
    """Test normalized leading minors. Off-diagonal coupling survives compression."""
    require(isinstance(matrix, list) and len(matrix) == 3 and all(vector(row, 3) for row in matrix),
            f'{name} requires three rows of three finite values')
    require(all(matrix[i][j] == matrix[j][i] for i in range(3) for j in range(i)),
            f'{name} must be symmetric')
    diag = [matrix[i][i] * factors[i] for i in range(3)]
    message = f'{name} must be positive definite in tension and compression'
    require(all(d > 0 and math.isfinite(1/d) for d in diag), message)
    a, b, c = [matrix[i][j]/math.sqrt(diag[i])/math.sqrt(diag[j]) for i,j in [(0,1),(0,2),(1,2)]]
    require(max(abs(a), abs(b), abs(c)) < 1 and
            1 - a*a - b*b - c*c + 2*a*b*c > 1e-12, message)


def check_response(r):
    scalars = ('staticFriction','kineticFriction','viscosity','drag','relaxationFraction','relaxationTime')
    require(isinstance(r, dict) and set(r)-{'tensileSoftening'} == {*scalars,'membrane','bending','hardening','compression'},
            'Supply the complete response including both matrices, hardening, compression and dissipation')
    require(all(finite(r[k]) and r[k] >= 0 for k in scalars) and
            r['staticFriction'] >= r['kineticFriction'] and r['relaxationTime'] > 0 and
            r['relaxationFraction'] <= .9, 'Invalid friction, viscosity, drag or relaxation')
    comp = r['compression']
    require(vector(comp, 3) and all(0 < x <= 1 for x in comp) and comp[2] == 1,
            'Compression needs two ratios in (0,1] and a shear factor of 1')
    require(vector(r['hardening'], 3) and all(x >= 0 for x in r['hardening']),
            'Hardening needs three finite nonnegative weights')
    # Restoring the full tensile diagonal adds a positive semidefinite matrix.
    check_matrix(r['membrane'], 'membrane', comp)
    check_matrix(r['bending'], 'bending')
    if 'tensileSoftening' in r:
        loss = r['tensileSoftening']
        require(vector(loss, 2) and all(0 <= x < 1 for x in loss) and r['relaxationFraction'] == 0,
                'Use two tensile softening factors in [0,1) without exponential strain memory')
        # Check every mix of compression and the weakest unloading tangent.
        check_matrix(r['membrane'], 'unloading', [min(comp[i], 1-loss[i]) for i in range(2)]+[1])


def check_construction(c):
    require(isinstance(c, dict) and isinstance(c.get('family'), str) and c['family'].strip(),
            'Name the textile construction family')
    positive = {'threadsPerMetre','diameterM','radiusM','linearDensityTex','yarnModulusPa'}
    for k in (positive | {'twistPerMetre','crimp'}) & c.keys():
        require(vector(c[k], 2) and all(x > 0 if k in positive else x >= 0 for x in c[k]),
                f'Invalid warp/weft pair for {k}')
    require(not ('diameterM' in c and 'radiusM' in c), 'Use either diameter or radius')
    for k in {'packing','porosity'} & c.keys():
        require(finite(c[k]) and 0 <= c[k] <= 1, f'Invalid {k} fraction')
    if 'surfaceRoughnessM' in c:
        require(finite(c['surfaceRoughnessM']) and c['surfaceRoughnessM'] >= 0, 'Invalid surface roughness')
    if 'fibres' in c:
        fibres = c['fibres']
        require(isinstance(fibres, (list, dict)) and fibres and
                all(isinstance(k, str) and k.strip() for k in fibres), 'Name fibre constituents')
        if isinstance(fibres, dict):
            require(all(finite(v) and 0 < v <= 1 for v in fibres.values()) and
                    math.isclose(sum(fibres.values()), 1), 'Fibre fractions must sum to 1')
    if 'repeat' in c:
        repeat = c['repeat']
        require(isinstance(repeat, list) and repeat and all(
            isinstance(row, list) and row and len(row) == len(repeat[0]) and
            all(type(v) is int and v in (0, 1) for v in row) for row in repeat),
            'Use rectangular over/under rows of 0 and 1')
    require(c.keys() <= positive | {'family','twistPerMetre','crimp','packing','porosity','surfaceRoughnessM',
                                    'fibres','repeat','structure'} and isinstance(c.get('structure',''), str),
            'Unknown construction field or invalid structure')


def legacy_response(base, m):
    """Approximate old custom response without changing the existing saved packet."""
    r = deepcopy(base['response'])
    ratios = [max(1e-4, m[k]/base[k]) for k in ('warp','weft','shear')]
    r['membrane'] = [[x*math.sqrt(ratios[i]*ratios[j]) for j,x in enumerate(row)]
                     for i,row in enumerate(r['membrane'])]
    r['hardening'] = [x*scale for x,scale in zip(r['hardening'],ratios)]
    r['bending'] = [[x*max(1e-4, m['bend']/base['bend']) for x in row] for row in r['bending']]
    r.update(drag=-45*math.log(max(1e-12, 1-m['damping'])),
             staticFriction=1.2*m['friction'], kineticFriction=m['friction'])
    return r


def compose(name, properties):
    """Resolve new supplies. A full response replaces, never patches, a fitted matrix."""
    require(isinstance(name, str) and name.strip(), 'Material needs a name')
    require(isinstance(properties, dict) and properties.keys() <= {*FIELDS,'response','construction',
            'name','provenance'}, 'Unknown material property')
    base = MATERIALS.get(name, {})
    m = deepcopy({**base, **properties, 'name': name})
    require(all(finite(m.get(k)) for k in ('density','thickness','roughness')) and
            m['density'] > 0 and 0 < m['thickness'] <= 1 and 0 <= m['roughness'] <= 1,
            'Use positive density in kg/m², thickness in metres, and roughness from 0 to 1')
    require(all(finite(m[k]) and 0 <= m[k] <= 1 for k in set(FIELDS[2:]) & m.keys()),
            'Legacy response must be between zero and one')
    # Custom input cannot inherit a measured claim simply by using a preset name.
    if properties:
        m['provenance'] = dict(default='assumed', source='custom')
    if 'provenance' in properties and 'response' in properties:
        record = properties['provenance']
        tags = {'measured','inferred','assumed'}
        require(isinstance(record, dict) and record.keys() <= tags | {'default','source','uncertainty','reportedBy'}
                and record.get('default') in ('assumed','inferred','measured')
                and all(isinstance(record.get(k,''), str) for k in ('source','uncertainty'))
                and all(isinstance(record[k], list) and all(isinstance(v,str) for v in record[k])
                        for k in tags & record.keys()), 'Invalid material provenance')
        if record.get('measured') or record['default'] == 'measured':
            require(record.get('source','').strip() and record.get('uncertainty','').strip(),
                    'Document the source and uncertainty of measured values')
        m['provenance'] = dict(deepcopy(record), reportedBy='owner')
    if 'response' not in properties and (not base or set(FIELDS[2:-1]) & properties.keys()):
        require(set(FIELDS) <= m.keys(), 'Supply a full matrix response or all nine legacy scalar fields')
        m['response'] = legacy_response(base if 'warp' in base else MATERIALS['cotton'], m)
        m['provenance'] = dict(default='assumed', source='legacy scalar approximation')
    m.setdefault('construction', dict(family='unspecified'))
    check_construction(m['construction'])
    check_response(m['response'])
    # Compatibility fields are for old clients. Matrices and rates are authoritative.
    if 'response' in properties:
        m['friction'] = min(1, m['response']['kineticFriction'])
        m['damping'] = -math.expm1(-m['response']['drag']/45)
    return m


def browser_module():
    for v in MATERIALS.values():
        check_response(v['response'])
        check_construction(v['construction'])
    return ('// Generated by python3 textile_materials.py. Edit the source and regenerate.\nexport const PRESETS = {\n' +
            ''.join(f"  {json.dumps(k)}: {json.dumps(v,separators=(',',':'))},\n" for k,v in MATERIALS.items()) +
            '};\n' + """
// Never rewrite a persisted pre-matrix material. Python checks its identity on
// every packet and pieces sharing a root can be cut or reloaded independently.
export function resolveMaterial(m){
  if (m.response) return m;
  const base=Object.hasOwn(PRESETS,m.name)&&PRESETS[m.name].warp?PRESETS[m.name]:PRESETS.cotton;
  const old={...base,...m}, r=base.response;
  const ratio=k=>Math.max(1e-4,old[k]/base[k]);
  const scale=['warp','weft','shear'].map(ratio), bend=ratio('bend');
  return {...old,provenance:{default:'assumed',source:'legacy scalar approximation'},response:{...r,
    membrane:r.membrane.map((row,i)=>row.map((x,j)=>x*Math.sqrt(scale[i]*scale[j]))),
    hardening:r.hardening.map((x,i)=>x*scale[i]),
    bending:r.bending.map(row=>row.map(x=>x*bend)),
    drag:-45*Math.log(Math.max(1e-12,1-old.damping)),
    staticFriction:1.2*old.friction,kineticFriction:old.friction}};
}
""")


if __name__ == '__main__':
    Path(__file__).with_name('web').joinpath('textile_presets.js').write_text(browser_module())
