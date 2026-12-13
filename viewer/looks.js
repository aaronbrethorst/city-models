// Material "looks" for the top surface: prototype presets for comparing how
// ground, water, roads, bridge decks, roofs and facades could be rendered.
//
// Each look sets per-surface material properties (color, roughness, metalness,
// clear coat, glow, procedural speckle / wood grain) plus scene-wide settings
// (background, environment lighting, exposure, sun and sky strength, bloom).
//
// Surfaces come from two per-vertex attributes added to the terrain mesh:
//   surf (vec4, 0..1)  weights for water, road, bridge, building
//   green (vec2, 0..1) weights for tree canopy, park (classes from classify.py)
//   hag  (float)       height above an estimated ground surface, in meters
// "Building" is any ground-class cell more than ~2.5 m above the ground
// estimate (a morphological opening of the heightfield). In the shader, steep
// triangles above ~1.5 m are facades; flat building cells are roofs.

import * as THREE from "three";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";

// Surface slots, in shader order.
const SLOTS = ["ground", "water", "road", "bridge", "roof", "facade", "tree", "park"];

const S = (color, o = {}) => ({
  color, rough: o.rough ?? 0.9, metal: o.metal ?? 0, coat: o.coat ?? 0,
  emissive: o.emissive ?? "#000000", glow: o.glow ?? 0,
  speckle: o.speckle ?? 0, scale: o.scale ?? 1, grain: o.grain ?? 0,
});

export const LOOKS = {
  current: {
    label: "Current (flat tints)",
    blurb: "Today's viewer: one matte material, with water, roads and bridge decks tinted by color.",
  },
  night: {
    label: "4 · Night city",
    blurb: "Dark massing outlined by edge detection, lit windows on every floor, glowing amber streets, near-black water.",
    bg: "#070b16", exposure: 1.25, env: "night", envIntensity: 0.2, sun: 0.05, ambient: 0.15,
    sunColor: "#a9bfff", sky: ["#3a4a7a", "#1a1510"],
    bloom: { strength: 0.4, radius: 0.25, threshold: 0.7 }, dark: true,
    windows: 1, waves: 0.25, animated: true,
    edges: { color: "#505050", strength: 0.7, thickness: 0.5, silhouette: 1, crease: 1 },
    base: S("#14161b", { rough: 0.8 }),
    surfaces: {
      ground: S("#3a3d45", { rough: 0.9 }),
      water: S("#04060a", { rough: 0.04, coat: 1 }),
      road: S("#1d1f24", { rough: 0.9, emissive: "#ff8a2a", glow: 0.3, speckle: 1, scale: 0.15 }),
      bridge: S("#26282e", { rough: 0.85, emissive: "#ffc870", glow: 0.25 }),
      roof: S("#1e2027", { rough: 0.85 }),
      facade: S("#0d0f13", { rough: 0.9 }),
      tree: S("#0b110c", { rough: 1 }),
      park: S("#0f1610", { rough: 1 }),
    },
  },
  map: {
    label: "5 · Cartographic",
    blurb: "Flat map colors in three-step toon shading, inked outlines from edge detection: pastel roofs, white roads with a casing line, map-blue water.",
    bg: "#f3efe6", exposure: 1.0, toneMapping: "neutral", env: null, sun: 0.8, ambient: 1.5,
    toon: 1, casing: 1, casingColor: "#9a8c74",
    edges: { color: "#505050", strength: 0.4, thickness: 1, silhouette: 1, crease: 1, ink: true },
    base: S("#d9cfbf", { rough: 1 }),
    surfaces: {
      ground: S("#efe9dc", { rough: 1 }),
      water: S("#a7cbe8", { rough: 1 }),
      road: S("#ffffff", { rough: 1 }),
      bridge: S("#fff8e6", { rough: 1 }),
      roof: S("#eedcce", { rough: 1 }),
      facade: S("#d4c3b6", { rough: 1 }),
      tree: S("#9cc784", { rough: 1 }),
      park: S("#cfe8bd", { rough: 1 }),
    },
  },
  real: {
    label: "6 · Realistic-ish",
    blurb: "Concrete and gravel roofs, glass curtain-wall facades, asphalt roads, animated rippling water reflecting the sky.",
    bg: "#b8cbe0", exposure: 1.0, env: "sky", envIntensity: 0.55, sun: 1, ambient: 0.6,
    windows: 2, waves: 1, animated: true,
    base: S("#6e6a63", { rough: 0.9 }),
    surfaces: {
      ground: S("#a29e95", { rough: 0.85, speckle: 0.12, scale: 1.5 }),
      water: S("#1c3a4c", { rough: 0.03 }),
      road: S("#46484c", { rough: 0.9, speckle: 0.28, scale: 4 }),
      bridge: S("#a7a39a", { rough: 0.85, speckle: 0.1, scale: 2 }),
      roof: S("#8c8983", { rough: 0.8, speckle: 0.22, scale: 1.2 }),
      facade: S("#2b3944", { rough: 0.06 }),
      tree: S("#4a6533", { rough: 0.95, speckle: 0.55, scale: 1.3 }),
      park: S("#76935a", { rough: 0.95, speckle: 0.3, scale: 3 }),
    },
  },
};

