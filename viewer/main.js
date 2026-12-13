// Lidar cities: WebGL viewer.
// A picker lists every exported city (viewer/data/cities.json); choosing one
// rebuilds the same carved block as build_city.py from its packed heightfield,
// with orbit controls and a movable sun (manual angles or the real local sun).
//
// URL: ?city=<slug> opens a city directly; add &res=0.5 for the 0.5 m grid
// (4x the triangles; needs a strong GPU).
//
// Cities exported with surface classes (classes_<res>.bin: water from the lidar,
// roads from OpenStreetMap, bridge decks from both, trees, parks) get tinted vertex colors.

import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { createPanel } from "./panel.js";
import { EffectComposer } from "three/addons/postprocessing/EffectComposer.js";
import { RenderPass } from "three/addons/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/addons/postprocessing/UnrealBloomPass.js";
import { OutputPass } from "three/addons/postprocessing/OutputPass.js";
import { EdgePass } from "./edges.js";
import { LOOKS, addSurfaceAttributes, createLookMaterial, setLookUniforms, getEnvironment } from "./looks.js";

const BASE_THICKNESS = 30; // meters below the lowest point, as in build_city.py

const $ = (id) => document.getElementById(id);
const statusEl = $("status"), hudEl = $("hud"), pickerEl = $("picker"), stageEl = $("stage");
const setStatus = (t) => { statusEl.textContent = t; statusEl.style.display = t ? "grid" : "none"; };

// ---------------------------------------------------------------- renderer / scene (shared by all cities)
const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
renderer.setSize(innerWidth, innerHeight);
renderer.toneMapping = THREE.AgXToneMapping;
renderer.toneMappingExposure = 1.45;
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFShadowMap;
renderer.shadowMap.autoUpdate = false; // static scene: re-render shadows only when something moves
stageEl.appendChild(renderer.domElement);

const scene = new THREE.Scene();
scene.background = new THREE.Color("#c9ccd1");

// Three.js is Y-up: x = east, y = up, z = south (row 0 of the grid is north).
const camera = new THREE.PerspectiveCamera(35, innerWidth / innerHeight, 5, 50000);
const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.screenSpacePanning = true;
controls.maxPolarAngle = Math.PI / 2 - 0.03;
controls.minDistance = 50;

const params = {
  color: "#efeeea", roughness: 0.9, exaggeration: 1.0,
  realSun: false, azimuth: 290, elevation: 32, date: "", hour: 15.5,
  sunIntensity: 3.6, ambient: 1.0, shadowSoftness: 2,
  look: new URLSearchParams(location.search).get("look") in LOOKS ? new URLSearchParams(location.search).get("look") : "current",
  tint: true, waterTint: "#7fa6d6", roadTint: "#8a8b90", bridgeTint: "#a7a39b",
  treeTint: "#8fae7a", parkTint: "#c6d9ad",
};

const material = new THREE.MeshStandardMaterial({
  color: params.color, roughness: params.roughness, metalness: 0, flatShading: true,
});
const wallMaterial = material.clone();
wallMaterial.side = THREE.DoubleSide;
// The top surface gets its own material so only it uses vertex colors (the
// tints multiply the model color; untinted cells are white = no change).
const terrainMaterial = material.clone();
const allMaterials = [material, wallMaterial, terrainMaterial];
const lookMaterial = createLookMaterial(); // prototype material looks (looks.js)

// "Table" under the block that only shows the block's shadow.
const table = new THREE.Mesh(new THREE.PlaneGeometry(1, 1).rotateX(-Math.PI / 2),
  new THREE.ShadowMaterial({ opacity: 0.18, depthWrite: false })); // no depth: keeps it out of edge detection
table.position.y = -BASE_THICKNESS - 0.5;
table.receiveShadow = true;
scene.add(table);

const hemi = new THREE.HemisphereLight("#eef2f7", "#8d877e", params.ambient);
const DEFAULT_SKY = ["#eef2f7", "#8d877e"], DEFAULT_SUN = "#fff6ea";
scene.add(hemi);

const sun = new THREE.DirectionalLight("#fff6ea", params.sunIntensity);
sun.castShadow = true;
const maxTex = renderer.capabilities.maxTextureSize;
sun.shadow.mapSize.set(Math.min(8192, maxTex), Math.min(8192, maxTex));
sun.shadow.bias = -0.0003;
sun.shadow.normalBias = 0.6;
sun.shadow.radius = params.shadowSoftness;
scene.add(sun, sun.target);

