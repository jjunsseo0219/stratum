/**
 * Custom GLSL WebGL2 shaders for Stratum's UnifiedGraph3D:
 * - Instanced billboard ray-sphere / diamond / ring impostor nodes (2 triangles per node)
 * - Instanced GPU vertex-shader quadratic Bezier wikilink arcs (1 draw call, zero CPU tessellation)
 * - GPU depth-blended thread/link line segments (zero CPU updates on camera polar tilt)
 */
import * as THREE from 'three';

export type ImpostorShape = 'sphere' | 'diamond' | 'ring';

export interface ImpostorNodesHandle {
  mesh: THREE.Mesh<THREE.InstancedBufferGeometry, THREE.ShaderMaterial>;
  geometry: THREE.InstancedBufferGeometry;
  material: THREE.ShaderMaterial;
  posAttr: THREE.InstancedBufferAttribute;
  scaleAttr: THREE.InstancedBufferAttribute;
  colorAttr: THREE.InstancedBufferAttribute;
  posArr: Float32Array;
  scaleArr: Float32Array;
  colorArr: Float32Array;
}

export interface GpuBezierArcsHandle {
  lines: THREE.LineSegments<THREE.InstancedBufferGeometry, THREE.ShaderMaterial>;
  geometry: THREE.InstancedBufferGeometry;
  material: THREE.ShaderMaterial;
  startAttr: THREE.InstancedBufferAttribute;
  endAttr: THREE.InstancedBufferAttribute;
  colorAttr: THREE.InstancedBufferAttribute;
  startArr: Float32Array;
  endArr: Float32Array;
  colorArr: Float32Array;
}

export interface GpuThreadLinesHandle {
  lines: THREE.LineSegments<THREE.BufferGeometry, THREE.ShaderMaterial>;
  geometry: THREE.BufferGeometry;
  material: THREE.ShaderMaterial;
  posAttr: THREE.BufferAttribute;
  posArr: Float32Array;
}

const IMPOSTOR_VERT = /* glsl */ `
attribute vec3 aPos;
attribute float aScale;
attribute vec3 aColor;

uniform float uDepthBlend;

varying vec2 vUv;
varying vec3 vColor;

void main() {
  if (aScale <= 0.001) {
    gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
    vUv = vec2(2.0);
    vColor = aColor;
    return;
  }
  vec3 worldCenter = vec3(aPos.x, aPos.y * uDepthBlend, aPos.z);
  vec4 mvCenter = modelViewMatrix * vec4(worldCenter, 1.0);
  // Expand camera-facing quad in view space so impostor stays perfectly round from any angle
  mvCenter.xy += position.xy * aScale;
  vUv = position.xy;
  vColor = aColor;
  gl_Position = projectionMatrix * mvCenter;
}
`;

const SPHERE_FRAG = /* glsl */ `
uniform float uOpacity;

varying vec2 vUv;
varying vec3 vColor;

void main() {
  float r2 = dot(vUv, vUv);
  if (r2 > 1.0) discard;
  float r = sqrt(r2);
  float aa = max(fwidth(r), 0.02);
  float alpha = (1.0 - smoothstep(1.0 - aa, 1.0, r)) * uOpacity;

  // 100% flat solid matte finish (Obsidian-style dot with ultra-subtle edge separation)
  float edge = mix(1.0, 0.90, smoothstep(0.86, 0.99, r));
  gl_FragColor = vec4(vColor * edge, alpha);
}
`;

const DIAMOND_FRAG = /* glsl */ `
uniform float uOpacity;

varying vec2 vUv;
varying vec3 vColor;

void main() {
  float d = abs(vUv.x) + abs(vUv.y);
  if (d > 1.0) discard;
  float aa = max(fwidth(d), 0.025);
  float alpha = (1.0 - smoothstep(1.0 - aa, 1.0, d)) * uOpacity;

  gl_FragColor = vec4(vColor, alpha);
}
`;

