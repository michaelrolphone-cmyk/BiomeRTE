// Room 28. Static, rest-space nasal correction for the face16 topology.
// Control points follow the bridge, sidewalls, tip, then alar bases.
// Each row is [x, y, z, dx, dy, dz] in the face mesh's local coordinates.
// The fitted coefficients are Gaussian weights, not per-vertex offsets.
const bound = new WeakSet()

function ease(t) {
  return t <= 0 ? 0 : t >= 1 ? 1 : t * t * (3 - 2 * t)
}

// Limit the fit to nasal skin. Fade out before the eyelids and upper lip.
function support(x, y, z) {
  const side = Math.abs(x - 1.1)
  return ease((12.8 - side) / 4.8) * ease((y - 600.6) / 3.5) *
    ease((625.7 - y) / 4) * ease((z - 27.5) / 4.5) *
    (1 - ease((y - 614.5) / 3) * ease((side - 2.6) / 2.7))
}

// Bind before caching other rig rest positions. Morph deltas stay untouched.
export function bindNose(face,field) {
  if (!field?.length) return
  if (!Array.isArray(field) || field.some(row =>
    !Array.isArray(row) || row.length !== 6 || !row.every(Number.isFinite)))
    throw new Error('Invalid nasal correction field')
  const {m, g, pos} = face.objects[0]
  const base = m.mv
  if (bound.has(base)) return
  if (base.length !== 13882 * 3 || pos.array.length !== base.length)
    throw new Error('Nose fit requires the face16 skin mesh')

  for (let i = 0; i < base.length; i += 3) {
    const x = base[i], y = base[i + 1], z = base[i + 2]
    const mask = support(x, y, z)
    if (!mask) continue
    let dx = 0, dy = 0, dz = 0
    for (const [cx, cy, cz, wx, wy, wz] of field) {
      const a = (x - cx) / 2.25, b = (y - cy) / 1.85, c = (z - cz) / 1.95
      const w = Math.exp(-0.5 * (a * a + b * b + c * c))
      dx += wx * w
      dy += wy * w
      dz += wz * w
    }
    base[i] += mask * dx
    base[i + 1] += mask * dy
    base[i + 2] += mask * dz
  }
  pos.array.set(base)
  pos.needsUpdate = true
  g.computeVertexNormals()
  g.boundingBox = g.boundingSphere = null
  bound.add(base)
}

// Let light return from adjacent skin under the wings. The recessed
// nostril openings keep their natural contrast as the head turns.
export function softenNose(skin) {
  const mat=skin.mat,original=mat.onBeforeCompile,key=mat.customProgramCacheKey()
  mat.customProgramCacheKey=()=>key+'-alar28'
  mat.onBeforeCompile=function(shader,renderer){
    original.call(this,shader,renderer)
    if(!shader.fragmentShader.includes('varying vec3 bind23;'))return
    shader.fragmentShader=shader.fragmentShader.replace('#include <opaque_fragment>',`
      vec3 nose28=bind23-vec3(1.14,605.65,35.7);
      vec3 local28=vec3(nose28.x/6.9,nose28.y/3.55,nose28.z/5.5);
      float wing28=exp(-dot(local28,local28))*smoothstep(29.,34.,bind23.z);
      float shade28=1.-smoothstep(.25,.87,outgoingLight.r);
      outgoingLight+=vec3(.112,.054,.041)*wing28*shade28;
      #include <opaque_fragment>`)
  }
  mat.needsUpdate=true
}
