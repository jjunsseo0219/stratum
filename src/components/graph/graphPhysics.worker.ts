/**
 * Off-main-thread d3-force physics worker for Stratum's UnifiedGraph3D.
 * Transfers compact Float32Array [x0, z0, x1, z1, ...] buffers with zero copy.
 */
import * as d3Force from 'd3-force';

export interface WorkerBodyInit {
  kind: 'doc' | 'tag' | 'unresolved';
  isMeta?: boolean;
  x: number;
  y: number; // maps to Three.js Z axis
  radius?: number;
  cat_cx?: number;
  cat_cz?: number;
}

export interface WorkerLinkInit {
  sourceIdx: number;
  targetIdx: number;
  weight: number;
  kind: 'doc' | 'tag' | 'unresolved';
  touchesMeta: boolean;
}

export interface WorkerPhysicsParams {
  centerStrength: number;
  repelStrength: number;
  linkStrength: number;
  linkDistance: number;
  clusterStrength: number;
}

export interface WorkerFilterFlags {
  showTags: boolean;
  hideUnresolved: boolean;
  showMetaNodes: boolean;
}

export type PhysicsWorkerInMsg =
  | {
      type: 'init';
      bodies: WorkerBodyInit[];
      links: WorkerLinkInit[];
      params: WorkerPhysicsParams;
      filters: WorkerFilterFlags;
    }
  | {
      type: 'updatePhysics';
      params: WorkerPhysicsParams;
      filters: WorkerFilterFlags;
      restartAlpha?: number;
    }
  | { type: 'dragStart'; idx: number; x: number; y: number }
  | { type: 'dragMove'; idx: number; x: number; y: number }
  | { type: 'dragEnd'; idx: number }
  | { type: 'stop' };

export interface PhysicsWorkerOutMsg {
  type: 'positions';
  positions: Float32Array;
  alpha: number;
}

interface WorkerPhysicsBody extends d3Force.SimulationNodeDatum {
  index: number;
  kind: 'doc' | 'tag' | 'unresolved';
  isMeta: boolean;
  x: number;
  y: number;
  radius?: number;
  vx?: number;
  vy?: number;
  fx?: number | null;
  fy?: number | null;
  cat_cx?: number;
  cat_cz?: number;
}

interface WorkerSimLink extends d3Force.SimulationLinkDatum<WorkerPhysicsBody> {
  weight: number;
  kind: 'doc' | 'tag' | 'unresolved';
  touchesMeta: boolean;
}

let sim: d3Force.Simulation<WorkerPhysicsBody, WorkerSimLink> | null = null;
let bodies: WorkerPhysicsBody[] = [];
let tickHandle: number | ReturnType<typeof setTimeout> | null = null;
let tickUsesRaf = false;
let stopped = false;

const ALPHA_STOP = 0.004;
const TICK_INTERVAL_MS = 16;

function clearLoopTimer(): void {
  if (tickHandle !== null) {
    if (tickUsesRaf && typeof globalThis.cancelAnimationFrame === 'function') {
      globalThis.cancelAnimationFrame(tickHandle as number);
    } else {
      clearTimeout(tickHandle as ReturnType<typeof setTimeout>);
    }
    tickHandle = null;
    tickUsesRaf = false;
  }
}

function applyForces(params: WorkerPhysicsParams, filters: WorkerFilterFlags): void {
  if (!sim) return;
  const basePull = Math.max(0.06, params.centerStrength * 0.16);

  const linkForce = sim.force('link') as d3Force.ForceLink<WorkerPhysicsBody, WorkerSimLink> | undefined;
  if (linkForce) {
    const baseDist = Math.max(2.2, params.linkDistance * 0.022);
    linkForce.distance((l) => {
      if (l.kind === 'doc') {
        const w = Math.min(1, Math.max(0.15, l.weight));
        return baseDist * (1.35 - 0.65 * w);
      }
      return baseDist;
    });
    linkForce.strength((l) => {
      if (l.touchesMeta && !filters.showMetaNodes) return 0;
      if (l.kind === 'tag' && !filters.showTags) return 0;
      if (l.kind === 'unresolved' && filters.hideUnresolved) return 0;
      if (l.kind === 'doc') {
        const w = Math.min(1, Math.max(0.15, l.weight));
        return params.linkStrength * (0.22 + 0.65 * w);
      }
      return params.linkStrength * 0.45 * l.weight;
    });
  }

  const charge = sim.force('charge') as d3Force.ForceManyBody<WorkerPhysicsBody> | undefined;
  if (charge) {
    charge.strength((d) => {
      if (d.kind === 'doc') {
        if (d.isMeta && !filters.showMetaNodes) return 0;
        return -params.repelStrength * 0.85;
      }
      if (d.kind === 'tag') return filters.showTags ? -params.repelStrength * 0.35 : 0;
      return !filters.hideUnresolved ? -params.repelStrength * 0.25 : 0;
    });
  }

  const forceX = sim.force('x') as d3Force.ForceX<WorkerPhysicsBody> | undefined;
  const forceY = sim.force('y') as d3Force.ForceY<WorkerPhysicsBody> | undefined;
  const pullStrength = (d: WorkerPhysicsBody) => {
    if (d.kind === 'doc') {
      if (d.isMeta && !filters.showMetaNodes) return 0;
      return params.clusterStrength > 0.005 ? Math.max(basePull * 0.6, params.clusterStrength) : basePull;
    }
    if (d.kind === 'tag') return filters.showTags ? basePull : 0;
    return !filters.hideUnresolved ? basePull : 0;
  };
  if (forceX) forceX.strength(pullStrength);
  if (forceY) forceY.strength(pullStrength);
}