const RING_FRAG = /* glsl */ `
uniform float uOpacity;

varying vec2 vUv;
varying vec3 vColor;

void main() {
  float r = length(vUv);
  if (r > 1.0 || r < 0.56) discard;
  float aa = max(fwidth(r), 0.03);
  float outer = 1.0 - smoothstep(1.0 - aa, 1.0, r);
  float inner = smoothstep(0.56, 0.56 + aa, r);
  float alpha = outer * inner * uOpacity;
  if (alpha <= 0.01) discard;
  gl_FragColor = vec4(vColor, alpha);
}
`;

export function createImpostorNodesMesh(
  count: number,
  shape: ImpostorShape,
  initialDepthBlend = 1.0,
  opacity = 0.94
): ImpostorNodesHandle {
  const safeCount = Math.max(0, Math.floor(count));
  const baseQuad = new THREE.PlaneGeometry(2, 2);
  const geometry = new THREE.InstancedBufferGeometry();
  const baseIndex = baseQuad.getIndex();
  if (baseIndex) geometry.setIndex(baseIndex.clone());
  geometry.setAttribute('position', baseQuad.getAttribute('position').clone());
  baseQuad.dispose();

  const alloc = Math.max(1, safeCount);
  const posArr = new Float32Array(alloc * 3);
  const scaleArr = new Float32Array(alloc);
  const colorArr = new Float32Array(alloc * 3);
  colorArr.fill(1.0);

  const posAttr = new THREE.InstancedBufferAttribute(posArr, 3);
  posAttr.setUsage(THREE.DynamicDrawUsage);
  const scaleAttr = new THREE.InstancedBufferAttribute(scaleArr, 1);
  scaleAttr.setUsage(THREE.DynamicDrawUsage);
  const colorAttr = new THREE.InstancedBufferAttribute(colorArr, 3);
  colorAttr.setUsage(THREE.DynamicDrawUsage);

  geometry.setAttribute('aPos', posAttr);
  geometry.setAttribute('aScale', scaleAttr);
  geometry.setAttribute('aColor', colorAttr);
  geometry.instanceCount = safeCount;

  const fragmentShader = shape === 'sphere' ? SPHERE_FRAG : shape === 'diamond' ? DIAMOND_FRAG : RING_FRAG;
  const material = new THREE.ShaderMaterial({
    vertexShader: IMPOSTOR_VERT,
    fragmentShader,
    uniforms: {
      uDepthBlend: { value: initialDepthBlend },
      uOpacity: { value: opacity },
    },
    transparent: true,
    depthTest: true,
    depthWrite: shape !== 'ring',
  });

  const mesh = new THREE.Mesh(geometry, material);
  mesh.frustumCulled = false;

  return {
    mesh,
    geometry,
    material,
    posAttr,
    scaleAttr,
    colorAttr,
    posArr,
    scaleArr,
    colorArr,
  };
}

const BEZIER_ARC_VERT = /* glsl */ `
attribute float aT;
attribute vec3 aStart;
attribute vec3 aEnd;
attribute vec4 aColor;

uniform float uDepthBlend;

varying vec4 vColor;

void main() {
  if (aColor.a <= 0.001) {
    gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
    vColor = vec4(0.0);
    return;
  }
  vec3 p0 = vec3(aStart.x, aStart.y * uDepthBlend, aStart.z);
  vec3 p2 = vec3(aEnd.x, aEnd.y * uDepthBlend, aEnd.z);
  float distXZ = length(p2.xz - p0.xz);
  float archH = (2.0 + distXZ * 0.06) * uDepthBlend;
  vec3 p1 = (p0 + p2) * 0.5;
  p1.y += archH;

  float t = aT;
  float inv = 1.0 - t;
  vec3 pos = inv * inv * p0 + 2.0 * inv * t * p1 + t * t * p2;
  vColor = aColor;
  gl_Position = projectionMatrix * modelViewMatrix * vec4(pos, 1.0);
}
`;

const BEZIER_ARC_FRAG = /* glsl */ `
varying vec4 vColor;

void main() {
  if (vColor.a <= 0.001) discard;
  gl_FragColor = vColor;
}
`;