// ---------------------------------------------------------------- surface attributes
// Sliding-window min/max over a strided line (monotonic deque, O(n)).
function slide(src, dst, start, stride, n, r, isMin, dq, line) {
  for (let i = 0; i < n; i++) line[i] = src[start + i * stride];
  let h = 0, t = 0, j = 0;
  for (let i = 0; i < n; i++) {
    const hi = Math.min(n - 1, i + r);
    for (; j <= hi; j++) {
      const v = line[j];
      if (isMin) while (t > h && line[dq[t - 1]] >= v) t--;
      else while (t > h && line[dq[t - 1]] <= v) t--;
      dq[t++] = j;
    }
    while (dq[h] < i - r) h++;
    dst[start + i * stride] = line[dq[h]];
  }
}

function filter2d(src, W, H, r, isMin) {
  const tmp = new Float32Array(src.length), out = new Float32Array(src.length);
  const n = Math.max(W, H), dq = new Int32Array(n), line = new Float32Array(n);
  for (let y = 0; y < H; y++) slide(src, tmp, y * W, 1, W, r, isMin, dq, line);
  for (let x = 0; x < W; x++) slide(tmp, out, x, W, H, r, isMin, dq, line);
  return out;
}

// Adds `surf`, `green` and `hag` to the terrain geometry (once per city).
export function addSurfaceAttributes(c, geometry) {
  if (geometry.getAttribute("surf")) return;
  const { W, H, R, S: scale, heights, classes } = c;
  const h = new Float32Array(W * H);
  for (let i = 0; i < h.length; i++) h[i] = heights[i] * scale;
  const r = Math.max(8, Math.round(60 / R)); // erases footprints up to ~120 m across
  const ground = filter2d(filter2d(h, W, H, r, true), W, H, r, false); // opening
  const codes = c.info.surfaces?.codes ?? { ground: 0, water: 1, road: 2, bridge: 3 };
  const surf = new Uint8Array(W * H * 4), green = new Uint8Array(W * H * 2), hag = new Float32Array(W * H);
  for (let i = 0; i < h.length; i++) {
    const a = Math.max(0, h[i] - ground[i]);
    hag[i] = a;
    const k = classes ? classes[i] : codes.ground;
    if (k === codes.water) surf[i * 4] = 255;
    else if (k === codes.road) surf[i * 4 + 1] = 255;
    else if (k === codes.bridge) surf[i * 4 + 2] = 255;
    else if (k === codes.tree) green[i * 2] = 255;
    else if (k === codes.park) green[i * 2 + 1] = 255;
    else if (a > 2.5) surf[i * 4 + 3] = 255;
  }
  geometry.setAttribute("surf", new THREE.BufferAttribute(surf, 4, true));
  geometry.setAttribute("green", new THREE.BufferAttribute(green, 2, true));
  geometry.setAttribute("hag", new THREE.BufferAttribute(hag, 1));
}

// ---------------------------------------------------------------- shader
const uniforms = {
  uCol: { value: SLOTS.map(() => new THREE.Color()) },
  uMat: { value: SLOTS.map(() => new THREE.Vector4()) }, // rough, metal, coat, -
  uEmi: { value: SLOTS.map(() => new THREE.Color()) },   // emissive * glow
  uTex: { value: SLOTS.map(() => new THREE.Vector4()) }, // speckle, scale, grain, -
  uTime: { value: 0 },
  uWaves: { value: 0 },
  uWindows: { value: 0 },
  uToon: { value: 0 },
  uCasing: { value: 0 },
  uCasingCol: { value: new THREE.Color() },
};

