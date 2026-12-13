// Screen-space edge detection on the depth buffer, for the night and
// cartographic looks.
//
// Two Sobel-style measures, both scaled by distance so thin lines stay thin
// near and far:
//   silhouettes  first derivative of linear depth (a building against what's behind it)
//   creases      second derivative (roof edges and facade corners on one building)
// Lines are either added as light before bloom, so they glow (night), or
// painted over the image as ink (cartographic).

import * as THREE from "three";
import { Pass, FullScreenQuad } from "three/addons/postprocessing/Pass.js";

export class EdgePass extends Pass {
  constructor(camera) {
    super();
    this.camera = camera;
    this.enabled = false;
    this.quad = new FullScreenQuad(new THREE.ShaderMaterial({
      uniforms: {
        tColor: { value: null }, tDepth: { value: null },
        texel: { value: new THREE.Vector2() },
        near: { value: 1 }, far: { value: 1000 },
        color: { value: new THREE.Color("#8fd3ff") },
        strength: { value: 1.5 }, thickness: { value: 1 },
        silhouette: { value: 1 }, crease: { value: 1 },
        ink: { value: 0 }, // 0: add light (glowing lines), 1: paint over (ink lines)
        fade: { value: new THREE.Vector2(1e9, 2e9) }, // distance (m) where lines start / finish dimming
      },
      vertexShader: "varying vec2 vUv; void main() { vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }",
      fragmentShader: /* glsl */ `
        uniform sampler2D tColor, tDepth;
        uniform vec2 texel;
        uniform float near, far, strength, thickness, silhouette, crease;
        uniform vec3 color;
        uniform vec2 fade;
        uniform float ink;
        varying vec2 vUv;
        float lin(vec2 uv) {
          float d = texture2D(tDepth, uv).x;
          return near * far / (far - d * (far - near));
        }
        void main() {
          vec4 base = texture2D(tColor, vUv);
          vec2 o = texel * thickness;
          float c = lin(vUv);
          float tl = lin(vUv + vec2(-o.x,  o.y)), t = lin(vUv + vec2(0.0,  o.y)), tr = lin(vUv + vec2(o.x,  o.y));
          float l  = lin(vUv + vec2(-o.x, 0.0)),                                  r  = lin(vUv + vec2(o.x, 0.0));
          float bl = lin(vUv + vec2(-o.x, -o.y)), b = lin(vUv + vec2(0.0, -o.y)), br = lin(vUv + vec2(o.x, -o.y));
          float gx = (tr + 2.0 * r + br) - (tl + 2.0 * l + bl);
          float gy = (tl + 2.0 * t + tr) - (bl + 2.0 * b + br);
          float sil = sqrt(gx * gx + gy * gy) / c;                       // relative depth jump
          // Inverse depth is affine across a plane in screen space, so its
          // Laplacian is zero on flat roofs and walls and spikes at creases.
          float lap = abs(1.0 / l + 1.0 / r + 1.0 / t + 1.0 / b - 4.0 / c) * c; // relative kink
          float e = max(smoothstep(0.02, 0.08, sil) * silhouette, smoothstep(0.002, 0.012, lap) * crease);
          if (c > far * 0.98) e = 0.0;                                   // background
          e *= 1.0 - 0.65 * smoothstep(fade.x, fade.y, c);               // far lines crowd together: dim them
          vec3 glow = base.rgb + color * e * strength;
          vec3 inked = mix(base.rgb, color, clamp(e * strength, 0.0, 1.0));
          gl_FragColor = vec4(mix(glow, inked, ink), base.a);
        }`,
      depthTest: false, depthWrite: false,
    }));
  }

  get uniforms() { return this.quad.material.uniforms; }

  setSize(w, h) { this.uniforms.texel.value.set(1 / w, 1 / h); }

  render(renderer, writeBuffer, readBuffer) {
    const u = this.uniforms;
    u.tColor.value = readBuffer.texture;
    u.tDepth.value = readBuffer.depthTexture;
    u.near.value = this.camera.near;
    u.far.value = this.camera.far;
    renderer.setRenderTarget(this.renderToScreen ? null : writeBuffer);
    this.quad.render(renderer);
  }

  dispose() { this.quad.dispose(); this.quad.material.dispose(); }
}