// Post-processing for looks that need it (night: edge lines + bloom). Only
// used while such a look is active. The render target keeps depth for edges.
const composer = new EffectComposer(renderer, new THREE.WebGLRenderTarget(1, 1,
  { type: THREE.HalfFloatType, depthTexture: new THREE.DepthTexture(1, 1) }));
composer.setSize(innerWidth, innerHeight);
composer.addPass(new RenderPass(scene, camera));
const edgePass = new EdgePass(camera);
composer.addPass(edgePass);
const bloomPass = new UnrealBloomPass(new THREE.Vector2(innerWidth, innerHeight), 0.8, 0.5, 0.6);
composer.addPass(bloomPass);
composer.addPass(new OutputPass());

// ---------------------------------------------------------------- city state
let manifest = [];
let city = null; // { info, meta, heights, W, H, R, S, widthM, depthM, span, perimeter, meshes }
let loadToken = 0;

async function fetchWithProgress(url, label) {
  const resp = await fetch(url);
  if (!resp.ok) throw new Error(`${url}: HTTP ${resp.status}`);
  if (!resp.body) return resp.arrayBuffer();
  // Content-Length is the size on the wire. Hosts like GitHub Pages gzip the
  // .bin files, so the decoded stream is larger: never size a buffer from it.
  // Use it only for an approximate progress readout.
  const wire = +resp.headers.get("Content-Length") || 0;
  const gzipped = /gzip|br|deflate|zstd/i.test(resp.headers.get("Content-Encoding") || "");
  const chunks = [];
  let got = 0;
  const reader = resp.body.getReader();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    chunks.push(value);
    got += value.length;
    if (wire && !gzipped) setStatus(`${label} ${Math.min(99, Math.round((got / wire) * 100))}%`);
    else setStatus(`${label} ${(got / 1e6).toFixed(1)} MB`);
  }
  const buf = new Uint8Array(got);
  for (let i = 0, off = 0; i < chunks.length; off += chunks[i].length, i++) buf.set(chunks[i], off);
  return buf.buffer;
}

// Per-vertex tint from the surface class grid (codes from city.json "surfaces").
function surfaceColors(c) {
  const codes = c.info.surfaces.codes;
  const lut = new Float32Array(256 * 3).fill(1);
  const put = (code, hex) => { if (code == null) return; const col = new THREE.Color(hex); lut.set([col.r, col.g, col.b], code * 3); };
  put(codes.water, params.waterTint);
  put(codes.road, params.roadTint);
  put(codes.bridge, params.bridgeTint);
  put(codes.tree, params.treeTint);
  put(codes.park, params.parkTint);
  const out = new Float32Array(c.W * c.H * 3);
  for (let i = 0; i < c.classes.length; i++) {
    const k = c.classes[i] * 3;
    out[i * 3] = lut[k]; out[i * 3 + 1] = lut[k + 1]; out[i * 3 + 2] = lut[k + 2];
  }
  return out;
}

function applyTint() {
  if (!city || params.look !== "current") return;
  const g = city.meshes.terrain.geometry;
  const on = params.tint && !!city.classes;
  if (on) g.setAttribute("color", new THREE.BufferAttribute(surfaceColors(city), 3));
  else g.deleteAttribute("color");
  if (terrainMaterial.vertexColors !== on) { terrainMaterial.vertexColors = on; terrainMaterial.needsUpdate = true; }
  updateHud();
  invalidate();
}