const FRAG_PARS = /* glsl */ `
uniform vec3 uCol[8];
uniform vec4 uMat[8];
uniform vec3 uEmi[8];
uniform vec4 uTex[8];
uniform float uTime, uWaves, uWindows, uToon, uCasing;
uniform vec3 uCasingCol;
varying vec4 vLkSurf;
varying vec2 vLkGreen;
varying float vLkHag;
varying vec3 vLkWorld;
varying vec3 vLkLocal;
float lkHash(vec3 p) { p = fract(p * 0.3183099 + 0.1); p *= 17.0; return fract(p.x * p.y * p.z * (p.x + p.y + p.z)); }
float lkNoise(vec3 x) {
  vec3 i = floor(x), f = fract(x); f = f * f * (3.0 - 2.0 * f);
  return mix(mix(mix(lkHash(i), lkHash(i + vec3(1,0,0)), f.x), mix(lkHash(i + vec3(0,1,0)), lkHash(i + vec3(1,1,0)), f.x), f.y),
             mix(mix(lkHash(i + vec3(0,0,1)), lkHash(i + vec3(1,0,1)), f.x), mix(lkHash(i + vec3(0,1,1)), lkHash(i + vec3(1,1,1)), f.x), f.y), f.z);
}
// Night windows at cell scale s (1 = one window per 2.4 m x 3.6 m floor bay).
vec3 lkWindowLights(float u, float v, vec3 p, float s) {
  vec2 f = fract(vec2(u / (2.4 * s), v / (3.6 * s)));
  float k = min(log2(s), 3.0);                     // 0 up close, up to 3 far away
  float w = 0.32 - 0.05 * k, h = 0.27 - 0.05 * k;   // window half-size: smaller points far away
  float win = step(abs(f.x - 0.5), w) * step(abs(f.y - 0.57), h);
  vec3 id = floor(vec3(p.x / (2.4 * s), v / (3.6 * s), p.z / (2.4 * s))) + s * 13.0;
  float lit = step(0.66 + 0.05 * k, lkHash(id + 7.0)); // and sparser, so massing still reads
  vec3 warm = mix(vec3(1.0, 0.72, 0.42), vec3(0.78, 0.86, 1.0), step(0.8, lkHash(id + 3.0)));
  return warm * win * lit * (0.6 + 0.6 * lkHash(id + 11.0)) * (1.0 + 0.5 * k); // tiny far points need more punch
}
float lkFbm(vec3 p) { return 0.5 * lkNoise(p) + 0.25 * lkNoise(p * 2.03) + 0.125 * lkNoise(p * 4.01); }
`;

