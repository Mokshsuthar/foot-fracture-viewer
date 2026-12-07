// Left foot fracture viewer: loads exports/foot_fracture/foot_fracture.glb + .json and lets you
// compare before / after surgery, peel layers, slice, switch to an X-ray look and name any part.
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { DRACOLoader } from 'three/addons/loaders/DRACOLoader.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';

const MODEL = '../../exports/foot_fracture/foot_fracture.glb';
const META = '../../exports/foot_fracture/foot_fracture.json';

const LAYERS = [
  { id: 'skin', label: 'Skin', color: '#b9825f', order: 5 },
  { id: 'muscle', label: 'Muscles and tendons', color: '#b3463c', order: 3 },
  { id: 'bone', label: 'Bones', color: '#e6dcc0', order: 0 },
  { id: 'hardware', label: 'Plate, screws, K-wire', color: '#c4ccd6', order: 1 },
  { id: 'suture', label: 'Stitches and incisions', color: '#5a6170', order: 4 },
];
const LAYER = Object.fromEntries(LAYERS.map((l) => [l.id, l]));
const PRESETS = {
  outside: { label: 'Outside', skin: 1, muscle: 1, bone: 1, hardware: 1, suture: 1 },
  ghost: { label: 'See-through', skin: 0.3, muscle: 0, bone: 1, hardware: 1, suture: 1 },
  muscles: { label: 'Muscles', skin: 0, muscle: 1, bone: 1, hardware: 1, suture: 0 },
  bones: { label: 'Bones', skin: 0, muscle: 0, bone: 1, hardware: 1, suture: 0 },
};
const GROUP_NAME = { skin: 'Skin', muscle: 'Muscle / tendon', bone: 'Bone', hardware: 'Implant', suture: 'Wound closure' };
const NOTE_VIEW = {            // camera direction (from the marker) for each finding
  mt1: [-0.62, 0.72, 0.30], mt2: [-0.15, 1.0, 0.25], mt3: [0.2, 1.0, 0.25],
  plate: [-1.0, 0.42, 0.25], kwire: [-0.35, 0.8, -0.45], incision: [-0.6, 0.78, 0.2],
};
const SUMMARY = {
  kicker: 'Summary', title: 'Three metatarsal fractures',
  html: 'Three of the long bones behind the toes of my left foot were broken in an accident:'
    + '<br><br><b>1st metatarsal</b> &mdash; a slanting, multi-piece break near its base that had shifted out of line. '
    + 'Fixed with a plate and six screws.'
    + '<br><b>2nd metatarsal</b> &mdash; broken at the neck, just behind the toe joint. Held with one K-wire.'
    + '<br><b>3rd metatarsal</b> &mdash; a hairline crack that had not moved. No metal needed.'
    + '<br><br>Use the bar at the bottom to compare before and after surgery, or click any part to name it.'
    + '<br><br><span style="opacity:.7">Built from my own X-rays and CT on a standard anatomy model. An illustration, not for diagnosis.</span>',
};

const $ = (id) => document.getElementById(id);
const clamp01 = (x) => Math.min(1, Math.max(0, x));
const smooth = (a, b, x) => { const t = clamp01((x - a) / (b - a)); return t * t * (3 - 2 * t); };
const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);

const state = {
  t: 1, xray: false, labels: true, note: -1,
  slice: { on: false, axis: 'x', pos: 0.5, flip: false, bones: false },
};

// ------------------------------------------------------------------ renderer / scene
const canvas = $('view');
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.05;
renderer.localClippingEnabled = true;

const scene = new THREE.Scene();
const pmrem = new THREE.PMREMGenerator(renderer);
scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
scene.environmentIntensity = 0.7;
const key = new THREE.DirectionalLight(0xfff1e4, 2.1);
key.position.set(-0.5, 1.0, 0.7);
const fill = new THREE.DirectionalLight(0xcfe0ff, 0.6);
fill.position.set(0.7, 0.25, -0.6);
scene.add(key, fill);

const camera = new THREE.PerspectiveCamera(30, 1, 0.005, 20);
const controls = new OrbitControls(camera, canvas);
controls.enableDamping = true;
controls.dampingFactor = 0.08;
controls.minDistance = 0.06;
controls.maxDistance = 1.8;
controls.autoRotateSpeed = 1.5;
controls.zoomToCursor = true;

const center = new THREE.Vector3(-0.004, 0.06, 0.118);
const bbox = new THREE.Box3(new THREE.Vector3(-0.06, 0, -0.01), new THREE.Vector3(0.06, 0.15, 0.24));
const VIEWS = {
  hero: [-0.62, 0.5, 0.78], top: [0, 1, -0.035], inner: [-1, 0.12, 0.06], outer: [1, 0.12, 0.06],
  front: [0, 0.28, 1], sole: [0, -1, -0.035],
};

function viewDistance() {
  const aspect = camera.aspect;
  return aspect > 1.25 ? 0.58 : 0.58 * Math.pow(1.25 / aspect, 0.65);
}