// Switch the whole model between the current tinted material and a prototype look.
function applyLook() {
  const look = LOOKS[params.look];
  const proto = params.look !== "current";
  const q = new URLSearchParams(location.search);
  if (proto) q.set("look", params.look); else q.delete("look");
  history.replaceState(history.state, "", q.toString() ? `?${q}` : location.pathname);
  sSurfaces.show(!proto && !!city?.classes);
  if (!city) return;
  const baseMats = [material, wallMaterial];
  if (proto) {
    if (!city.meshes.terrain.geometry.getAttribute("surf")) addSurfaceAttributes(city, city.meshes.terrain.geometry);
    setLookUniforms(look);
    city.meshes.terrain.material = lookMaterial;
    scene.background.set(look.bg);
    renderer.toneMappingExposure = look.exposure;
    renderer.toneMapping = look.toneMapping === "neutral" ? THREE.NeutralToneMapping : THREE.AgXToneMapping;
    scene.environment = getEnvironment(renderer, look.env);
    scene.environmentIntensity = look.envIntensity ?? 1;
    sun.color.set(look.sunColor ?? DEFAULT_SUN);
    hemi.color.set((look.sky ?? DEFAULT_SKY)[0]); hemi.groundColor.set((look.sky ?? DEFAULT_SKY)[1]);
    baseMats.forEach((m) => { m.color.set(look.base.color); m.roughness = look.base.rough; m.metalness = look.base.metal; });
    if (look.bloom) Object.assign(bloomPass, look.bloom);
    bloomPass.enabled = !!look.bloom;
    edgePass.enabled = !!look.edges;
    if (look.edges) {
      params.edgeColor = look.edges.color; params.edgeStrength = look.edges.strength;
      params.edgeThickness = look.edges.thickness; params.edgeCreases = look.edges.crease > 0;
      panel.update();
      applyEdges();
    }
    sEdges.show(!!look.edges);
    hudEl.style.color = look.dark ? "#e8e6e0" : "";
  } else {
    city.meshes.terrain.material = terrainMaterial;
    scene.background.set("#c9ccd1");
    renderer.toneMappingExposure = 1.45;
    renderer.toneMapping = THREE.AgXToneMapping;
    scene.environment = null;
    sun.color.set(DEFAULT_SUN);
    hemi.color.set(DEFAULT_SKY[0]); hemi.groundColor.set(DEFAULT_SKY[1]);
    baseMats.forEach((m) => { m.color.set(params.color); m.roughness = params.roughness; m.metalness = 0; });
    hudEl.style.color = "";
    sEdges.show(false);
    applyTint();
  }
  updateSun();
}

function buildTerrain(c) {
  const { W, H, R, S, heights } = c;
  const pos = new Float32Array(W * H * 3);
  for (let r = 0, i = 0; r < H; r++) {
    const z = (r - (H - 1) / 2) * R;
    for (let col = 0; col < W; col++, i++) {
      pos[i * 3] = (col - (W - 1) / 2) * R;
      pos[i * 3 + 1] = heights[i] * S;
      pos[i * 3 + 2] = z;
    }
  }
  const idx = new Uint32Array((W - 1) * (H - 1) * 6);
  for (let r = 0, k = 0; r < H - 1; r++) {
    for (let col = 0; col < W - 1; col++) {
      const a = r * W + col, b = a + 1, d = a + W, e = d + 1; // NW, NE, SW, SE
      idx[k++] = a; idx[k++] = d; idx[k++] = e;
      idx[k++] = a; idx[k++] = e; idx[k++] = b;
    }
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.BufferAttribute(pos, 3));
  g.setIndex(new THREE.BufferAttribute(idx, 1));
  g.computeVertexNormals(); // used by shadow normalBias; shading itself is flat
  g.computeBoundingSphere();
  return g;
}

function perimeterOf(W, H) {
  const p = [];
  for (let c = 0; c < W - 1; c++) p.push([H - 1, c]);
  for (let r = H - 1; r > 0; r--) p.push([r, W - 1]);
  for (let c = W - 1; c > 0; c--) p.push([0, c]);
  for (let r = 0; r < H - 1; r++) p.push([r, 0]);
  return p;
}

function buildWalls(c, exaggeration) {
  const { W, H, R, S, heights, perimeter } = c;
  const n = perimeter.length, pos = new Float32Array(n * 18);
  const P = ([r, col], top) => [(col - (W - 1) / 2) * R,
    top ? heights[r * W + col] * S * exaggeration : -BASE_THICKNESS, (r - (H - 1) / 2) * R];
  for (let i = 0; i < n; i++) {
    const p0 = perimeter[i], p1 = perimeter[(i + 1) % n];
    const t0 = P(p0, true), t1 = P(p1, true), b0 = P(p0, false), b1 = P(p1, false);
    pos.set([...t0, ...b0, ...b1, ...t0, ...b1, ...t1], i * 18);
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.BufferAttribute(pos, 3));
  g.computeVertexNormals();
  return g;
}

function disposeCity() {
  if (!city) return;
  for (const m of Object.values(city.meshes)) { scene.remove(m); m.geometry.dispose(); }
  city = null;
}

// ---------------------------------------------------------------- analytics
// One Umami page view per screen: the picker, or a city's model. The URL sent keeps only ?city, so
// a city's views aren't split by look or resolution. Does nothing if the script didn't load.
let trackedUrl = null;
function trackView() {
  const slug = pickerEl.classList.contains("open") ? null : new URLSearchParams(location.search).get("city");
  const url = location.pathname + (slug ? `?city=${encodeURIComponent(slug)}` : "");
  if (url === trackedUrl) return;
  const referrer = trackedUrl;
  trackedUrl = url;
  window.umami?.track((props) => ({ ...props, url, title: document.title, referrer: referrer ?? props.referrer }));
}