export function createGpuBezierArcs(
  edgeCount: number,
  arcSegs = 12,
  initialDepthBlend = 1.0
): GpuBezierArcsHandle {
  const safeEdges = Math.max(0, Math.floor(edgeCount));
  const safeSegs = Math.max(1, Math.floor(arcSegs));
  const geometry = new THREE.InstancedBufferGeometry();

  // Static segment vertex positions (required by Three.js drawArraysInstanced vertex count) & t parameters
  const dummyPos = new Float32Array(safeSegs * 2 * 3);
  const tArr = new Float32Array(safeSegs * 2);
  for (let i = 0; i < safeSegs; i++) {
    tArr[i * 2] = i / safeSegs;
    tArr[i * 2 + 1] = (i + 1) / safeSegs;
  }
  geometry.setAttribute('position', new THREE.BufferAttribute(dummyPos, 3));
  geometry.setAttribute('aT', new THREE.BufferAttribute(tArr, 1));

  const alloc = Math.max(1, safeEdges);
  const startArr = new Float32Array(alloc * 3);
  const endArr = new Float32Array(alloc * 3);
  const colorArr = new Float32Array(alloc * 4);

  const startAttr = new THREE.InstancedBufferAttribute(startArr, 3);
  startAttr.setUsage(THREE.DynamicDrawUsage);
  const endAttr = new THREE.InstancedBufferAttribute(endArr, 3);
  endAttr.setUsage(THREE.DynamicDrawUsage);
  const colorAttr = new THREE.InstancedBufferAttribute(colorArr, 4);
  colorAttr.setUsage(THREE.DynamicDrawUsage);

  geometry.setAttribute('aStart', startAttr);
  geometry.setAttribute('aEnd', endAttr);
  geometry.setAttribute('aColor', colorAttr);
  geometry.instanceCount = safeEdges;

  const material = new THREE.ShaderMaterial({
    vertexShader: BEZIER_ARC_VERT,
    fragmentShader: BEZIER_ARC_FRAG,
    uniforms: {
      uDepthBlend: { value: initialDepthBlend },
    },
    transparent: true,
    depthWrite: false,
  });

  const lines = new THREE.LineSegments(geometry, material);
  lines.frustumCulled = false;

  return {
    lines,
    geometry,
    material,
    startAttr,
    endAttr,
    colorAttr,
    startArr,
    endArr,
    colorArr,
  };
}

const THREAD_VERT = /* glsl */ `
uniform float uDepthBlend;

void main() {
  vec3 pos = vec3(position.x, position.y * uDepthBlend, position.z);
  gl_Position = projectionMatrix * modelViewMatrix * vec4(pos, 1.0);
}
`;

const THREAD_FRAG = /* glsl */ `
uniform vec3 uColor;
uniform float uBaseOpacity;
uniform float uDepthBlend;
uniform float uFadeWithDepth;

void main() {
  float fade = mix(1.0, uDepthBlend, uFadeWithDepth);
  float alpha = uBaseOpacity * fade;
  if (alpha <= 0.01) discard;
  gl_FragColor = vec4(uColor, alpha);
}
`;

export function createGpuThreadLines(
  segmentCount: number,
  colorHex: number,
  baseOpacity: number,
  initialDepthBlend = 1.0,
  fadeWithDepth = true
): GpuThreadLinesHandle {
  const alloc = Math.max(0, Math.floor(segmentCount));
  const posArr = new Float32Array(Math.max(1, alloc) * 6);
  const geometry = new THREE.BufferGeometry();
  const posAttr = new THREE.BufferAttribute(posArr, 3);
  posAttr.setUsage(THREE.DynamicDrawUsage);
  geometry.setAttribute('position', posAttr);
  geometry.setDrawRange(0, alloc * 2);

  const material = new THREE.ShaderMaterial({
    vertexShader: THREAD_VERT,
    fragmentShader: THREAD_FRAG,
    uniforms: {
      uColor: { value: new THREE.Color(colorHex) },
      uBaseOpacity: { value: baseOpacity },
      uDepthBlend: { value: initialDepthBlend },
      uFadeWithDepth: { value: fadeWithDepth ? 1.0 : 0.0 },
    },
    transparent: true,
    depthWrite: false,
  });

  const lines = new THREE.LineSegments(geometry, material);
  lines.frustumCulled = false;

  return {
    lines,
    geometry,
    material,
    posAttr,
    posArr,
  };
}