let fly = null;
function flyTo(pos, target, ms = 900) {
  fly = { p0: camera.position.clone(), t0: controls.target.clone(), p1: pos.clone(), t1: target.clone(), start: performance.now(), ms };
}
const VIEW_NAME = { hero: '3/4', top: 'TOP', inner: 'MEDIAL', outer: 'LATERAL', front: 'FRONT', sole: 'SOLE' };
let viewName = '3/4';
function setView(name, ms = 900) {
  viewName = VIEW_NAME[name] || 'CUSTOM';
  const dir = new THREE.Vector3(...VIEWS[name]).normalize();
  flyTo(center.clone().addScaledVector(dir, viewDistance()), center, ms);
}
function stepFly(now) {
  if (!fly) return;
  const k = ease(clamp01((now - fly.start) / fly.ms));
  const o0 = fly.p0.clone().sub(fly.t0), o1 = fly.p1.clone().sub(fly.t1);
  const r = THREE.MathUtils.lerp(o0.length(), o1.length(), k);
  const q = new THREE.Quaternion().setFromUnitVectors(o0.clone().normalize(), o1.clone().normalize());
  const dir = o0.normalize().applyQuaternion(new THREE.Quaternion().slerp(q, k));
  controls.target.lerpVectors(fly.t0, fly.t1, k);
  camera.position.copy(controls.target).addScaledVector(dir, r);
  if (k >= 1) fly = null;
}

function resize() {
  const w = window.innerWidth, h = window.innerHeight;
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}
window.addEventListener('resize', resize);
resize();

// dotted backdrop: one huge globe of dots (latitude rings, evenly spaced along each ring) centred on the foot.
// It is bigger than the furthest zoom, so the camera is always inside it and the dots wrap the whole view
// like a dome; it is fixed in the scene, so it turns with the view and the rings converge at the poles.
const DOT_RADIUS = 2.2;         // m, larger than the 1.8 m max zoom-out, so the camera stays inside
const DOT_RINGS = 180;         // latitude rings pole to pole (1 degree apart)
const DOT_THEME = { dark: [0x2fe0b0, 0.8], light: [0x0f4a52, 0.75] };
const dotField = (() => {
  const pos = [];
  const step = Math.PI / DOT_RINGS;                     // angular spacing, same along and across rings
  for (let i = 1; i < DOT_RINGS; i++) {
    const lat = -Math.PI / 2 + i * step;
    const r = Math.cos(lat), y = Math.sin(lat);
    const n = Math.max(6, Math.round((2 * Math.PI * r) / step));
    for (let j = 0; j < n; j++) {
      const lon = (j / n) * Math.PI * 2;
      pos.push(r * Math.cos(lon) * DOT_RADIUS, y * DOT_RADIUS, r * Math.sin(lon) * DOT_RADIUS);
    }
  }
  pos.push(0, DOT_RADIUS, 0, 0, -DOT_RADIUS, 0);         // the two poles
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  const mat = new THREE.ShaderMaterial({
    transparent: true, depthWrite: false,
    uniforms: {
      uColor: { value: new THREE.Color(DOT_THEME.dark[0]) },
      uAlpha: { value: DOT_THEME.dark[1] },
      uOpacity: { value: 1 },
      uPx: { value: renderer.getPixelRatio() },
    },
    vertexShader: /* glsl */`
      uniform float uPx;
      varying float vFade;
      void main() {
        vec4 mv = modelViewMatrix * vec4(position, 1.0);
        float d = -mv.z;
        vec3 n = normalize(normalMatrix * position);              // outward normal in view space
        float facing = dot(n, normalize(-mv.xyz));                // > 0 on the side nearest the camera
        vFade = mix(1.0, 0.2, smoothstep(-0.15, 0.35, facing));  // near side faint, far side full
        vFade *= 1.0 - 0.35 * smoothstep(1.6, 3.4, d);            // a little dimmer on the far side of the dome
        gl_PointSize = clamp(6.4 * uPx / max(d, 0.02), 1.8 * uPx, 6.0 * uPx);
        gl_Position = projectionMatrix * mv;
      }`,
    fragmentShader: /* glsl */`
      uniform vec3 uColor;
      uniform float uAlpha, uOpacity;
      varying float vFade;
      void main() {
        float r = length(gl_PointCoord - 0.5);
        float a = 1.0 - smoothstep(0.3, 0.5, r);
        a *= uAlpha * uOpacity * vFade;
        if (a < 0.004) discard;
        gl_FragColor = vec4(uColor, a);
        #include <colorspace_fragment>
      }`,
  });
  const pts = new THREE.Points(geo, mat);
  pts.renderOrder = 10;          // drawn after the model; depth test hides far-side dots behind the foot
  pts.frustumCulled = false;
  scene.add(pts);
  return pts;
})();
let dotTheme = 'dark', dotLook = '';
function setDotTheme(t) { dotTheme = t; }
function applyDotLook() {
  const look = state.xray ? 'dark' : (DOT_THEME[dotTheme] ? dotTheme : 'dark');     // X-ray is always on black
  if (look === dotLook) return;
  dotLook = look;
  dotField.material.uniforms.uColor.value.set(DOT_THEME[look][0]);
  dotField.material.uniforms.uAlpha.value = DOT_THEME[look][1];
}
function updateDots() {
  applyDotLook();
  const u = dotField.material.uniforms;
  dotField.position.copy(center);
  u.uPx.value = renderer.getPixelRatio();
  const want = document.body.classList.contains('no-dots') ? 0 : state.xray ? 0.7 : 1;
  u.uOpacity.value += (want - u.uOpacity.value) * 0.12;
  dotField.visible = u.uOpacity.value > 0.003;
}