async function loadCity(slug, { push = true } = {}) {
  const info = manifest.find((c) => c.slug === slug);
  if (!info) { openPicker(); return; }
  const token = ++loadToken;
  closePicker();
  if (push) {
    const q = new URLSearchParams(location.search);
    q.set("city", slug);
    history.pushState({ city: slug }, "", `?${q}`);
  }
  document.title = `${info.name} · Lidar cities`;
  trackView();
  // The deployed data may ship only the 1 m grids; fall back if 0.5 m isn't there.
  const wantFine = new URLSearchParams(location.search).get("res") === "0.5";
  const res = wantFine && (info.resolutions ?? []).includes("0p5m") ? "0p5m" : "1m";

  setStatus(`Loading ${info.name}…`);
  let meta, heights, classes = null;
  try {
    meta = await (await fetch(`data/${slug}/height_${res}.json`)).json();
    heights = new Uint16Array(await fetchWithProgress(`data/${slug}/height_${res}.bin`, `Loading ${info.name}…`));
  } catch (err) {
    setStatus(`Couldn't load ${info.name}: ${err.message}`);
    return;
  }
  if (info.surfaces) {
    try { // optional: without it the model is simply untinted
      classes = new Uint8Array(await fetchWithProgress(`data/${slug}/classes_${res}.bin`, `Loading ${info.name} surfaces…`));
      if (classes.length !== meta.width * meta.height) throw new Error(`size ${classes.length}`);
    } catch (err) {
      console.warn(`surface classes for ${slug} unavailable: ${err.message}`);
      classes = null;
    }
  }
  if (token !== loadToken) return; // user picked another city meanwhile

  setStatus(`Building ${info.name}…`);
  await new Promise(requestAnimationFrame); // let the status paint before the heavy loop
  disposeCity();

  const W = meta.width, H = meta.height, R = meta.resolution_m;
  const c = { info, meta, heights, classes, W, H, R, S: meta.scale_m,
    widthM: (W - 1) * R, depthM: (H - 1) * R, perimeter: perimeterOf(W, H), meshes: {} };
  c.span = Math.max(c.widthM, c.depthM);

  const terrain = new THREE.Mesh(buildTerrain(c), terrainMaterial);
  terrain.castShadow = terrain.receiveShadow = true;
  terrain.scale.y = params.exaggeration;
  const walls = new THREE.Mesh(buildWalls(c, params.exaggeration), wallMaterial);
  walls.castShadow = walls.receiveShadow = true;
  const bottom = new THREE.Mesh(new THREE.PlaneGeometry(c.widthM, c.depthM).rotateX(Math.PI / 2), material);
  bottom.position.y = -BASE_THICKNESS;
  c.meshes = { terrain, walls, bottom };
  scene.add(terrain, walls, bottom);
  city = c;

  table.scale.set(c.span * 8, 1, c.span * 8);
  camera.far = c.span * 12;
  camera.updateProjectionMatrix();
  controls.maxDistance = c.span * 5;

  if (!params.date) params.date = todayIn(info.tz);
  if (!params.realSun) {
    // Default sun: 75° clockwise of the hero camera direction (raking side light,
    // as in the Seattle render), so every city's hero view starts well lit.
    params.azimuth = ((info.view_from ?? 215) + 75) % 360;
    panel.update();
  }
  $("back").style.display = "flex";
  panel.title(info.name, info.area);
  cRealSun.name(`Real ${info.name} sun`);
  sSurfaces.show(!!classes);
  panel.show();
  resize(); // on phones the sheet now takes its share of the screen: size the canvas before framing the view
  applyTint();
  applyLook();
  setView("hero");
  updateSun();
  setStatus("");
}

// ---------------------------------------------------------------- sun position
const todayIn = (tz) => new Date().toLocaleDateString("en-CA", { timeZone: tz });

// Time-zone offset (minutes) of tz at a given instant, via Intl.
function tzOffsetMinutes(date, tz) {
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", {
    timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit",
  }).formatToParts(date).map((x) => [x.type, x.value]));
  return (Date.UTC(+p.year, p.month - 1, +p.day, +p.hour, +p.minute, +p.second) - date.getTime()) / 60000;
}

function localTimeToUTC(dateStr, hour, tz) {
  const [y, m, d] = dateStr.split("-").map(Number);
  const naive = Date.UTC(y, m - 1, d) + hour * 3600e3;
  let utc = naive - tzOffsetMinutes(new Date(naive), tz) * 60000;
  utc = naive - tzOffsetMinutes(new Date(utc), tz) * 60000; // settle DST edges
  return new Date(utc);
}

