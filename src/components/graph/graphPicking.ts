/**
 * Zero-allocation analytical ray-sphere node picking for UnifiedGraph3D.
 * Replaces triangle-level Three.js Raycaster.intersectObjects (~200k triangles -> pure typed-array math).
 */
import * as THREE from 'three';

export type PickNodeKind = 'doc' | 'tag' | 'unresolved';

export interface PickLayer {
  kind: PickNodeKind;
  count: number;
  posArr: Float32Array;
  scaleArr: Float32Array;
  visible: boolean;
  hitScaleMultiplier?: number;
}

export interface PickResult {
  kind: PickNodeKind;
  index: number;
  point: THREE.Vector3;
  distance: number;
}

export function pickGraphNode(ray: THREE.Ray, depthBlend: number, layers: PickLayer[]): PickResult | null {
  const ox = ray.origin.x;
  const oy = ray.origin.y;
  const oz = ray.origin.z;
  const dx = ray.direction.x;
  const dy = ray.direction.y;
  const dz = ray.direction.z;

  let bestT = Infinity;
  let bestKind: PickNodeKind | null = null;
  let bestIndex = -1;
  let bestPx = 0;
  let bestPy = 0;
  let bestPz = 0;

  for (let li = 0; li < layers.length; li++) {
    const layer = layers[li];
    if (!layer.visible || layer.count <= 0) continue;
    const posArr = layer.posArr;
    const scaleArr = layer.scaleArr;
    const mult = layer.hitScaleMultiplier ?? 1.35;
    const count = layer.count;

    for (let i = 0; i < count; i++) {
      const sc = scaleArr[i];
      if (sc <= 0.001) continue;
      const off = i * 3;
      const px = posArr[off];
      const py = posArr[off + 1] * depthBlend;
      const pz = posArr[off + 2];

      const rx = px - ox;
      const ry = py - oy;
      const rz = pz - oz;

      const t = rx * dx + ry * dy + rz * dz;
      if (t <= 0 || t >= bestT) continue;

      const r = sc * mult;
      const distSq = rx * rx + ry * ry + rz * rz - t * t;
      if (distSq <= r * r) {
        bestT = t;
        bestKind = layer.kind;
        bestIndex = i;
        bestPx = px;
        bestPy = py;
        bestPz = pz;
      }
    }
  }

  if (bestKind === null || bestIndex < 0) return null;
  return {
    kind: bestKind,
    index: bestIndex,
    point: new THREE.Vector3(bestPx, bestPy, bestPz),
    distance: bestT,
  };
}