// soft contact shadow under the sole
const ground = (() => {
  const c = document.createElement('canvas');
  c.width = c.height = 256;
  const g = c.getContext('2d');
  const grad = g.createRadialGradient(128, 128, 10, 128, 128, 128);
  grad.addColorStop(0, 'rgba(0,0,0,0.55)');
  grad.addColorStop(0.55, 'rgba(0,0,0,0.22)');
  grad.addColorStop(1, 'rgba(0,0,0,0)');
  g.fillStyle = grad;
  g.fillRect(0, 0, 256, 256);
  const m = new THREE.Mesh(new THREE.PlaneGeometry(0.2, 0.38),
    new THREE.MeshBasicMaterial({ map: new THREE.CanvasTexture(c), transparent: true, depthWrite: false, toneMapped: false }));
  m.rotation.x = -Math.PI / 2;
  m.position.set(-0.004, -0.0008, 0.118);
  m.renderOrder = -1;
  m.raycast = () => {};
  scene.add(m);
  return m;
})();

// ------------------------------------------------------------------ materials
const skinPre = { value: 0 };
const skinGhost = { value: 0 };
const slicePlane = new THREE.Plane(new THREE.Vector3(-1, 0, 0), 0);

function tuneMaterial(group, orig) {
  let m;
  if (group === 'skin') {
    m = new THREE.MeshPhysicalMaterial({ vertexColors: true, roughness: 0.56, sheen: 0.35, sheenRoughness: 0.55, sheenColor: new THREE.Color(0.9, 0.62, 0.5) });
    m.onBeforeCompile = (shader) => {
      shader.uniforms.uPre = skinPre;
      shader.uniforms.uGhost = skinGhost;
      shader.vertexShader = 'attribute vec3 _preop_color;\nattribute vec3 _preop_offset;\nuniform float uPre;\n'
        + shader.vertexShader
          .replace('#include <color_vertex>', '#include <color_vertex>\n\tvColor.rgb = mix( vColor.rgb, _preop_color, uPre );')
          .replace('#include <begin_vertex>', '#include <begin_vertex>\n\ttransformed += _preop_offset * uPre;');   // pre-op swelling
      // see-through skin: clear where you look straight at it, denser toward the outline
      shader.fragmentShader = 'uniform float uGhost;\n' + shader.fragmentShader.replace('#include <opaque_fragment>',
        '#include <opaque_fragment>\n\tgl_FragColor.a *= mix( 1.0, 0.3 + 2.2 * pow( 1.0 - abs( dot( normalize( vNormal ), normalize( vViewPosition ) ) ), 1.7 ), uGhost );');
    };
  } else if (group === 'muscle') {
    m = new THREE.MeshPhysicalMaterial({ vertexColors: true, roughness: 0.46, clearcoat: 0.28, clearcoatRoughness: 0.5 });
  } else if (group === 'bone') {
    m = new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.62 });
  } else {
    m = orig.clone();
    m.envMapIntensity = 1.15;
  }
  m.name = orig.name;
  m.side = THREE.FrontSide;
  return m;
}

const XRAY = {
  bone: { color: [0.82, 0.90, 1.0], base: 0.085, gain: 0.8, power: 1.45 },
  hardware: { color: [1, 1, 1], base: 1.0, gain: 0.0, power: 1.0 },
  skin: { color: [0.55, 0.66, 0.82], base: 0.012, gain: 0.2, power: 2.2 },
};
function xrayMaterial(cfg) {
  return new THREE.ShaderMaterial({
    uniforms: { uColor: { value: new THREE.Color(...cfg.color) }, uBase: { value: cfg.base }, uGain: { value: cfg.gain }, uPower: { value: cfg.power }, uScale: { value: 1 } },
    vertexShader: `
varying vec3 vN;
varying vec3 vV;
#include <clipping_planes_pars_vertex>
void main() {
  vec4 mvPosition = modelViewMatrix * vec4( position, 1.0 );
  vN = normalize( normalMatrix * normal );
  vV = normalize( -mvPosition.xyz );
  gl_Position = projectionMatrix * mvPosition;
  #include <clipping_planes_vertex>
}`,
    fragmentShader: `
uniform vec3 uColor;
uniform float uBase, uGain, uPower, uScale;
varying vec3 vN;
varying vec3 vV;
#include <clipping_planes_pars_fragment>
void main() {
  #include <clipping_planes_fragment>
  float rim = 1.0 - abs( dot( normalize( vN ), normalize( vV ) ) );
  float a = ( uBase + uGain * pow( rim, uPower ) ) * uScale;
  gl_FragColor = vec4( uColor * a, 1.0 );
}`,
    blending: THREE.AdditiveBlending, transparent: true, depthWrite: false, depthTest: false, side: THREE.DoubleSide, clipping: true,
  });
}