// Low-precision solar position (good to a fraction of a degree, plenty for shading).
function solarPosition(date, lat, lon) {
  const rad = Math.PI / 180;
  const d = date.getTime() / 86400000 + 2440587.5 - 2451545.0;
  const g = (357.529 + 0.98560028 * d) * rad;
  const q = 280.459 + 0.98564736 * d;
  const L = (q + 1.915 * Math.sin(g) + 0.020 * Math.sin(2 * g)) * rad;
  const e = (23.439 - 0.00000036 * d) * rad;
  const ra = Math.atan2(Math.cos(e) * Math.sin(L), Math.cos(L));
  const dec = Math.asin(Math.sin(e) * Math.sin(L));
  const gmst = (18.697374558 + 24.06570982441908 * d) % 24;
  const ha = (gmst * 15 + lon) * rad - ra;
  const phi = lat * rad;
  const el = Math.asin(Math.sin(phi) * Math.sin(dec) + Math.cos(phi) * Math.cos(dec) * Math.cos(ha));
  const az = Math.atan2(-Math.sin(ha) * Math.cos(dec),
    Math.sin(dec) * Math.cos(phi) - Math.cos(dec) * Math.sin(phi) * Math.cos(ha));
  return { azimuth: ((az / rad) + 360) % 360, elevation: el / rad };
}

function fitShadowCamera() {
  const reach = Math.hypot(city.widthM, city.depthM) / 2 * 1.15;
  const top = city.meta.relief_m * params.exaggeration;
  const dist = city.span * 2;
  const cam = sun.shadow.camera;
  cam.left = -reach; cam.right = reach; cam.top = reach; cam.bottom = -reach;
  cam.near = dist - reach - top - BASE_THICKNESS;
  cam.far = dist + reach + top + BASE_THICKNESS;
  cam.updateProjectionMatrix();
  return dist;
}

const fmtHour = (h) => `${String(Math.floor(h)).padStart(2, "0")}:${String(Math.round((h % 1) * 60)).padStart(2, "0")}`;

function updateSun() {
  if (!city) return;
  const { info } = city;
  let { azimuth, elevation } = params;
  if (params.realSun) {
    const [lon, lat] = info.center;
    ({ azimuth, elevation } = solarPosition(localTimeToUTC(params.date, params.hour, info.tz), lat, lon));
    params.azimuth = Math.round(azimuth * 10) / 10;
    params.elevation = Math.round(elevation * 10) / 10;
    cAz.update(); cEl.update();
  }
  const up = Math.max(elevation, -5) * Math.PI / 180, az = azimuth * Math.PI / 180;
  // Direction toward the sun: east = +x, north = -z, up = +y.
  const dir = new THREE.Vector3(Math.sin(az) * Math.cos(up), Math.sin(up), -Math.cos(az) * Math.cos(up));
  sun.position.copy(dir.multiplyScalar(fitShadowCamera()));
  sun.target.position.set(0, 0, 0);
  const daylight = THREE.MathUtils.smoothstep(elevation, -2, 6);
  const look = LOOKS[params.look];
  sun.intensity = params.sunIntensity * daylight * (look.sun ?? 1);
  hemi.intensity = params.ambient * (0.35 + 0.65 * daylight) * (look.ambient ?? 1);

  city.sunLine = (params.realSun ? `${params.date} ${fmtHour(params.hour)} ${info.name} time · ` : "") +
    `sun <b>${azimuth.toFixed(0)}°</b> az, <b>${elevation.toFixed(0)}°</b> el` +
    (elevation < 0 ? " (below horizon)" : "");
  updateHud();
  invalidate(true);
}

function updateHud() {
  if (!city) return;
  const roads = params.tint && city.classes && city.info.surfaces?.roads;
  const look = LOOKS[params.look];
  hudEl.innerHTML = (params.look !== "current" ? `<b>${look.label}</b>: ${look.blurb}<br>` : "") +
    `${city.sunLine ?? ""}<br>USGS 3DEP ${city.info.survey.project} · ${city.R} m grid` +
    (roads ? ` · roads &amp; parks <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">© OpenStreetMap contributors</a>` : "");
}

// On phones the caption stays closed behind the Info button (see the media query in index.html).
const infoBtn = $("info");
const showInfo = (on) => { hudEl.classList.toggle("open", on); infoBtn.setAttribute("aria-expanded", on); };
infoBtn.addEventListener("click", () => showInfo(!hudEl.classList.contains("open")));
addEventListener("pointerdown", (e) => { if (!e.target.closest("#info, #hud")) showInfo(false); });
addEventListener("keydown", (e) => { if (e.key === "Escape") showInfo(false); });