const FRAG_SURFACES = /* glsl */ `
  vec3 lkN = normalize(cross(dFdx(vLkWorld), dFdy(vLkWorld)));
  float lkSteep = 1.0 - smoothstep(0.35, 0.65, abs(lkN.y));
  float lkGreenAny = clamp((vLkGreen.x + vLkGreen.y) * 4.0, 0.0, 1.0); // any canopy/park corner on the triangle
  float lkFacade = lkSteep * smoothstep(1.0, 2.5, vLkHag) * (1.0 - lkGreenAny); // canopy sides aren't walls
  float lkNf = 1.0 - lkFacade;
  float lkW[8];
  lkW[1] = vLkSurf.x * lkNf; lkW[2] = vLkSurf.y * lkNf; lkW[3] = vLkSurf.z * lkNf; lkW[4] = vLkSurf.w * lkNf;
  lkW[6] = vLkGreen.x * lkNf; lkW[7] = vLkGreen.y * lkNf;
  lkW[0] = max(0.0, 1.0 - vLkSurf.x - vLkSurf.y - vLkSurf.z - vLkSurf.w - vLkGreen.x - vLkGreen.y) * lkNf;
  lkW[5] = lkFacade;
  vec3 lkCol = vec3(0.0), lkE = vec3(0.0); vec4 lkM = vec4(0.0), lkT = vec4(0.0);
  for (int i = 0; i < 8; i++) { lkCol += lkW[i] * uCol[i]; lkM += lkW[i] * uMat[i]; lkE += lkW[i] * uEmi[i]; lkT += lkW[i] * uTex[i]; }
  vec3 lkP = vLkLocal;
  // speckle: cork, asphalt, gravel, concrete
  if (lkT.x > 0.0) {
    float n = lkNoise(lkP * lkT.y * 3.0) * 0.6 + lkNoise(lkP * lkT.y * 11.0) * 0.4;
    lkCol *= 1.0 + lkT.x * (n - 0.5) * 1.6;
    lkM.x = clamp(lkM.x + lkT.x * (n - 0.5) * 0.3, 0.0, 1.0);
    lkE *= 1.0 + min(lkT.x, 1.0) * (n - 0.5) * 1.8;
  }
  // wood grain: long rings running east-west, fine fibers across them
  if (lkT.z > 0.0) {
    float g = lkP.z * 0.35 + lkP.y * 0.1 + lkFbm(lkP * vec3(0.01, 0.03, 0.03)) * 5.0;
    float ring = smoothstep(0.15, 0.85, abs(fract(g * 0.3) - 0.5) * 2.0);
    float fiber = lkNoise(vec3(lkP.x * 0.04, lkP.y * 2.5, lkP.z * 2.5));
    lkCol *= mix(1.0, 0.74 + 0.28 * ring + 0.1 * (fiber - 0.5), lkT.z);
  }
  // road casing: a dark line where road meets anything else
  if (uCasing > 0.0) {
    float e = vLkSurf.y * (1.0 - vLkSurf.y) * 4.0;
    lkCol = mix(lkCol, uCasingCol, smoothstep(0.55, 0.95, e) * uCasing * lkNf);
  }
  // facade windows: floors every 3.6 m of height above ground
  if (uWindows > 0.0 && lkFacade > 0.0) {
    float u = abs(lkN.x) > abs(lkN.z) ? lkP.z : lkP.x;
    float v = vLkHag;
    float aa = clamp(1.0 - max(fwidth(u), fwidth(v)) * 0.9, 0.0, 1.0); // fade out where cells shrink below a pixel
    if (uWindows < 1.5) {
      // Lit windows, kept as distinct points of light at every distance: when
      // a 2.4 x 3.6 m window cell gets smaller than a few pixels, switch to
      // cells 2x, 4x, ... larger (blended across the switch) instead of
      // averaging them into a dull glow.
      float lod = max(0.0, log2(max(fwidth(u) / 2.4, fwidth(v) / 3.6) * 3.0));
      float L = floor(lod), t = fract(lod);
      vec3 lit = lkWindowLights(u, v, lkP, exp2(L)) * (1.0 - t) + lkWindowLights(u, v, lkP, exp2(L + 1.0)) * t;
      lkE += lit * smoothstep(1.0, 2.0, v) * lkFacade;
    } else {
      vec2 f = fract(vec2(u / 1.6, v / 3.6));
      float mull = 1.0 - step(0.05, f.x) * step(f.x, 0.95) * step(0.07, f.y) * step(f.y, 0.93);
      mull = mix(0.1, mull, aa);
      vec3 id = floor(vec3(lkP.x / 1.6, v / 3.6, lkP.z / 1.6));
      lkCol *= 0.85 + 0.3 * lkHash(id);
      lkCol = mix(lkCol, vec3(0.3, 0.31, 0.32), mull * lkFacade);
      lkM.x = mix(lkM.x, 0.55, mull * lkFacade);
    }
  }
  diffuseColor.rgb = lkCol;
`;

const FRAG_WAVES = /* glsl */ `
  if (uWaves > 0.0) {
    float ww = vLkSurf.x * lkNf;
    vec2 q = vLkLocal.xz;
    vec2 grad = vec2(0.0);
    vec2 d1 = normalize(vec2(1.0, 0.35)), d2 = normalize(vec2(-0.4, 1.0)), d3 = normalize(vec2(0.7, -0.8));
    grad += d1 * 0.9 * 0.06 * cos(dot(d1, q) * 0.9 + uTime * 1.3);
    grad += d2 * 1.7 * 0.035 * cos(dot(d2, q) * 1.7 + uTime * 1.9);
    grad += d3 * 3.1 * 0.018 * cos(dot(d3, q) * 3.1 + uTime * 2.6);
    float e = 0.5, n0 = lkNoise(vec3(q * 0.6, uTime * 0.4));
    grad += 0.12 * vec2(lkNoise(vec3((q + vec2(e, 0.0)) * 0.6, uTime * 0.4)) - n0, lkNoise(vec3((q + vec2(0.0, e)) * 0.6, uTime * 0.4)) - n0) / e;
    vec3 pw = vec3(-grad.x, 0.0, -grad.y) * uWaves * ww;
    normal = normalize(normal + (viewMatrix * vec4(pw, 0.0)).xyz);
  }
`;

const FRAG_TOON = /* glsl */ `
  if (uToon > 0.0) {
    vec3 lw = vec3(0.2126, 0.7152, 0.0722);
    float ratio = dot(outgoingLight - totalEmissiveRadiance, lw) / max(dot(diffuseColor.rgb, lw), 1e-3);
    float band = ratio < 0.75 ? 0.68 : (ratio < 1.35 ? 0.86 : 1.0);
    outgoingLight = diffuseColor.rgb * band + totalEmissiveRadiance;
  }
`;