// ------------------------------------------------------------------ model
const parts = new Map();
const pickables = [];
let notes = [];
let overlays = [];
const highlight = new THREE.MeshBasicMaterial({ color: 0x4fc3d9, transparent: true, opacity: 0.34, depthWrite: false, polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2 });

async function load() {
  const metaP = fetch(META).then((r) => { if (!r.ok) throw new Error('model description missing'); return r.json(); });
  // the model is Draco-compressed; the decoder comes from the same three.js release on the CDN
  const draco = new DRACOLoader().setDecoderPath('https://cdn.jsdelivr.net/npm/three@0.170.0/examples/jsm/libs/draco/gltf/');
  const gltfP = new Promise((res, rej) => new GLTFLoader().setDRACOLoader(draco).load(MODEL, res, showProgress, rej));
  const [meta, gltf] = await Promise.all([metaP, gltfP]);

  for (const p of meta.parts) parts.set(p.node, { ...p, object: null, meshes: [] });
  const cache = new Map();
  gltf.scene.traverse((o) => {
    if (!o.isMesh) return;
    let n = o;
    while (n && !parts.has(n.name)) n = n.parent;
    if (!n) return;
    const part = parts.get(n.name);
    part.object = n;
    part.meshes.push(o);
    const layer = LAYER[part.group];
    const keyName = `${part.group}|${o.material.name}`;
    if (!cache.has(keyName)) {
      const m = tuneMaterial(part.group, o.material);
      cache.set(keyName, m);
      layer.materials.push(m);
    }
    o.material = cache.get(keyName);
    o.userData.part = part;
    o.userData.base = o.material;
    o.renderOrder = layer.order;
    pickables.push(o);
  });
  for (const part of parts.values()) {
    if (!part.preop_matrix || !part.object) continue;
    const m = new THREE.Matrix4().set(...part.preop_matrix);
    part.prePos = new THREE.Vector3();
    part.preQuat = new THREE.Quaternion();
    m.decompose(part.prePos, part.preQuat, new THREE.Vector3());
  }
  scene.add(gltf.scene);
  const skin = parts.get('skin');
  if (skin && skin.meshes[0]) {
    bbox.setFromObject(skin.meshes[0]);
    bbox.getCenter(center);
  }
  notes = meta.annotations.map((a, i) => ({ ...a, index: i, at: new THREE.Vector3(...a.at), fracture: a.id.startsWith('mt') }));
  buildUI();
  applyPreset('ghost');
  setView('hero', 1200);
  showSummary();
  refresh();
  document.body.classList.remove('loading');
  $('model-status').classList.add('done');
  setTimeout(() => $('model-status').remove(), 700);
}

// download progress for the model, shown in the viewport while the rest of the page is already usable
function showProgress(e) {
  const mb = (x) => (x / 1e6).toFixed(1);
  const known = e.lengthComputable && e.total > 0 && e.loaded <= e.total;
  $('ms-bar').style.width = known ? `${Math.round(100 * e.loaded / e.total)}%` : '100%';
  $('ms-bar').classList.toggle('busy', !known);
  $('ms-text').textContent = known ? `${mb(e.loaded)} / ${mb(e.total)} MB \u00b7 ${Math.round(100 * e.loaded / e.total)}%` : `${mb(e.loaded)} MB`;
}

// ------------------------------------------------------------------ state -> scene
function sliceApplies(layer) {
  return state.slice.on && (state.slice.bones || layer.id === 'skin' || layer.id === 'muscle' || layer.id === 'suture');
}