// ---------------------------------------------------------------- views
// Each city's hero view looks from its `view_from` compass direction.
const FRAMED_ASPECT = 1.25;
const views = {
  hero(s, vf) {
    camera.position.set(Math.sin(vf) * 1.375 * s, 0.70 * s, -Math.cos(vf) * 1.375 * s);
    controls.target.set(-Math.sin(vf) * 0.058 * s, 0, Math.cos(vf) * 0.058 * s);
  },
  top(s) { camera.position.set(0, s * 1.9, 0.001); controls.target.set(0, 0, 0); },
  street(s, vf) {
    camera.position.set(Math.sin(vf) * 0.52 * s, 0.12 * s, -Math.cos(vf) * 0.52 * s);
    controls.target.set(-Math.sin(vf) * 0.07 * s, 40, Math.cos(vf) * 0.07 * s);
  },
};
function setView(name) {
  if (!city) return;
  views[name](city.span, (city.info.view_from ?? 215) * Math.PI / 180);
  // The presets fill the width at FRAMED_ASPECT; on narrower (phone) viewports
  // dolly back by the ratio so the same width stays in frame.
  const back = Math.max(1, FRAMED_ASPECT / camera.aspect);
  camera.position.sub(controls.target).multiplyScalar(back).add(controls.target);
  controls.update();
  invalidate();
}

// ---------------------------------------------------------------- controls (panel.js)
const panel = createPanel($("panel"));
const deg = (v) => `${Math.round(v)}°`;
const fixed = (n, unit = "") => (v) => v.toFixed(n) + unit;

const sSun = panel.section("Sun");
const cRealSun = sSun.checkbox(params, "realSun", "Real local sun", { onChange: () => { toggleSunMode(); updateSun(); } });
const cDate = sSun.date(params, "date", "Date", { onChange: updateSun });
const cHour = sSun.slider(params, "hour", "Local time", 0, 24, 0.25, { format: fmtHour, onChange: updateSun });
const cAz = sSun.slider(params, "azimuth", "Azimuth", 0, 360, 1, { format: deg, onChange: updateSun });
const cEl = sSun.slider(params, "elevation", "Elevation", 2, 90, 1, { format: deg, onChange: updateSun });
sSun.slider(params, "sunIntensity", "Sun strength", 0, 8, 0.1, { format: fixed(1), onChange: updateSun });
sSun.slider(params, "ambient", "Sky fill", 0, 3, 0.05, { format: fixed(2), onChange: updateSun });
sSun.slider(params, "shadowSoftness", "Shadow blur", 0, 6, 0.5, { format: fixed(1), onChange: (v) => { sun.shadow.radius = v; invalidate(true); } });
function toggleSunMode() {
  const real = params.realSun;
  cDate.show(real); cHour.show(real);
  cAz.enable(!real); cEl.enable(!real);
}

const sModel = panel.section("Model");
panel.top(sModel).select(params, "look", "Look", Object.entries(LOOKS).map(([k, v]) => [k, v.label]), { onChange: applyLook });
sModel.color(params, "color", "Color", { onChange: (v) => { allMaterials.forEach((m) => m.color.set(v)); invalidate(); } });
sModel.slider(params, "roughness", "Roughness", 0, 1, 0.01, { format: fixed(2), onChange: (v) => {
  allMaterials.forEach((m) => { m.roughness = v; }); invalidate();
} });
sModel.slider(params, "exaggeration", "Vertical scale", 0.5, 4, 0.05, { format: fixed(2, "×"), onChange: (v) => {
  if (!city) return;
  city.meshes.terrain.scale.y = v;
  city.meshes.walls.geometry.dispose();
  city.meshes.walls.geometry = buildWalls(city, v);
  updateSun();
} });

const sSurfaces = panel.section("Surfaces");
sSurfaces.checkbox(params, "tint", "Tint surfaces", { onChange: applyTint });
for (const [key, name] of [["waterTint", "Water"], ["roadTint", "Roads"], ["bridgeTint", "Bridge decks"], ["treeTint", "Trees"], ["parkTint", "Parks"]])
  sSurfaces.color(params, key, name, { onChange: applyTint });