export function createLookMaterial() {
  const m = new THREE.MeshPhysicalMaterial({ flatShading: true, clearcoat: 1, clearcoatRoughness: 0.05 });
  m.onBeforeCompile = (shader) => {
    Object.assign(shader.uniforms, uniforms);
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", `#include <common>
attribute vec4 surf;
attribute vec2 green;
attribute float hag;
varying vec4 vLkSurf;
varying vec2 vLkGreen;
varying float vLkHag;
varying vec3 vLkWorld;
varying vec3 vLkLocal;`)
      .replace("#include <project_vertex>", `#include <project_vertex>
vLkSurf = surf; vLkGreen = green; vLkHag = hag;
vLkWorld = (modelMatrix * vec4(transformed, 1.0)).xyz;
vLkLocal = position;`);
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", `#include <common>\n${FRAG_PARS}`)
      .replace("#include <color_fragment>", FRAG_SURFACES)
      .replace("#include <roughnessmap_fragment>", "float roughnessFactor = lkM.x;")
      .replace("#include <metalnessmap_fragment>", "float metalnessFactor = lkM.y;")
      .replace("#include <normal_fragment_maps>", `#include <normal_fragment_maps>\n${FRAG_WAVES}`)
      .replace("#include <emissivemap_fragment>", "#include <emissivemap_fragment>\ntotalEmissiveRadiance += lkE;")
      .replace("#include <lights_physical_fragment>", `#include <lights_physical_fragment>
material.clearcoat = saturate(lkM.z);`)
      .replace("#include <opaque_fragment>", `${FRAG_TOON}\n#include <opaque_fragment>`);
  };
  m.customProgramCacheKey = () => "lidar-looks-v2";
  return m;
}

export function setLookUniforms(look, time) {
  if (time !== undefined) { uniforms.uTime.value = time; return; }
  SLOTS.forEach((slot, i) => {
    const s = look.surfaces[slot];
    uniforms.uCol.value[i].set(s.color);
    uniforms.uMat.value[i].set(s.rough, s.metal, s.coat, 0);
    uniforms.uEmi.value[i].set(s.emissive).multiplyScalar(s.glow);
    uniforms.uTex.value[i].set(s.speckle, s.scale, s.grain, 0);
  });
  uniforms.uWaves.value = look.waves ?? 0;
  uniforms.uWindows.value = look.windows ?? 0;
  uniforms.uToon.value = look.toon ?? 0;
  uniforms.uCasing.value = look.casing ?? 0;
  uniforms.uCasingCol.value.set(look.casingColor ?? "#000000");
}

// ---------------------------------------------------------------- environments
function gradientScene(top, horizon, bottom, glow) {
  const s = new THREE.Scene();
  const mat = new THREE.ShaderMaterial({
    side: THREE.BackSide, depthWrite: false,
    uniforms: { top: { value: new THREE.Color(top) }, horizon: { value: new THREE.Color(horizon) },
      bottom: { value: new THREE.Color(bottom) }, glow: { value: new THREE.Color(glow) } },
    vertexShader: "varying vec3 vDir; void main() { vDir = normalize(position); gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
    fragmentShader: `uniform vec3 top, horizon, bottom, glow; varying vec3 vDir;
      void main() {
        float y = vDir.y;
        vec3 c = y > 0.0 ? mix(horizon, top, pow(y, 0.6)) : mix(horizon, bottom, pow(-y, 0.4));
        c += glow * exp(-abs(y) * 12.0);
        gl_FragColor = vec4(c, 1.0);
      }`,
  });
  s.add(new THREE.Mesh(new THREE.SphereGeometry(10, 48, 24), mat));
  return s;
}

const envCache = {};
export function getEnvironment(renderer, name) {
  if (!name) return null;
  if (envCache[name]) return envCache[name];
  const pmrem = new THREE.PMREMGenerator(renderer);
  let tex;
  if (name === "studio") tex = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
  else if (name === "sky") tex = pmrem.fromScene(gradientScene("#4f7fbf", "#dfe7ee", "#5d5a54", "#ffffff"), 0).texture;
  else if (name === "night") tex = pmrem.fromScene(gradientScene("#05081a", "#1a1a2a", "#050505", "#ff8a3a"), 0).texture;
  pmrem.dispose();
  return (envCache[name] = tex);
}