function refresh() {
  const t = state.t;
  const appear = smooth(0.55, 0.9, t);
  for (const l of LAYERS) {
    const stage = (l.id === 'hardware' || l.id === 'suture') ? appear : 1;
    const op = l.on ? l.opacity * stage : 0;
    l.effective = op;
    const clipped = sliceApplies(l);
    for (const m of l.materials) {
      const transparent = op < 0.995;
      const side = clipped ? THREE.DoubleSide : THREE.FrontSide;
      const planes = clipped ? [slicePlane] : [];
      if (m.transparent !== transparent || m.side !== side || (m.clippingPlanes || []).length !== planes.length) m.needsUpdate = true;
      m.transparent = transparent;
      m.opacity = op;
      m.depthWrite = op >= 0.5;
      m.side = side;
      m.clippingPlanes = planes;
    }
    if (l.xray) {
      l.xray.uniforms.uScale.value = op;
      const planes = clipped ? [slicePlane] : [];
      if ((l.xray.clippingPlanes || []).length !== planes.length) l.xray.needsUpdate = true;
      l.xray.clippingPlanes = planes;
    }
  }
  for (const part of parts.values()) {
    const l = LAYER[part.group];
    const show = l.effective > 0.01 && !(state.xray && !l.xray);
    for (const mesh of part.meshes) {
      mesh.visible = show;
      mesh.material = state.xray && l.xray ? l.xray : mesh.userData.base;
    }
    if (part.prePos) {
      const e = 1 - ease(clamp01(t / 0.6));
      part.object.position.copy(part.prePos).multiplyScalar(e);
      part.object.quaternion.identity().slerp(part.preQuat, e);
    }
  }
  skinPre.value = 1 - smooth(0.3, 0.8, t);
  skinGhost.value = 1 - smooth(0.55, 0.95, LAYER.skin.effective);
  ground.visible = !state.xray;

  // slice plane
  const { axis, pos, flip } = state.slice;
  const s = THREE.MathUtils.lerp(bbox.min[axis] - 0.002, bbox.max[axis] + 0.002, pos);
  slicePlane.normal.set(0, 0, 0);
  slicePlane.normal[axis] = flip ? 1 : -1;
  slicePlane.constant = flip ? -s : s;

  // captions and controls
  $('stage-caption').textContent = t < 0.12 ? 'Before surgery: broken ends shifted out of line'
    : t > 0.9 ? 'After surgery: plate and six screws on the 1st metatarsal, K-wire in the 2nd'
      : 'Reduction: the fragments are brought back into line';
  for (const l of LAYERS) if (l.val) l.val.textContent = l.on ? `${Math.round(l.opacity * 100)}%` : 'OFF';
  for (const r of document.querySelectorAll('input[type=range]')) paintRange(r);
  const stageName = t < 0.02 ? 'PRE-OP' : t > 0.98 ? 'POST-OP' : 'REDUCTION';
  $('chip-stage').textContent = stageName;
  $('chip-stage').classList.toggle('warn', t < 0.98);
  $('chip-mode').textContent = state.xray ? 'X-RAY' : state.slice.on ? 'SURFACE + SLICE' : 'SURFACE';
  $('stage-val').textContent = `T ${String(Math.round(t * 100)).padStart(3, '\u2007')}%`;
  $('btn-pre').classList.toggle('on', t < 0.02);
  $('btn-post').classList.toggle('on', t > 0.98);
  for (const n of notes) {
    const available = n.state !== 'post' || t > 0.6;
    n.available = available;
    if (n.item) n.item.disabled = !available;
  }
}

// ------------------------------------------------------------------ UI
function setLayer(id, on, opacity) {
  const l = LAYER[id];
  l.on = on;
  l.opacity = opacity;
  l.row.classList.toggle('off', !on);
  l.check.checked = on;
  l.range.value = Math.round(opacity * 100);
  paintRange(l.range);
}
function applyPreset(name) {
  const p = PRESETS[name];
  for (const l of LAYERS) setLayer(l.id, p[l.id] > 0, p[l.id] > 0 ? p[l.id] : (l.id === 'skin' ? 0.26 : 1));
  for (const b of document.querySelectorAll('#presets button')) b.classList.toggle('on', b.dataset.preset === name);
  refresh();
}
function clearPreset() {
  for (const b of document.querySelectorAll('#presets button')) b.classList.remove('on');
}

function setCard(kicker, title, html, fracture = false) {
  $('card-kicker').textContent = kicker;
  $('card-kicker').classList.toggle('fracture', fracture);
  $('card-title').textContent = title;
  $('card-text').innerHTML = html;
}
function showSummary() { setCard(SUMMARY.kicker, SUMMARY.title, SUMMARY.html); }