// Edge lines (looks with `edges`: night, cartographic).
function applyEdges() {
  const u = edgePass.uniforms;
  u.color.value.set(params.edgeColor);
  u.strength.value = params.edgeStrength;
  u.thickness.value = params.edgeThickness;
  u.crease.value = params.edgeCreases ? 1 : 0;
  u.ink.value = LOOKS[params.look].edges?.ink ? 1 : 0;
  if (city) u.fade.value.set(city.span * 0.6, city.span * 1.8);
  invalidate();
}
Object.assign(params, { edgeColor: "#505050", edgeStrength: 0.7, edgeThickness: 0.5, edgeCreases: true });
const sEdges = panel.section("Edges");
sEdges.color(params, "edgeColor", "Color", { onChange: applyEdges });
sEdges.slider(params, "edgeStrength", "Strength", 0, 4, 0.05, { format: fixed(2), onChange: applyEdges });
sEdges.slider(params, "edgeThickness", "Thickness", 0.5, 3, 0.25, { format: fixed(2, "px"), onChange: applyEdges });
sEdges.checkbox(params, "edgeCreases", "Roof & corner creases", { onChange: applyEdges });
sEdges.show(false);

const sView = panel.section("View");
sView.buttons([["Hero", () => setView("hero")], ["Top down", () => setView("top")], ["Low angle", () => setView("street")],
  ["Save screenshot", screenshot, true]]);
toggleSunMode();

// ---------------------------------------------------------------- picker
const surveyYear = (s) => (`${s.project} ${s.ept}`.match(/20\d\d/) || [""])[0];

const cityHref = (slug) => {
  const q = new URLSearchParams(location.search);
  q.set("city", slug);
  return `?${q}`;
};
// A plain click loads the model in place; modified clicks (new tab, etc.) follow the link.
const openOnClick = (a, slug) => a.addEventListener("click", (e) => {
  if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button) return;
  e.preventDefault();
  loadCity(slug());
});

let previewSlug = null;
// Wide screens show one large plate beside the list; narrow ones expand the chosen row in place.
const wide = matchMedia("(min-width: 1000px)"), canHover = matchMedia("(hover: hover)");
const statsLine = (c) => {
  const km = (m) => (m / 1000).toFixed(1), year = surveyYear(c.survey);
  return `${km(c.width_m)} × ${km(c.depth_m)} km · ${Math.round(c.relief_m)} m relief${year ? ` · ${year} survey` : ""}`;
};
const showPlate = (img, c) => {
  img.src = `data/${c.slug}/plate.png`;
  img.alt = `Shaded relief of ${c.name} seen from above`;
};
const thumbFallback = (img) => img.addEventListener("error", () => { // data releases before data-v4 have no plate.png
  if (img.src.endsWith("plate.png")) img.src = img.src.replace(/plate\.png$/, "thumb.png");
});
const plateImg = $("plate-img");
thumbFallback(plateImg);
openOnClick($("plate-open"), () => previewSlug);

// Marks one row as chosen (none for a null slug). The chosen row is expanded on narrow screens.
function markRow(slug) {
  for (const row of $("cities").children) {
    const on = row.dataset.slug === slug;
    row.classList.toggle("on", on);
    row.querySelector(".row-name")?.setAttribute("aria-expanded", on);
    const img = row.querySelector("img");
    if (on && img && !img.getAttribute("src")) showPlate(img, manifest.find((m) => m.slug === slug));
  }
}

// Chooses a city: its row, and the large plate and caption that wide screens show beside the list.
function setPreview(slug) {
  const c = manifest.find((m) => m.slug === slug);
  if (!c) return;
  markRow(slug);
  if (previewSlug === slug) return;
  previewSlug = slug;
  showPlate(plateImg, c);
  $("plate-name").textContent = `${c.name}, ${c.state}`;
  $("plate-area").textContent = c.area;
  $("plate-stats").textContent = statsLine(c);
  $("plate-open").href = cityHref(slug);
}
// Rows can all be collapsed on a narrow screen, but the plate always shows a city.
wide.addEventListener("change", () => { if (wide.matches && previewSlug) markRow(previewSlug); });

