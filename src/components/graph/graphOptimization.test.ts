import { describe, expect, it } from 'vitest';
import * as THREE from 'three';
import { pickGraphNode, type PickLayer } from './graphPicking';
import { declutterLabels, type LabelCandidate } from './graphLabelCanvas';
import { createGpuBezierArcs, createGpuThreadLines, createImpostorNodesMesh } from './graphShaders';

describe('graphPicking (analytical ray-sphere)', () => {
  it('picks the closest visible node along the ray and skips hidden nodes', () => {
    const posArr = new Float32Array([
      0, 0, -10, // idx 0: closest but hidden (scale 0)
      0, 0, -15, // idx 1: closest visible
      0, 0, -25, // idx 2: farther behind idx 1
    ]);
    const scaleArr = new Float32Array([0, 0.5, 0.8]);
    const ray = new THREE.Ray(new THREE.Vector3(0, 0, 0), new THREE.Vector3(0, 0, -1));
    const layers: PickLayer[] = [{ kind: 'doc', count: 3, posArr, scaleArr, visible: true }];

    const hit = pickGraphNode(ray, 1.0, layers);
    expect(hit).not.toBeNull();
    expect(hit?.kind).toBe('doc');
    expect(hit?.index).toBe(1);
    expect(hit?.distance).toBeCloseTo(15, 5);
  });

  it('respects depthBlend scaling on the Y axis', () => {
    const posArr = new Float32Array([0, 10, -10]);
    const scaleArr = new Float32Array([0.5]);
    const layers: PickLayer[] = [{ kind: 'doc', count: 1, posArr, scaleArr, visible: true }];

    // At depthBlend = 0 (Top View flat plane), node sits at y=0, not y=10
    const rayFlat = new THREE.Ray(new THREE.Vector3(0, 0, 0), new THREE.Vector3(0, 0, -1));
    expect(pickGraphNode(rayFlat, 0.0, layers)?.index).toBe(0);
    expect(pickGraphNode(rayFlat, 1.0, layers)).toBeNull();
  });

  it('handles 5,000-node ray pick well under 5 ms', () => {
    const n = 5000;
    const posArr = new Float32Array(n * 3);
    const scaleArr = new Float32Array(n);
    for (let i = 0; i < n; i++) {
      posArr[i * 3] = (i % 100) * 1.5 - 75;
      posArr[i * 3 + 1] = ((i % 20) - 10) * 0.8;
      posArr[i * 3 + 2] = Math.floor(i / 100) * 1.5 - 37.5;
      scaleArr[i] = 0.4;
    }
    const layers: PickLayer[] = [{ kind: 'doc', count: n, posArr, scaleArr, visible: true }];
    const ray = new THREE.Ray(new THREE.Vector3(0, 40, 40), new THREE.Vector3(0, -0.7071, -0.7071).normalize());

    const t0 = performance.now();
    for (let k = 0; k < 20; k++) {
      pickGraphNode(ray, 1.0, layers);
    }
    const avgMs = (performance.now() - t0) / 20;
    expect(avgMs).toBeLessThan(5);
  });
});

describe('graphLabelCanvas (spatial grid decluttering)', () => {
  it('keeps pinned labels and culls lower-priority overlapping labels', () => {
    const candidates: LabelCandidate[] = [
      { text: 'Low', sx: 100, sy: 100, opacity: 0.9, pinned: false, priority: 10, color: '#d4d4d8' },
      { text: 'Hub', sx: 105, sy: 102, opacity: 0.9, pinned: false, priority: 500, color: '#d4d4d8' },
      { text: 'Selected', sx: 106, sy: 103, opacity: 1.0, pinned: true, priority: 10000, color: '#ffffff' },
      { text: 'Far', sx: 400, sy: 300, opacity: 0.9, pinned: false, priority: 5, color: '#d4d4d8' },
    ];
    const placed = declutterLabels(candidates, 96, 20, 90, false);
    const texts = placed.map((p) => p.text);
    expect(texts).toContain('Selected');
    expect(texts).toContain('Far');
    // Hub overlaps Selected (pinned), so non-pinned Hub & Low are culled while Selected and Far survive
    expect(texts).not.toContain('Low');
    expect(texts).not.toContain('Hub');
  });

  it('prefers higher-priority hub when two non-pinned labels overlap', () => {
    const candidates: LabelCandidate[] = [
      { text: 'Leaf', sx: 200, sy: 200, opacity: 0.8, pinned: false, priority: 10, color: '#d4d4d8' },
      { text: 'Hub', sx: 210, sy: 205, opacity: 0.9, pinned: false, priority: 300, color: '#d4d4d8' },
    ];
    const placed = declutterLabels(candidates, 96, 20, 90, false);
    expect(placed.map((p) => p.text)).toEqual(['Hub']);
  });
});

describe('graphShaders (GLSL impostors & GPU Bezier arcs)', () => {
  it('builds 2-triangle instanced impostor geometry and GPU arc/thread buffers with uDepthBlend', () => {
    const nodes = createImpostorNodesMesh(120, 'sphere', 0.75, 0.94);
    expect(nodes.geometry.getIndex()?.count).toBe(6); // exactly 2 triangles per node!
    expect(nodes.geometry.instanceCount).toBe(120);
    expect(nodes.posArr.length).toBe(120 * 3);
    expect(nodes.scaleArr.length).toBe(120);
    expect(nodes.colorArr.length).toBe(120 * 3);
    expect(nodes.material.uniforms.uDepthBlend.value).toBe(0.75);
    expect(nodes.mesh.frustumCulled).toBe(false);
    nodes.geometry.dispose();
    nodes.material.dispose();

    const arcs = createGpuBezierArcs(80, 12, 0.5);
    expect(arcs.geometry.instanceCount).toBe(80);
    expect(arcs.geometry.getAttribute('aT').count).toBe(26);
    expect(arcs.geometry.getAttribute('aSide').count).toBe(26);
    expect(arcs.geometry.getIndex()?.count).toBe(72); // 12 segments * 6 indices
    expect(arcs.startArr.length).toBe(80 * 3);
    expect(arcs.endArr.length).toBe(80 * 3);
    expect(arcs.colorArr.length).toBe(80 * 4);
    expect(arcs.widthArr.length).toBe(80);
    expect(arcs.material.uniforms.uDepthBlend.value).toBe(0.5);
    expect(arcs.material.uniforms.uResolution).toBeDefined();
    expect(arcs.material.uniforms.uPixelRatio).toBeDefined();
    expect(arcs.lines.frustumCulled).toBe(false);
    arcs.geometry.dispose();
    arcs.material.dispose();

    const threads = createGpuThreadLines(40, 0x71717a, 0.52, 0.8, true);
    expect(threads.posArr.length).toBe(40 * 6);
    expect(threads.geometry.drawRange.count).toBe(80);
    expect(threads.material.uniforms.uDepthBlend.value).toBe(0.8);
    expect(threads.material.uniforms.uFadeWithDepth.value).toBe(1.0);
    threads.geometry.dispose();
    threads.material.dispose();
  });
});