let selectedLabel = '';
function clearSelection() {
  selectedLabel = '';
  for (const o of overlays) o.removeFromParent();
  overlays = [];
}
function selectPart(part) {
  clearSelection();
  setNote(-1, false);
  selectedLabel = part.label;
  if (part.group !== 'skin') {
    for (const mesh of part.meshes) {
      const o = new THREE.Mesh(mesh.geometry, highlight);
      o.raycast = () => {};
      o.renderOrder = 10;
      mesh.add(o);
      overlays.push(o);
    }
  }
  const fallback = {
    bone: 'Bone of the left foot or ankle.',
    muscle: 'Soft tissue: muscle bellies are shown red, tendons and ligaments pale.',
    skin: '', hardware: '', suture: '',
  }[part.group];
  const escape = (s) => s.replace(/[&<>]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
  setCard(GROUP_NAME[part.group], part.label, escape(part.desc || fallback), /fracture|fragment|chip/i.test(part.label));
}

function setNote(i, focus = true) {
  state.note = i;
  for (const n of notes) {
    n.pin.classList.toggle('on', n.index === i);
    n.item.classList.toggle('on', n.index === i);
  }
  if (i < 0) return;
  const n = notes[i];
  clearSelection();
  setCard(n.fracture ? 'Fracture' : 'Surgery', n.title, n.text, n.fracture);
  if (!focus) return;
  if (n.id === 'incision' || n.id === 'kwire') {
    if (LAYER.skin.effective < 0.9) { setLayer('skin', true, 1); setLayer('suture', true, 1); clearPreset(); }
  } else if (LAYER.skin.effective > 0.45 || LAYER.muscle.effective > 0.45) {
    applyPreset('ghost');
  }
  refresh();
  const dir = new THREE.Vector3(...(NOTE_VIEW[n.id] || [0, 1, 0.2])).normalize();
  flyTo(n.at.clone().addScaledVector(dir, 0.31), n.at);
  viewName = `FINDING ${n.index + 1}`;
}

function buildUI() {
  // layers
  const box = $('layers');
  const seg = document.createElement('div');
  seg.className = 'seg';
  seg.id = 'presets';
  for (const [name, p] of Object.entries(PRESETS)) {
    const b = document.createElement('button');
    b.textContent = p.label;
    b.dataset.preset = name;
    b.addEventListener('click', () => applyPreset(name));
    seg.append(b);
  }
  box.append(seg);
  for (const l of LAYERS) {
    const row = document.createElement('label');
    row.className = 'layer';
    row.innerHTML = `<input type="checkbox" checked><span><i class="swatch" style="background:${l.color}"></i>${l.label}</span>`
      + `<input type="range" min="5" max="100" value="100" aria-label="${l.label} opacity"><span class="val">100%</span>`;
    [l.check, l.range] = row.querySelectorAll('input');
    l.val = row.querySelector('.val');
    l.row = row;
    l.check.addEventListener('change', () => { l.on = l.check.checked; row.classList.toggle('off', !l.on); clearPreset(); refresh(); });
    l.range.addEventListener('input', () => { l.opacity = l.range.value / 100; if (!l.on) { l.on = true; l.check.checked = true; row.classList.remove('off'); } clearPreset(); refresh(); });
    box.append(row);
  }
  // views
  for (const b of document.querySelectorAll('#views button')) b.addEventListener('click', () => setView(b.dataset.view));
  $('spin').addEventListener('change', (e) => { controls.autoRotate = e.target.checked; });
  // tools
  $('xray').addEventListener('change', (e) => {
    state.xray = e.target.checked;
    document.body.classList.toggle('xray', state.xray);
    renderer.toneMapping = state.xray ? THREE.NoToneMapping : THREE.ACESFilmicToneMapping;
    clearSelection();
    refresh();
  });
  $('labels').addEventListener('change', (e) => { state.labels = e.target.checked; });
  $('slice-on').addEventListener('change', (e) => { state.slice.on = e.target.checked; $('slice-box').hidden = !state.slice.on; refresh(); });
  for (const b of document.querySelectorAll('#slice-axis button')) {
    b.addEventListener('click', () => {
      state.slice.axis = b.dataset.axis;
      for (const o of document.querySelectorAll('#slice-axis button')) o.classList.toggle('on', o === b);
      refresh();
    });
  }
  $('slice-pos').addEventListener('input', (e) => { state.slice.pos = e.target.value / 1000; refresh(); });
  $('slice-flip').addEventListener('change', (e) => { state.slice.flip = e.target.checked; refresh(); });
  $('slice-bones').addEventListener('change', (e) => { state.slice.bones = e.target.checked; refresh(); });
  $('shot').addEventListener('click', () => {
    renderer.render(scene, camera);
    canvas.toBlob((blob) => {
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `foot_${state.t < 0.5 ? 'before' : 'after'}_surgery.png`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    });
  });
  $('reset').addEventListener('click', () => {
    for (const id of ['xray', 'slice-on', 'spin', 'slice-flip', 'slice-bones']) { if ($(id).checked) $(id).click(); }
    if (!$('labels').checked) $('labels').click();
    animateStage(1, 500);
    applyPreset('ghost');
    clearSelection();
    setNote(-1, false);
    showSummary();
    setView('hero');
  });
  // stage
  $('stage').addEventListener('input', (e) => { stageAnim = null; state.t = e.target.value / 1000; refresh(); });
  $('btn-pre').addEventListener('click', () => animateStage(0, 900));
  $('btn-post').addEventListener('click', () => animateStage(1, 900));
  $('play').addEventListener('click', () => {
    state.t = 0;
    refresh();
    animateStage(1, 4200, 700);
  });
  // findings + pins
  const list = $('findings');
  for (const n of notes) {
    const li = document.createElement('li');
    const b = document.createElement('button');
    b.innerHTML = `<span class="num ${n.fracture ? 'fx' : ''}">${n.index + 1}</span><span></span><span class="tag ${n.fracture ? 'fx' : ''}">${n.fracture ? 'FX' : 'OP'}</span>`;
    b.children[1].textContent = n.title;
    b.addEventListener('click', () => setNote(n.index));
    li.append(b);
    list.append(li);
    n.item = b;
    const pin = document.createElement('button');
    pin.className = `pin ${n.fracture ? 'fx' : ''}`;
    pin.textContent = n.index + 1;
    pin.title = n.title;
    pin.addEventListener('click', () => setNote(n.index));
    $('pins').append(pin);
    n.pin = pin;
  }
}

function buildShell() {
  const setDots = (on, save = true) => {
    $('dots-on').checked = on;
    document.body.classList.toggle('no-dots', !on);
    if (save) localStorage.setItem('foot-viewer-dots', on ? 'on' : 'off');
  };
  $('dots-on').addEventListener('change', (e) => setDots(e.target.checked));
  setDots(localStorage.getItem('foot-viewer-dots') !== 'off', false);
  const setTheme = (t, save = true) => {
    document.documentElement.dataset.theme = t;
    setDotTheme(t);
    for (const b of document.querySelectorAll('#theme-toggle button')) b.setAttribute('aria-checked', String(b.dataset.theme === t));
    if (save) localStorage.setItem('foot-viewer-theme', t);
  };
  for (const b of document.querySelectorAll('#theme-toggle button')) b.addEventListener('click', () => setTheme(b.dataset.theme));
  setTheme(document.documentElement.dataset.theme, false);
  $('menu-btn').addEventListener('click', () => { document.body.classList.toggle('show-controls'); document.body.classList.remove('show-info'); });
  $('info-btn').addEventListener('click', () => { document.body.classList.toggle('show-info'); document.body.classList.remove('show-controls'); });

  // collapse / expand the side panels. On narrow screens the panels are pop-overs, so the button closes them.
  const root = document.documentElement;
  const narrow = matchMedia('(max-width: 980px)');
  const syncCollapse = () => {
    for (const btn of document.querySelectorAll('.panel-head .collapse')) {
      const k = btn.dataset.panel, shut = root.classList.contains(k + '-collapsed') && !narrow.matches;
      const name = k === 'controls' ? 'controls' : 'findings';
      btn.setAttribute('aria-expanded', String(!shut));
      btn.setAttribute('aria-label', (shut ? 'Expand ' : 'Collapse ') + name);
      btn.title = shut ? 'Expand' : 'Collapse';
    }
  };
  const setCollapsed = (k, on) => {
    root.classList.toggle(k + '-collapsed', on);
    const saved = {};
    for (const p of ['controls', 'info']) saved[p] = root.classList.contains(p + '-collapsed');
    localStorage.setItem('foot-viewer-collapsed', JSON.stringify(saved));
    syncCollapse();
  };
  for (const btn of document.querySelectorAll('.panel-head .collapse')) {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const k = btn.dataset.panel;
      if (narrow.matches) { document.body.classList.remove(k === 'controls' ? 'show-controls' : 'show-info'); return; }
      setCollapsed(k, !root.classList.contains(k + '-collapsed'));
    });
  }
  // a collapsed rail expands when clicked anywhere on it
  for (const [id, k] of [['controls', 'controls'], ['info', 'info']]) {
    $(id).addEventListener('click', () => { if (!narrow.matches && root.classList.contains(k + '-collapsed')) setCollapsed(k, false); });
  }
  narrow.addEventListener('change', syncCollapse);
  syncCollapse();
}