function renderPicker() {
  const rows = $("cities");
  $("plate").hidden = !manifest.length;
  if (!manifest.length) {
    rows.innerHTML = `<div class="empty">No cities exported yet. Run <code>mise run cities</code>.</div>`;
    return;
  }
  $("city-count").textContent = `${manifest.length} US downtowns`;
  rows.replaceChildren(...[...manifest].sort((a, b) => a.name.localeCompare(b.name)).map((c) => {
    const el = (tag, cls, text) => {
      const e = document.createElement(tag);
      e.className = cls;
      if (text) e.textContent = text;
      return e;
    };
    const link = (cls, text) => {
      const a = el("a", cls, text);
      a.href = cityHref(c.slug);
      openOnClick(a, () => c.slug);
      return a;
    };
    const row = el("div", "row");
    row.dataset.slug = c.slug;
    const name = el("button", "row-name", c.name);
    name.setAttribute("aria-controls", `panel-${c.slug}`);
    const open = link("row-open", "Open");
    open.setAttribute("aria-label", `Open the ${c.name} model`);

    // The preview a narrow screen shows under the row. Its image loads when the row first expands.
    const panel = el("div", "row-panel");
    panel.id = `panel-${c.slug}`;
    const img = el("img", "");
    thumbFallback(img);
    const cap = el("div", "row-cap");
    cap.append(el("div", "plate-area", `${c.area}, ${c.state}`), el("div", "mono", statsLine(c)), link("plate-open", "Open model"));
    panel.append(img, cap);

    // Hover and focus only preview on wide screens: a tap fires both before its click, which
    // would expand the row and then collapse it again.
    row.addEventListener("mouseenter", () => { if (wide.matches && canHover.matches) setPreview(c.slug); });
    name.addEventListener("focus", () => { if (wide.matches) setPreview(c.slug); });
    name.addEventListener("click", () => {
      if (wide.matches) return setPreview(c.slug);
      if (row.classList.contains("on")) return markRow(null);
      setPreview(c.slug);
      row.scrollIntoView({ block: "nearest", behavior: "smooth" }); // the row above may have collapsed
    });
    row.append(name, open, panel);
    return row;
  }));
  const start = city?.info.slug ?? previewSlug ?? manifest[0].slug;
  previewSlug = null; // force a repaint of the plate
  setPreview(start);
  if (!wide.matches && !city) markRow(null); // start with the whole list in view
}

function openPicker({ push = false } = {}) {
  renderPicker();
  $("close").hidden = !city;
  pickerEl.classList.add("open");
  if (push) {
    const q = new URLSearchParams(location.search);
    q.delete("city");
    history.pushState({}, "", q.toString() ? `?${q}` : location.pathname);
  }
  document.title = "Lidar cities";
  trackView();
  pickerEl.querySelector(".row.on .row-name")?.focus({ preventScroll: true });
}

function closePicker() { pickerEl.classList.remove("open"); }

$("back").addEventListener("click", () => openPicker({ push: true }));
$("close").addEventListener("click", () => history.back());
addEventListener("keydown", (e) => { if (e.key === "Escape" && city && pickerEl.classList.contains("open")) history.back(); });
addEventListener("popstate", () => route({ push: false }));

function route({ push }) {
  const slug = new URLSearchParams(location.search).get("city");
  if (slug && manifest.some((c) => c.slug === slug)) {
    if (city?.info.slug === slug) { closePicker(); document.title = `${city.info.name} · Lidar cities`; trackView(); }
    else loadCity(slug, { push });
  } else {
    openPicker();
  }
}

// ---------------------------------------------------------------- render loop (on demand)
let needsRender = true;
function invalidate(shadows = false) {
  needsRender = true;
  if (shadows) renderer.shadowMap.needsUpdate = true;
}

function draw() {
  const look = LOOKS[params.look];
  if (look.bloom || look.edges) composer.render(); else renderer.render(scene, camera);
}

function screenshot() {
  draw();
  renderer.domElement.toBlob((blob) => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${city?.info.slug ?? "city"}-lidar-${Date.now()}.png`;
    a.click();
    URL.revokeObjectURL(a.href);
  });
}

// The canvas fills #stage. CSS decides what that is: the whole window on
// desktop (the panel floats over it), the area above the control sheet on phones.
function resize() {
  const w = stageEl.clientWidth, h = stageEl.clientHeight;
  const size = renderer.getSize(new THREE.Vector2());
  if (!w || !h || (size.x === w && size.y === h)) return;
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
  renderer.setSize(w, h);
  composer.setSize(w, h);
  // setSize clears the canvas, and a ResizeObserver runs after this frame's
  // animation callback: draw now, or the cleared canvas is what gets painted.
  if (city) { draw(); needsRender = false; } else invalidate();
}
new ResizeObserver(resize).observe(stageEl);
controls.addEventListener("change", () => invalidate());

renderer.setAnimationLoop((t) => {
  controls.update(); // drives damping; fires "change" while moving
  if (LOOKS[params.look].animated) { setLookUniforms(null, t / 1000); needsRender = true; } // rippling water
  if (needsRender && city) { draw(); needsRender = false; }
});

// ---------------------------------------------------------------- start
try {
  manifest = await (await fetch("data/cities.json", { cache: "no-cache" })).json();
} catch {
  manifest = [];
}
route({ push: false });

window.__viewer = { panel, params, updateSun, applyTint, applyLook, controls, setView, invalidate, renderer, scene, camera, loadCity, openPicker,
  get city() { return city; } }; // for scripting/tests