function postPositions(alpha: number): void {
  const n = bodies.length;
  const out = new Float32Array(n * 2);
  for (let i = 0; i < n; i++) {
    const b = bodies[i];
    out[i * 2] = Number.isFinite(b.x) ? b.x : 0;
    out[i * 2 + 1] = Number.isFinite(b.y) ? b.y : 0;
  }
  const msg: PhysicsWorkerOutMsg = { type: 'positions', positions: out, alpha };
  (self as unknown as Worker).postMessage(msg, [out.buffer]);
}

function scheduleTick(): void {
  if (stopped || !sim || tickHandle !== null) return;
  if (sim.alpha() <= ALPHA_STOP && sim.alphaTarget() <= 0) return;

  const step = () => {
    tickHandle = null;
    tickUsesRaf = false;
    if (stopped || !sim) return;
    sim.tick(1);
    const alpha = sim.alpha();
    postPositions(alpha);
    if (alpha > ALPHA_STOP || sim.alphaTarget() > 0) {
      scheduleTick();
    }
  };

  if (typeof globalThis.requestAnimationFrame === 'function') {
    tickUsesRaf = true;
    tickHandle = globalThis.requestAnimationFrame(step);
  } else {
    tickUsesRaf = false;
    tickHandle = setTimeout(step, TICK_INTERVAL_MS);
  }
}

function handleMessage(ev: MessageEvent<PhysicsWorkerInMsg>): void {
  const msg = ev.data;
  if (!msg) return;

  switch (msg.type) {
    case 'init': {
      clearLoopTimer();
      stopped = false;
      bodies = msg.bodies.map((b, i) => ({
        index: i,
        kind: b.kind,
        isMeta: Boolean(b.isMeta),
        x: b.x,
        y: b.y,
        radius: b.radius,
        cat_cx: b.cat_cx,
        cat_cz: b.cat_cz,
      }));
      const links: WorkerSimLink[] = msg.links
        .filter((l) => l.sourceIdx >= 0 && l.sourceIdx < bodies.length && l.targetIdx >= 0 && l.targetIdx < bodies.length)
        .map((l) => ({
          source: l.sourceIdx,
          target: l.targetIdx,
          weight: l.weight,
          kind: l.kind,
          touchesMeta: l.touchesMeta,
        }));

      const manyBody = d3Force.forceManyBody<WorkerPhysicsBody>().theta(bodies.length > 1500 ? 1.05 : 0.9);
      sim = d3Force
        .forceSimulation<WorkerPhysicsBody, WorkerSimLink>(bodies)
        .stop()
        .force(
          'link',
          d3Force.forceLink<WorkerPhysicsBody, WorkerSimLink>(links).id((d) => d.index)
        )
        .force('charge', manyBody)
        .force(
          'x',
          d3Force.forceX<WorkerPhysicsBody>((d) => (d.kind === 'doc' && d.cat_cx !== undefined ? d.cat_cx * 0.55 : 0))
        )
        .force(
          'y',
          d3Force.forceY<WorkerPhysicsBody>((d) => (d.kind === 'doc' && d.cat_cz !== undefined ? d.cat_cz * 0.55 : 0))
        )
        .force(
          'collide',
          d3Force.forceCollide<WorkerPhysicsBody>((d) =>
            d.kind === 'doc' ? Math.max(0.62, (d.radius ?? 0.36) * 1.48) : 0.38
          )
        )
        .velocityDecay(0.34)
        .alpha(0.9);

      applyForces(msg.params, msg.filters);

      // Fast pre-settle burst inside worker before first paint so layout starts organized
      const burstTicks = bodies.length > 2000 ? 8 : 16;
      sim.tick(burstTicks);
      postPositions(sim.alpha());
      scheduleTick();
      break;
    }

    case 'updatePhysics': {
      if (!sim) return;
      applyForces(msg.params, msg.filters);
      sim.alpha(Math.max(sim.alpha(), msg.restartAlpha ?? 0.38));
      scheduleTick();
      break;
    }

    case 'dragStart': {
      if (!sim || msg.idx < 0 || msg.idx >= bodies.length) return;
      const b = bodies[msg.idx];
      b.fx = msg.x;
      b.fy = msg.y;
      sim.alphaTarget(0.28);
      if (sim.alpha() < 0.28) sim.alpha(0.28);
      scheduleTick();
      break;
    }

    case 'dragMove': {
      if (!sim || msg.idx < 0 || msg.idx >= bodies.length) return;
      const b = bodies[msg.idx];
      b.fx = msg.x;
      b.fy = msg.y;
      if (sim.alpha() < 0.2) sim.alpha(0.2);
      scheduleTick();
      break;
    }

    case 'dragEnd': {
      if (!sim || msg.idx < 0 || msg.idx >= bodies.length) return;
      const b = bodies[msg.idx];
      b.fx = null;
      b.fy = null;
      sim.alphaTarget(0);
      scheduleTick();
      break;
    }

    case 'stop': {
      stopped = true;
      clearLoopTimer();
      sim?.stop();
      sim = null;
      bodies = [];
      break;
    }
  }
}

if (typeof self !== 'undefined' && typeof self.postMessage === 'function' && typeof window === 'undefined') {
  self.onmessage = handleMessage;
}