let stageAnim = null;
function animateStage(to, ms, delay = 0) {
  stageAnim = { from: state.t, to, start: performance.now() + delay, ms };
}
function stepStage(now) {
  if (!stageAnim) return;
  const k = clamp01((now - stageAnim.start) / stageAnim.ms);
  state.t = THREE.MathUtils.lerp(stageAnim.from, stageAnim.to, ease(k));
  $('stage').value = Math.round(state.t * 1000);
  refresh();
  if (k >= 1) stageAnim = null;
}

// ------------------------------------------------------------------ picking
const raycaster = new THREE.Raycaster();
let downAt = null;
canvas.addEventListener('pointerdown', (e) => {
  downAt = [e.clientX, e.clientY];
  fly = null;
  viewName = 'CUSTOM';
  $('hint').style.opacity = 0;
});
canvas.addEventListener('pointerup', (e) => {
  if (!downAt || Math.hypot(e.clientX - downAt[0], e.clientY - downAt[1]) > 5) return;
  const ndc = new THREE.Vector2((e.clientX / window.innerWidth) * 2 - 1, -(e.clientY / window.innerHeight) * 2 + 1);
  raycaster.setFromCamera(ndc, camera);
  for (const hit of raycaster.intersectObjects(pickables, false)) {
    const part = hit.object.userData.part;
    const l = LAYER[part.group];
    if (!hit.object.visible || l.effective < 0.6) continue;      // see-through layers are click-through
    if (state.xray && part.group === 'skin') continue;
    if (sliceApplies(l) && slicePlane.distanceToPoint(hit.point) < 0) continue;
    selectPart(part);
    return;
  }
  clearSelection();
  setNote(-1, false);
  showSummary();
});

// ------------------------------------------------------------------ loop
const v = new THREE.Vector3();
function updatePins() {
  const w = window.innerWidth, h = window.innerHeight;
  for (const n of notes) {
    v.copy(n.at).project(camera);
    const show = state.labels && n.available && v.z < 1 && Math.abs(v.x) < 1.05 && Math.abs(v.y) < 1.05;
    n.pin.hidden = !show;
    if (show) {
      n.pin.style.left = `${(v.x * 0.5 + 0.5) * w}px`;
      n.pin.style.top = `${(-v.y * 0.5 + 0.5) * h}px`;
    }
  }
}
function frame(now) {
  stepStage(now);
  stepFly(now);
  controls.update();
  updateDots();
  renderer.render(scene, camera);
  updatePins();
  updateReadouts(now);
  requestAnimationFrame(frame);
}


// ------------------------------------------------------------------ instrument readouts
function paintRange(r) {
  const p = (r.value - r.min) / (r.max - r.min) * 100;
  r.style.setProperty('--p', `${p}%`);
}
document.addEventListener('input', (e) => { if (e.target.type === 'range') paintRange(e.target); });

// glTF axes of the model: +X lateral (patient's left), +Y superior, +Z anterior (toes)
const AXIS_LETTERS = [['L', 'R'], ['S', 'I'], ['A', 'P']];
function orientLetter(v) {
  const c = [v.x, v.y, v.z].map((x, i) => ({ i, x, a: Math.abs(x) })).sort((p, q) => q.a - p.a);
  const letter = (k) => AXIS_LETTERS[k.i][k.x >= 0 ? 0 : 1];
  return c[1].a > 0.45 * c[0].a ? letter(c[0]) + letter(c[1]) : letter(c[0]);
}
const fmtSigned = (x, w = 5) => `${x >= 0 ? '+' : '-'}${Math.abs(x).toFixed(1).padStart(w, '0')}`;
let roLast = 0, fpsT = performance.now(), fpsN = 0, fps = 60;
const camRight = new THREE.Vector3(), camUp = new THREE.Vector3();
function updateReadouts(now) {
  fpsN++;
  if (now - fpsT > 1000) { fps = Math.round(fpsN * 1000 / (now - fpsT)); fpsN = 0; fpsT = now; }
  if (now - roLast < 100) return;
  roLast = now;
  camera.matrixWorld.extractBasis(camRight, camUp, new THREE.Vector3());
  $('or-right').textContent = orientLetter(camRight);
  $('or-left').textContent = orientLetter(camRight.clone().negate());
  $('or-top').textContent = orientLetter(camUp);
  $('or-bottom').textContent = orientLetter(camUp.clone().negate());
  const dist = camera.position.distanceTo(controls.target);
  const az = THREE.MathUtils.radToDeg(controls.getAzimuthalAngle());
  const el = 90 - THREE.MathUtils.radToDeg(controls.getPolarAngle());
  const zoom = Math.round(100 * viewDistance() / dist);
  const t = state.t;
  const stage = t < 0.02 ? '<span class="wn">PRE-OP</span>' : t > 0.98 ? '<span class="hl">POST-OP</span>' : '<span class="wn">REDUCTION</span>';
  const lay = LAYERS.map((l) => `${l.id.slice(0, 2).toUpperCase()} ${l.on ? String(Math.round(l.opacity * 100)).padStart(3, '\u2007') : 'OFF'}`);
  $('ro-tl').innerHTML = `<b>L FOOT &middot; 3D RECON</b>\nSERIES  ${stage}\nMODE    ${state.xray ? 'X-RAY' : 'SURFACE'}\n${lay.slice(0, 3).join('  ')}\n${lay.slice(3).join('  ')}`;
  $('ro-tr').innerHTML = `<b>VIEW ${viewName}</b>\nAZ ${fmtSigned(az)}&deg;\nEL ${fmtSigned(el, 4)}&deg;\nZOOM ${String(zoom).padStart(3, '\u2007')}%`;
  const ax = { x: 'SAG', z: 'COR', y: 'AXI' }[state.slice.axis];
  const slice = state.slice.on ? `<span class="hl">${ax} ${(state.slice.pos * 100).toFixed(0).padStart(3, '\u2007')}%</span>` : 'OFF';
  $('ro-bl').innerHTML = `SLICE   ${slice}\nSEL     ${selectedLabel ? `<b>${selectedLabel.replace(/[&<>]/g, '')}</b>` : '&mdash;'}`;
  $('ro-br').innerHTML = `${fps} FPS`;
  // 50 mm (or 20 / 100 mm) scale bar at the depth of the orbit target
  const pxPerM = window.innerHeight / (2 * dist * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)));
  const mm = pxPerM * 0.05 > 160 ? 20 : pxPerM * 0.05 < 40 ? 100 : 50;
  $('scale-bar').style.width = `${(pxPerM * mm / 1000).toFixed(1)}px`;
  $('scale-label').textContent = `${mm} mm`;
}
function tickClock() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, '0');
  $('clock').textContent = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}  ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}
tickClock();
setInterval(tickClock, 1000);

// page first: the interface, dot globe and readouts run right away; the model streams in behind them
for (const l of LAYERS) Object.assign(l, { on: true, opacity: 1, effective: 1, materials: [], xray: XRAY[l.id] ? xrayMaterial(XRAY[l.id]) : null });
buildShell();
showSummary();
camera.position.copy(center).addScaledVector(new THREE.Vector3(...VIEWS.hero).normalize(), viewDistance());
controls.target.copy(center);
document.body.classList.add('loading');
requestAnimationFrame(frame);
load().catch((err) => {
  console.error(err);
  $('model-status').classList.add('error');
  $('ms-title').textContent = 'MODEL NOT LOADED';
  $('ms-text').textContent = `${err.message || err}. Reload the page to try again.`;
});
