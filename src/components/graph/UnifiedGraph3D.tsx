import { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import * as d3Force from 'd3-force';
import {
  ChevronDown,
  ChevronUp,
  Crosshair,
  ExternalLink,
  Loader2,
  Pause,
  Play,
  RefreshCw,
  SlidersHorizontal,
  X,
} from 'lucide-react';
import { api } from '../../api/client';
import { useI18n } from '../../i18n';
import { useWorkspace } from '../../state/workspaceStore';
import type { Graph3DData, GraphDoc, GraphVersionNode } from '../../types/vault';

interface PhysicsBody extends d3Force.SimulationNodeDatum {
  id: string;
  kind: 'doc' | 'tag' | 'unresolved';
  isMeta?: boolean;
  x: number;
  y: number; // maps to Three.js Z axis!
  vx?: number;
  vy?: number;
  fx?: number | null;
  fy?: number | null;
  cat_cx?: number;
  cat_cz?: number;
}

const GRAPH_SETTINGS_KEY = 'stratum.graph3d.settings.v1';

interface SavedGraphSettings {
  activeCategory?: string;
  showTags?: boolean;
  showOrphans?: boolean;
  hideUnresolved?: boolean;
  showLabels?: boolean;
  showMetaNodes?: boolean;
  centerStrength?: number;
  repelStrength?: number;
  linkStrength?: number;
  linkDistance?: number;
  clusterStrength?: number;
  physicsOpen?: boolean;
}

function loadSavedGraphSettings(): SavedGraphSettings {
  try {
    const raw = window.localStorage.getItem(GRAPH_SETTINGS_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as unknown;
    if (!parsed || typeof parsed !== 'object') return {};
    const o = parsed as Record<string, unknown>;
    const out: SavedGraphSettings = {};
    if (typeof o.activeCategory === 'string') out.activeCategory = o.activeCategory;
    if (typeof o.showTags === 'boolean') out.showTags = o.showTags;
    if (typeof o.showOrphans === 'boolean') out.showOrphans = o.showOrphans;
    if (typeof o.hideUnresolved === 'boolean') out.hideUnresolved = o.hideUnresolved;
    if (typeof o.showLabels === 'boolean') out.showLabels = o.showLabels;
    if (typeof o.showMetaNodes === 'boolean') out.showMetaNodes = o.showMetaNodes;
    if (typeof o.centerStrength === 'number' && Number.isFinite(o.centerStrength)) out.centerStrength = o.centerStrength;
    if (typeof o.repelStrength === 'number' && Number.isFinite(o.repelStrength)) out.repelStrength = o.repelStrength;
    if (typeof o.linkStrength === 'number' && Number.isFinite(o.linkStrength)) out.linkStrength = o.linkStrength;
    if (typeof o.linkDistance === 'number' && Number.isFinite(o.linkDistance)) out.linkDistance = o.linkDistance;
    if (typeof o.clusterStrength === 'number' && Number.isFinite(o.clusterStrength)) out.clusterStrength = o.clusterStrength;
    if (typeof o.physicsOpen === 'boolean') out.physicsOpen = o.physicsOpen;
    return out;
  } catch {
    return {};
  }
}

export function UnifiedGraph3D() {
  const { tx } = useI18n();
  const {
    config,
    palette,
    inspectedNotePath,
    openFile,
    graphHighlightPaths,
    setGraphHighlightPaths,
    graphVersion,
    notify,
  } = useWorkspace();

  const activeNotePath = inspectedNotePath;

  const wrapRef = useRef<HTMLDivElement | null>(null);
  const labelsRef = useRef<HTMLDivElement | null>(null);
  const tooltipRef = useRef<HTMLDivElement | null>(null);

  const initialSettings = useMemo(() => loadSavedGraphSettings(), []);
  const [data, setData] = useState<Graph3DData | null>(null);
  const [loading, setLoading] = useState(true);
  const [hudCollapsed, setHudCollapsed] = useState(false);
  const [hudAutoChecked, setHudAutoChecked] = useState(false);
  const [physicsOpen, setPhysicsOpen] = useState(initialSettings.physicsOpen ?? false);
  const [viewPreset, setViewPreset] = useState<'top' | '3d'>('3d');

  // Filters (persisted to localStorage; default showMetaNodes=false for pure knowledge links)
  const [search, setSearch] = useState('');
  const [activeCategory, setActiveCategory] = useState(initialSettings.activeCategory ?? '전체');
  const [showTags, setShowTags] = useState(initialSettings.showTags ?? false);
  const [showOrphans, setShowOrphans] = useState(initialSettings.showOrphans ?? config?.graph.showOrphans ?? true);
  const [hideUnresolved, setHideUnresolved] = useState(initialSettings.hideUnresolved ?? config?.graph.hideUnresolved ?? true);
  const [showLabels, setShowLabels] = useState(initialSettings.showLabels ?? false);
  const [showMetaNodes, setShowMetaNodes] = useState(initialSettings.showMetaNodes ?? false);

  // Physics sliders
  const [centerStrength, setCenterStrength] = useState(initialSettings.centerStrength ?? config?.graph.centerStrength ?? 0.5);
  const [repelStrength, setRepelStrength] = useState(initialSettings.repelStrength ?? config?.graph.repelStrength ?? 10);
  const [linkStrength, setLinkStrength] = useState(initialSettings.linkStrength ?? config?.graph.linkStrength ?? 1.0);
  const [linkDistance, setLinkDistance] = useState(initialSettings.linkDistance ?? config?.graph.linkDistance ?? 220);
  const [clusterStrength, setClusterStrength] = useState(initialSettings.clusterStrength ?? 0.08);

  useEffect(() => {
    try {
      const payload: SavedGraphSettings = {
        activeCategory,
        showTags,
        showOrphans,
        hideUnresolved,
        showLabels,
        showMetaNodes,
        centerStrength,
        repelStrength,
        linkStrength,
        linkDistance,
        clusterStrength,
        physicsOpen,
      };
      window.localStorage.setItem(GRAPH_SETTINGS_KEY, JSON.stringify(payload));
    } catch {
      // ignore storage failure
    }
  }, [
    activeCategory,
    showTags,
    showOrphans,
    hideUnresolved,
    showLabels,
    showMetaNodes,
    centerStrength,
    repelStrength,
    linkStrength,
    linkDistance,
    clusterStrength,
    physicsOpen,
  ]);

  // Timeline
  const [showAllDates, setShowAllDates] = useState(true);
  const [dateIdx, setDateIdx] = useState(0);
  const [playing, setPlaying] = useState(false);

  // Selected drawer
  const [selectedDocId, setSelectedDocId] = useState<string | null>(null);
  const [selectedVer, setSelectedVer] = useState<GraphVersionNode | null>(null);

  // Camera flight target ref (pure camera viewpoint animation, never a mode switch)
  const camAnimRef = useRef<{
    active: boolean;
    targetPos: THREE.Vector3;
    targetLook: THREE.Vector3;
  }>({ active: false, targetPos: new THREE.Vector3(), targetLook: new THREE.Vector3() });

  // Refs read inside RAF loop without re-creating Three.js scene
  const stateRef = useRef({
    search: '',
    activeCategory: '전체',
    showTags: false,
    showOrphans: true,
    hideUnresolved: true,
    showLabels: false,
    showMetaNodes: false,
    showAllDates: true,
    dateIdx: 0,
    selectedDocId: null as string | null,
    activeNotePath: null as string | null,
    highlightSet: new Set<string>(),
  });

  stateRef.current.search = search.trim().toLowerCase();
  stateRef.current.activeCategory = activeCategory;
  stateRef.current.showTags = showTags;
  stateRef.current.showOrphans = showOrphans;
  stateRef.current.hideUnresolved = hideUnresolved;
  stateRef.current.showLabels = showLabels;
  stateRef.current.showMetaNodes = showMetaNodes;
  stateRef.current.showAllDates = showAllDates;
  stateRef.current.dateIdx = dateIdx;
  stateRef.current.selectedDocId = selectedDocId;
  stateRef.current.activeNotePath = activeNotePath;
  stateRef.current.highlightSet = useMemo(() => new Set(graphHighlightPaths), [graphHighlightPaths]);

  const physicsRef = useRef({
    centerStrength,
    repelStrength,
    linkStrength,
    linkDistance,
    clusterStrength,
  });
  physicsRef.current = { centerStrength, repelStrength, linkStrength, linkDistance, clusterStrength };

  const simRef = useRef<d3Force.Simulation<PhysicsBody, undefined> | null>(null);
  const bodyByIdRef = useRef<Map<string, PhysicsBody>>(new Map());
  const controlsRef = useRef<OrbitControls | null>(null);

  const loadGraph = async (rebuild = false) => {
    setLoading(true);
    try {
      const g = await api.graph3d(rebuild);
      setData(g);
      setDateIdx(Math.max(0, g.unique_dates.length - 1));
    } catch (err) {
      notify(`3D 그래프 로드 실패: ${String(err)}`, 'error');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadGraph(false);
  }, [graphVersion]);

  // Auto-play timeline growth animation
  useEffect(() => {
    if (!playing || !data || data.unique_dates.length === 0) return;
    setShowAllDates(false);
    const id = window.setInterval(() => {
      setDateIdx((prev) => {
        if (prev >= data.unique_dates.length - 1) {
          setPlaying(false);
          return prev;
        }
        return prev + 1;
      });
    }, 260);
    return () => window.clearInterval(id);
  }, [playing, data]);

  // Sync physics parameters & visible toggles live without destroying simulation
  useEffect(() => {
    const sim = simRef.current;
    if (!sim || !data) return;
    const centerF = sim.force('x') as d3Force.ForceX<PhysicsBody> | undefined;
    const centerZ = sim.force('y') as d3Force.ForceY<PhysicsBody> | undefined;
    const charge = sim.force('charge') as d3Force.ForceManyBody<PhysicsBody> | undefined;
    const link = sim.force('link') as d3Force.ForceLink<PhysicsBody, d3Force.SimulationLinkDatum<PhysicsBody>> | undefined;
    const basePull = Math.max(0.06, centerStrength * 0.16);
    if (centerF) {
      centerF.strength((d) => {
        if (d.kind === 'doc') {
          if (d.isMeta && !showMetaNodes) return 0;
          return clusterStrength > 0.005 ? Math.max(basePull * 0.6, clusterStrength) : basePull;
        }
        if (d.kind === 'tag') return showTags ? basePull : 0;
        return !hideUnresolved ? basePull : 0;
      });
    }
    if (centerZ) {
      centerZ.strength((d) => {
        if (d.kind === 'doc') {
          if (d.isMeta && !showMetaNodes) return 0;
          return clusterStrength > 0.005 ? Math.max(basePull * 0.6, clusterStrength) : basePull;
        }
        if (d.kind === 'tag') return showTags ? basePull : 0;
        return !hideUnresolved ? basePull : 0;
      });
    }
    if (charge) {
      charge.strength((d) => {
        if (d.kind === 'doc') {
          if (d.isMeta && !showMetaNodes) return 0;
          return -repelStrength * 0.85;
        }
        if (d.kind === 'tag') return showTags ? -repelStrength * 0.35 : 0;
        return !hideUnresolved ? -repelStrength * 0.25 : 0;
      });
    }
    if (link) {
      link.distance(Math.max(2.2, linkDistance * 0.022));
      link.strength((l) => {
        const edge = l as unknown as { weight: number; kind?: string; touchesMeta?: boolean };
        if (edge.touchesMeta && !showMetaNodes) return 0;
        if (edge.kind === 'tag' && !showTags) return 0;
        if (edge.kind === 'unresolved' && hideUnresolved) return 0;
        return linkStrength * 0.45 * edge.weight;
      });
    }
    sim.alpha(0.38).restart();
  }, [centerStrength, repelStrength, linkStrength, linkDistance, clusterStrength, showTags, hideUnresolved, showMetaNodes, data]);

  // Auto-collapse HUD on narrow split panes once on mount so the graph is unobstructed
  useEffect(() => {
    if (hudAutoChecked || !wrapRef.current) return;
    if (wrapRef.current.clientWidth > 0) {
      if (wrapRef.current.clientWidth < 560) setHudCollapsed(true);
      setHudAutoChecked(true);
    }
  }, [data, hudAutoChecked]);

  // Main unified Three.js + d3-force scene lifecycle
  useEffect(() => {
    if (!data || !wrapRef.current || !labelsRef.current) return;
    const wrap = wrapRef.current;
    const labelsLayer = labelsRef.current;
    labelsLayer.innerHTML = '';

    const width = wrap.clientWidth || 800;
    const height = wrap.clientHeight || 600;
    const aspect = width / Math.max(1, height);
    const aspectScale = aspect < 0.9 ? Math.min(1.85, 0.95 / Math.max(0.45, aspect)) : 1;

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(42, aspect, 0.2, 1400);
    // Initial viewpoint: slight angled overview so user immediately sees unified 3D + physics!
    camera.position.set(16 * aspectScale, 42 * aspectScale, 44 * aspectScale);

    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance' });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.setSize(width, height);
    wrap.innerHTML = '';
    wrap.appendChild(renderer.domElement);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.065;
    controls.target.set(0, 0, 0);
    controls.maxDistance = 460;
    controls.minDistance = 4;
    controls.zoomSpeed = 1.35;
    controlsRef.current = controls;

    // Cancel camera preset flight when user drags manually
    controls.addEventListener('start', () => {
      camAnimRef.current.active = false;
    });

    scene.add(new THREE.AmbientLight(0xffffff, 1.0));

    // Subtle ground reference grid at y=0 to ground the 3D space
    const polarGrid = new THREE.PolarGridHelper(24, 8, 3, 48, 0x32323a, 0x26262e);
    polarGrid.position.y = -0.05;
    scene.add(polarGrid);

    // ---- Build Physics Bodies (1 body per doc + optional tags & unresolved ghost nodes) ----
    const metaDocIds = new Set(data.docs.filter((d) => d.is_meta).map((d) => d.doc_id));
    const bodies: PhysicsBody[] = [];
    const bodyMap = new Map<string, PhysicsBody>();
    for (const d of data.docs) {
      const b: PhysicsBody = {
        id: d.doc_id,
        kind: 'doc',
        isMeta: Boolean(d.is_meta),
        x: d.initial_x,
        y: d.initial_z,
        cat_cx: d.cat_cx,
        cat_cz: d.cat_cz,
      };
      bodies.push(b);
      bodyMap.set(b.id, b);
    }
    for (const t of data.tag_nodes) {
      const b: PhysicsBody = {
        id: t.id,
        kind: 'tag',
        x: (Math.random() - 0.5) * 18,
        y: (Math.random() - 0.5) * 18,
      };
      bodies.push(b);
      bodyMap.set(b.id, b);
    }
    for (const u of data.unresolved_nodes) {
      const b: PhysicsBody = {
        id: u.id,
        kind: 'unresolved',
        x: (Math.random() - 0.5) * 20,
        y: (Math.random() - 0.5) * 20,
      };
      bodies.push(b);
      bodyMap.set(b.id, b);
    }
    bodyByIdRef.current = bodyMap;

    const simLinks: {
      source: string;
      target: string;
      weight: number;
      kind: 'doc' | 'tag' | 'unresolved';
      touchesMeta: boolean;
    }[] = [];
    for (const dl of data.doc_links) {
      simLinks.push({
        source: dl.source_doc,
        target: dl.target_doc,
        weight: 1.0,
        kind: 'doc',
        touchesMeta: metaDocIds.has(dl.source_doc) || metaDocIds.has(dl.target_doc),
      });
    }
    for (const tl of data.tag_links) {
      simLinks.push({
        source: tl.source_doc,
        target: tl.target_tag,
        weight: 0.2,
        kind: 'tag',
        touchesMeta: metaDocIds.has(tl.source_doc),
      });
    }
    for (const ul of data.unresolved_links) {
      simLinks.push({
        source: ul.source_doc,
        target: ul.target_unresolved,
        weight: 0.25,
        kind: 'unresolved',
        touchesMeta: metaDocIds.has(ul.source_doc),
      });
    }

    const p = physicsRef.current;
    const initSt = stateRef.current;
    const basePull = Math.max(0.06, p.centerStrength * 0.16);
    const sim = d3Force
      .forceSimulation<PhysicsBody>(bodies)
      .force(
        'link',
        d3Force
          .forceLink<
            PhysicsBody,
            { source: string; target: string; weight: number; kind: 'doc' | 'tag' | 'unresolved'; touchesMeta: boolean }
          >(simLinks)
          .id((d) => d.id)
          .distance(Math.max(2.2, p.linkDistance * 0.022))
          .strength((l) => {
            if (l.touchesMeta && !initSt.showMetaNodes) return 0;
            if (l.kind === 'tag' && !initSt.showTags) return 0;
            if (l.kind === 'unresolved' && initSt.hideUnresolved) return 0;
            return p.linkStrength * 0.45 * l.weight;
          })
      )
      .force(
        'charge',
        d3Force.forceManyBody<PhysicsBody>().strength((d) => {
          if (d.kind === 'doc') {
            if (d.isMeta && !initSt.showMetaNodes) return 0;
            return -p.repelStrength * 0.85;
          }
          if (d.kind === 'tag') return initSt.showTags ? -p.repelStrength * 0.35 : 0;
          return !initSt.hideUnresolved ? -p.repelStrength * 0.25 : 0;
        })
      )
      .force(
        'x',
        d3Force
          .forceX<PhysicsBody>((d) => (d.kind === 'doc' && d.cat_cx !== undefined ? d.cat_cx * 0.55 : 0))
          .strength((d) => {
            if (d.kind === 'doc') {
              if (d.isMeta && !initSt.showMetaNodes) return 0;
              return p.clusterStrength > 0.005 ? Math.max(basePull * 0.6, p.clusterStrength) : basePull;
            }
            if (d.kind === 'tag') return initSt.showTags ? basePull : 0;
            return !initSt.hideUnresolved ? basePull : 0;
          })
      )
      .force(
        'y',
        d3Force
          .forceY<PhysicsBody>((d) => (d.kind === 'doc' && d.cat_cz !== undefined ? d.cat_cz * 0.55 : 0))
          .strength((d) => {
            if (d.kind === 'doc') {
              if (d.isMeta && !initSt.showMetaNodes) return 0;
              return p.clusterStrength > 0.005 ? Math.max(basePull * 0.6, p.clusterStrength) : basePull;
            }
            if (d.kind === 'tag') return initSt.showTags ? basePull : 0;
            return !initSt.hideUnresolved ? basePull : 0;
          })
      )
      .force('collide', d3Force.forceCollide<PhysicsBody>((d) => (d.kind === 'doc' ? 0.65 : 0.35)))
      .velocityDecay(0.34)
      .alpha(0.9);
    simRef.current = sim;

    // ---- Time Ruler (smoothly fades out at pure Top View) ----
    const RULER_X = -22;
    const rulerMat = new THREE.LineBasicMaterial({ color: 0x52525b, transparent: true, opacity: 0.7 });
    const rulerLine = new THREE.Line(
      new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(RULER_X, -21, 0), new THREE.Vector3(RULER_X, 21, 0)]),
      rulerMat
    );
    scene.add(rulerLine);

    const tickEntries: { line: THREE.Line; mat: THREE.LineBasicMaterial; el: HTMLDivElement; y: number }[] = [];
    for (const tk of data.ticks) {
      const mat = new THREE.LineBasicMaterial({ color: 0x737373, transparent: true, opacity: 0.65 });
      const line = new THREE.Line(
        new THREE.BufferGeometry().setFromPoints([
          new THREE.Vector3(RULER_X - 0.8, tk.y, 0),
          new THREE.Vector3(RULER_X + 0.8, tk.y, 0),
        ]),
        mat
      );
      scene.add(line);
      const el = document.createElement('div');
      el.className = 'g3d-tick-label';
      el.textContent = tk.month;
      labelsLayer.appendChild(el);
      tickEntries.push({ line, mat, el, y: tk.y });
    }

    // ---- Doc Lookup & Neighbor Index ----
    const docById = new Map<string, GraphDoc>(data.docs.map((d) => [d.doc_id, d]));
    const docNeighbors = new Map<string, Set<string>>();
    for (const d of data.docs) docNeighbors.set(d.doc_id, new Set());
    for (const dl of data.doc_links) {
      docNeighbors.get(dl.source_doc)?.add(dl.target_doc);
      docNeighbors.get(dl.target_doc)?.add(dl.source_doc);
    }

    const versionsByDoc = new Map<string, GraphVersionNode[]>();
    for (const vn of data.version_nodes) {
      if (!versionsByDoc.has(vn.doc_id)) versionsByDoc.set(vn.doc_id, []);
      versionsByDoc.get(vn.doc_id)!.push(vn);
    }

    // ---- Version Node Meshes ----
    const sphereGeo = new THREE.SphereGeometry(0.36, 16, 16);
    const pickableMeshes: THREE.Mesh[] = [];
    const versionMeshes: { vn: GraphVersionNode; doc: GraphDoc; mesh: THREE.Mesh; mat: THREE.MeshBasicMaterial; baseScale: number }[] = [];
    const latestMeshByDoc = new Map<string, THREE.Mesh>();

    for (const vn of data.version_nodes) {
      const doc = docById.get(vn.doc_id);
      if (!doc) continue;
      const baseScale = Math.min(1.85, 0.8 + doc.degree * 0.12);
      const mat = new THREE.MeshBasicMaterial({ color: new THREE.Color(doc.color), transparent: true, opacity: 0.92 });
      const mesh = new THREE.Mesh(sphereGeo, mat);
      const b = bodyMap.get(doc.doc_id)!;
      mesh.position.set(b.x, vn.y, b.y);
      mesh.scale.setScalar(vn.is_latest ? baseScale : baseScale * 0.6);
      mesh.userData = { kind: 'doc', docId: doc.doc_id, version: vn };
      scene.add(mesh);
      pickableMeshes.push(mesh);
      versionMeshes.push({ vn, doc, mesh, mat, baseScale });
      if (vn.is_latest) latestMeshByDoc.set(doc.doc_id, mesh);
    }

    // Tag Node Meshes (octahedron) — pickable, hoverable & clickable to filter!
    const tagGeo = new THREE.OctahedronGeometry(0.32, 0);
    const tagMeshes: { id: string; label: string; tag: string; count: number; mesh: THREE.Mesh; mat: THREE.MeshBasicMaterial }[] = [];
    const tagLabelEls = new Map<string, HTMLDivElement>();
    for (const t of data.tag_nodes) {
      const mat = new THREE.MeshBasicMaterial({ color: 0x34d399, transparent: true, opacity: 0.85 });
      const mesh = new THREE.Mesh(tagGeo, mat);
      mesh.scale.setScalar(Math.min(1.6, 0.85 + Math.sqrt(t.count) * 0.14));
      mesh.userData = { kind: 'tag', id: t.id, label: t.label, tag: t.tag, count: t.count };
      scene.add(mesh);
      pickableMeshes.push(mesh);
      tagMeshes.push({ id: t.id, label: t.label, tag: t.tag, count: t.count, mesh, mat });

      const tEl = document.createElement('div');
      tEl.className = 'g3d-node-label';
      tEl.style.color = '#6ee7b7';
      tEl.textContent = t.label;
      tEl.style.display = 'none';
      labelsLayer.appendChild(tEl);
      tagLabelEls.set(t.id, tEl);
    }

    // Unresolved Ghost Node Meshes — pickable & hoverable
    const ghostGeo = new THREE.SphereGeometry(0.24, 10, 10);
    const ghostMeshes: { id: string; label: string; mesh: THREE.Mesh; mat: THREE.MeshBasicMaterial }[] = [];
    for (const u of data.unresolved_nodes) {
      const mat = new THREE.MeshBasicMaterial({ color: 0x71717a, wireframe: true, transparent: true, opacity: 0.72 });
      const mesh = new THREE.Mesh(ghostGeo, mat);
      mesh.userData = { kind: 'unresolved', id: u.id, label: u.label };
      scene.add(mesh);
      pickableMeshes.push(mesh);
      ghostMeshes.push({ id: u.id, label: u.label, mesh, mat });
    }

    const accentHexMap: Record<string, { main: number; hi: number }> = {
      'terra-amber': { main: 0xe09145, hi: 0xf4c38d },
      'slate-violet': { main: 0xa78bfa, hi: 0xc4b5fd },
      'sage-pine': { main: 0x72c89e, hi: 0xa7e3c5 },
      'nord-cyan': { main: 0x7fd1f2, hi: 0xb3e5fa },
    };
    const accentColors = accentHexMap[palette] ?? accentHexMap['terra-amber'];

    // Selection & Active Editor Rings
    const ringGeo = new THREE.RingGeometry(0.62, 0.8, 32);
    const selRing = new THREE.Mesh(
      ringGeo,
      new THREE.MeshBasicMaterial({ color: accentColors.main, side: THREE.DoubleSide, transparent: true, opacity: 0.95 })
    );
    selRing.rotation.x = -Math.PI / 2;
    selRing.visible = false;
    scene.add(selRing);

    const activeRing = new THREE.Mesh(
      new THREE.RingGeometry(0.76, 0.92, 32),
      new THREE.MeshBasicMaterial({ color: 0x22d3ee, side: THREE.DoubleSide, transparent: true, opacity: 0.9 })
    );
    activeRing.rotation.x = -Math.PI / 2;
    activeRing.visible = false;
    scene.add(activeRing);

    // Optional document label elements (shown when toggled on or hovered)
    const docLabelEls = new Map<string, HTMLDivElement>();
    for (const d of data.docs) {
      const el = document.createElement('div');
      el.className = 'g3d-node-label';
      el.textContent = d.stem.length > 22 ? d.stem.slice(0, 22) + '…' : d.stem;
      el.style.display = 'none';
      labelsLayer.appendChild(el);
      docLabelEls.set(d.doc_id, el);
    }

    // ---- In-place Thread Lines (Git History vertical threads) ----
    const verById = new Map<string, GraphVersionNode>(data.version_nodes.map((v) => [v.id, v]));
    const threadPosArr = new Float32Array(data.thread_edges.length * 6);
    const threadGeo = new THREE.BufferGeometry();
    threadGeo.setAttribute('position', new THREE.BufferAttribute(threadPosArr, 3));
    const threadMat = new THREE.LineBasicMaterial({ color: 0x71717a, transparent: true, opacity: 0.5 });
    const threadSegments = new THREE.LineSegments(threadGeo, threadMat);
    threadSegments.frustumCulled = false;
    scene.add(threadSegments);

    // ---- In-place Wikilink Arcs (automatically flatten to straight 2D lines at Top View!) ----
    const ARC_SEGS = 12;
    const docLinkObjects = data.doc_links.map((dl) => {
      const arr = new Float32Array((ARC_SEGS + 1) * 3);
      const geo = new THREE.BufferGeometry();
      geo.setAttribute('position', new THREE.BufferAttribute(arr, 3));
      const mat = new THREE.LineBasicMaterial({ color: accentColors.main, transparent: true, opacity: 0.42 });
      const line = new THREE.Line(geo, mat);
      line.frustumCulled = false;
      scene.add(line);
      return { dl, arr, geo, mat, line };
    });

    // Tag & Unresolved Link Segments
    const tagLinkArr = new Float32Array(data.tag_links.length * 6);
    const tagLinkGeo = new THREE.BufferGeometry();
    tagLinkGeo.setAttribute('position', new THREE.BufferAttribute(tagLinkArr, 3));
    const tagLinkMat = new THREE.LineBasicMaterial({ color: 0x34d399, transparent: true, opacity: 0.22 });
    const tagLinkLines = new THREE.LineSegments(tagLinkGeo, tagLinkMat);
    tagLinkLines.frustumCulled = false;
    scene.add(tagLinkLines);

    const ghostLinkArr = new Float32Array(data.unresolved_links.length * 6);
    const ghostLinkGeo = new THREE.BufferGeometry();
    ghostLinkGeo.setAttribute('position', new THREE.BufferAttribute(ghostLinkArr, 3));
    const ghostLinkMat = new THREE.LineBasicMaterial({ color: 0x52525b, transparent: true, opacity: 0.35 });
    const ghostLinkLines = new THREE.LineSegments(ghostLinkGeo, ghostLinkMat);
    ghostLinkLines.frustumCulled = false;
    scene.add(ghostLinkLines);

    // ---- Pointer Interaction: Raycast Hover + Drag Node in XZ Physics + Click / Double-Click ----
    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();
    const dragPlane = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0);
    const hitPoint = new THREE.Vector3();

    let draggingBody: PhysicsBody | null = null;
    let pointerDownPos = { x: 0, y: 0 };
    let movedDuringDrag = false;
    let hoveredDocId: string | null = null;

    const toNdc = (ev: PointerEvent | MouseEvent) => {
      const rect = renderer.domElement.getBoundingClientRect();
      pointer.x = ((ev.clientX - rect.left) / rect.width) * 2 - 1;
      pointer.y = -((ev.clientY - rect.top) / rect.height) * 2 + 1;
      return { rx: ev.clientX - rect.left, ry: ev.clientY - rect.top };
    };

    const pickNode = () => {
      raycaster.setFromCamera(pointer, camera);
      const hits = raycaster.intersectObjects(pickableMeshes, false);
      return hits.find((h) => h.object.visible) || null;
    };

    const onPointerDown = (ev: PointerEvent) => {
      if (ev.button !== 0) return;
      toNdc(ev);
      pointerDownPos = { x: ev.clientX, y: ev.clientY };
      movedDuringDrag = false;
      const hit = pickNode();
      if (hit && hit.object.userData?.kind === 'doc') {
        const body = bodyMap.get(hit.object.userData.docId);
        if (body) {
          draggingBody = body;
          dragPlane.set(new THREE.Vector3(0, 1, 0), -hit.object.position.y);
          controls.enabled = false;
          body.fx = body.x;
          body.fy = body.y;
          sim.alphaTarget(0.28).restart();
        }
      }
    };

    const onPointerMove = (ev: PointerEvent) => {
      const { rx, ry } = toNdc(ev);
      if (draggingBody) {
        if (Math.hypot(ev.clientX - pointerDownPos.x, ev.clientY - pointerDownPos.y) > 4) {
          movedDuringDrag = true;
        }
        raycaster.setFromCamera(pointer, camera);
        if (raycaster.ray.intersectPlane(dragPlane, hitPoint)) {
          draggingBody.fx = hitPoint.x;
          draggingBody.fy = hitPoint.z;
        }
        if (tooltipRef.current) tooltipRef.current.style.display = 'none';
        return;
      }

      const renderTooltip = (el: HTMLDivElement, title: string, subtitle: string, titleColor?: string) => {
        const titleDiv = document.createElement('div');
        titleDiv.style.fontWeight = '600';
        titleDiv.style.marginBottom = '2px';
        if (titleColor) titleDiv.style.color = titleColor;
        titleDiv.textContent = title;
        const subDiv = document.createElement('div');
        subDiv.style.fontSize = '11px';
        subDiv.style.color = '#a3a3a3';
        subDiv.textContent = subtitle;
        el.replaceChildren(titleDiv, subDiv);
      };

      const hit = pickNode();
      if (hit && hit.object.userData?.kind === 'doc') {
        const doc = docById.get(hit.object.userData.docId);
        const vn = hit.object.userData.version as GraphVersionNode;
        hoveredDocId = doc?.doc_id ?? null;
        renderer.domElement.style.cursor = 'pointer';
        if (tooltipRef.current && doc) {
          tooltipRef.current.style.display = 'block';
          tooltipRef.current.style.left = `${Math.min(wrap.clientWidth - 270, rx + 14)}px`;
          tooltipRef.current.style.top = `${Math.max(10, ry - 12)}px`;
          renderTooltip(tooltipRef.current, doc.title, `${doc.category} · ${vn.date} · 링크 ${doc.degree}개`);
        }
      } else if (hit && hit.object.userData?.kind === 'tag') {
        hoveredDocId = null;
        renderer.domElement.style.cursor = 'pointer';
        if (tooltipRef.current) {
          tooltipRef.current.style.display = 'block';
          tooltipRef.current.style.left = `${Math.min(wrap.clientWidth - 270, rx + 14)}px`;
          tooltipRef.current.style.top = `${Math.max(10, ry - 12)}px`;
          renderTooltip(
            tooltipRef.current,
            String(hit.object.userData.label ?? ''),
            `태그 · 연결된 문서 ${hit.object.userData.count}개 (클릭 시 필터)`,
            '#6ee7b7'
          );
        }
      } else if (hit && hit.object.userData?.kind === 'unresolved') {
        hoveredDocId = null;
        renderer.domElement.style.cursor = 'default';
        if (tooltipRef.current) {
          tooltipRef.current.style.display = 'block';
          tooltipRef.current.style.left = `${Math.min(wrap.clientWidth - 270, rx + 14)}px`;
          tooltipRef.current.style.top = `${Math.max(10, ry - 12)}px`;
          renderTooltip(
            tooltipRef.current,
            `[[${String(hit.object.userData.label ?? '')}]]`,
            '아직 생성되지 않은 링크',
            '#d4d4d8'
          );
        }
      } else {
        hoveredDocId = null;
        renderer.domElement.style.cursor = 'grab';
        if (tooltipRef.current) tooltipRef.current.style.display = 'none';
      }
    };

    const onPointerUp = (ev: PointerEvent) => {
      if (draggingBody) {
        const draggedId = draggingBody.id;
        draggingBody.fx = null;
        draggingBody.fy = null;
        draggingBody = null;
        controls.enabled = true;
        sim.alphaTarget(0);

        if (!movedDuringDrag) {
          toNdc(ev);
          const hit = pickNode();
          if (hit && hit.object.userData?.kind === 'doc') {
            setSelectedDocId(draggedId);
            setSelectedVer(hit.object.userData.version as GraphVersionNode);
          }
        }
      } else {
        const dist = Math.hypot(ev.clientX - pointerDownPos.x, ev.clientY - pointerDownPos.y);
        if (dist < 4 && ev.button === 0) {
          toNdc(ev);
          const hit = pickNode();
          if (hit && hit.object.userData?.kind === 'tag') {
            setSearch(String(hit.object.userData.tag || ''));
            setHudCollapsed(false);
          } else {
            setSelectedDocId(null);
            setSelectedVer(null);
          }
        }
      }
    };

    const onDblClick = (ev: MouseEvent) => {
      toNdc(ev);
      const hit = pickNode();
      if (hit && hit.object.userData?.kind === 'doc') {
        openFile(hit.object.userData.docId);
      }
    };

    renderer.domElement.addEventListener('pointerdown', onPointerDown);
    window.addEventListener('pointermove', onPointerMove);
    window.addEventListener('pointerup', onPointerUp);
    renderer.domElement.addEventListener('dblclick', onDblClick);

    const resizeObs = new ResizeObserver(() => {
      const w = wrap.clientWidth;
      const h = wrap.clientHeight;
      if (w > 0 && h > 0) {
        camera.aspect = w / h;
        camera.updateProjectionMatrix();
        renderer.setSize(w, h);
      }
    });
    resizeObs.observe(wrap);

    // ---- Helper to compute active head version of a doc at current timeline date ----
    const tmpVec = new THREE.Vector3();
    const tmpWorldPos = new THREE.Vector3();
    let rafId = 0;
    let lastPreset: 'top' | '3d' = '3d';

    const animate = () => {
      rafId = requestAnimationFrame(animate);
      const st = stateRef.current;

      // Smooth camera preset animation
      if (camAnimRef.current.active) {
        camera.position.lerp(camAnimRef.current.targetPos, 0.085);
        controls.target.lerp(camAnimRef.current.targetLook, 0.085);
        if (
          camera.position.distanceTo(camAnimRef.current.targetPos) < 0.25 &&
          controls.target.distanceTo(camAnimRef.current.targetLook) < 0.15
        ) {
          camAnimRef.current.active = false;
        }
      }

      controls.update();

      // Polar angle drives seamless visual adaptation: 0 = Top-Down 2D Force Graph, >0.42 = Full 3D Time-Axis!
      const polar = controls.getPolarAngle();
      const depthBlend = THREE.MathUtils.smoothstep(polar, 0.14, 0.44);
      const nextPreset: 'top' | '3d' = polar < 0.25 ? 'top' : '3d';
      if (nextPreset !== lastPreset) {
        lastPreset = nextPreset;
        setViewPreset(nextPreset);
      }

      const cutoffDate = st.showAllDates || data.unique_dates.length === 0
        ? '9999-12-31'
        : data.unique_dates[Math.min(st.dateIdx, data.unique_dates.length - 1)];

      // Active doc head lookup at cutoffDate
      const activeHeadByDoc = new Map<string, GraphVersionNode>();
      const visibleDocs = new Set<string>();
      const matchDocs = new Set<string>();
      const hasSearch = st.search.length > 0 || st.highlightSet.size > 0;

      for (const d of data.docs) {
        if (st.activeCategory !== '전체' && d.category !== st.activeCategory) continue;
        if (!st.showOrphans && d.is_orphan) continue;
        if (!st.showMetaNodes && d.is_meta) continue;
        const vers = versionsByDoc.get(d.doc_id) || [];
        let head: GraphVersionNode | null = null;
        for (const v of vers) {
          if (v.date <= cutoffDate) head = v;
        }
        if (!head) continue;
        visibleDocs.add(d.doc_id);
        activeHeadByDoc.set(d.doc_id, head);

        if (hasSearch) {
          const hitSearch =
            st.search.length > 0 &&
            (d.title.toLowerCase().includes(st.search) ||
              d.stem.toLowerCase().includes(st.search) ||
              d.tags.some((t) => t.toLowerCase().includes(st.search)));
          const hitExt = st.highlightSet.has(d.doc_id);
          if (hitSearch || hitExt) matchDocs.add(d.doc_id);
        }
      }

      const focusDoc = st.selectedDocId || hoveredDocId;
      const focusNeighbors = focusDoc ? docNeighbors.get(focusDoc) : null;

      // Update version node positions & visual states
      for (const entry of versionMeshes) {
        const { vn, doc, mesh, mat, baseScale } = entry;
        const body = bodyMap.get(doc.doc_id)!;
        const isDocVisible = visibleDocs.has(doc.doc_id) && vn.date <= cutoffDate;
        const isHead = activeHeadByDoc.get(doc.doc_id)?.id === vn.id;

        // Top-down flattens Y toward 0 smoothly while 3D shows true Git timestamp height!
        const visualY = vn.y * depthBlend;
        mesh.position.set(body.x, visualY, body.y);

        if (!isDocVisible || (!isHead && depthBlend < 0.05)) {
          mesh.visible = false;
          continue;
        }
        mesh.visible = true;

        const isFocused = focusDoc === doc.doc_id;
        const isNeighbor = Boolean(focusNeighbors?.has(doc.doc_id));
        const isHighlighted = matchDocs.has(doc.doc_id);
        const isActiveEditor = st.activeNotePath === doc.doc_id;

        let alpha = isHead ? 0.94 : 0.5 * depthBlend;
        let sc = isHead ? baseScale : baseScale * 0.58;
        if (hasSearch) {
          if (isHighlighted) {
            alpha = 1.0;
            sc *= 1.38;
            mat.color.setHex(accentColors.hi);
          } else {
            alpha *= 0.16;
            mat.color.set(doc.color);
          }
        } else if (focusDoc) {
          if (isFocused) {
            alpha = 1.0;
            sc *= 1.25;
            mat.color.setHex(0xffffff);
          } else if (isNeighbor) {
            alpha = isHead ? 0.95 : 0.45 * depthBlend;
            mat.color.set(doc.color);
          } else {
            alpha *= 0.2;
            mat.color.set(doc.color);
          }
        } else {
          mat.color.set(isActiveEditor && isHead ? '#22d3ee' : doc.color);
        }
        mat.opacity = alpha;
        mesh.scale.setScalar(sc);
      }

      // Selection & Active Editor Rings
      if (st.selectedDocId && activeHeadByDoc.has(st.selectedDocId)) {
        const b = bodyMap.get(st.selectedDocId)!;
        const head = activeHeadByDoc.get(st.selectedDocId)!;
        selRing.visible = true;
        selRing.position.set(b.x, head.y * depthBlend, b.y);
      } else {
        selRing.visible = false;
      }

      if (st.activeNotePath && activeHeadByDoc.has(st.activeNotePath)) {
        const b = bodyMap.get(st.activeNotePath)!;
        const head = activeHeadByDoc.get(st.activeNotePath)!;
        activeRing.visible = true;
        activeRing.position.set(b.x, head.y * depthBlend, b.y);
      } else {
        activeRing.visible = false;
      }

      // Update Vertical Git Thread Segments in-place
      threadMat.opacity = 0.52 * depthBlend;
      threadSegments.visible = depthBlend > 0.04;
      if (threadSegments.visible) {
        let off = 0;
        for (const te of data.thread_edges) {
          const src = verById.get(te.source);
          const dst = verById.get(te.target);
          if (!src || !dst || !visibleDocs.has(te.doc_id) || dst.date > cutoffDate) {
            threadPosArr[off++] = 0; threadPosArr[off++] = 0; threadPosArr[off++] = 0;
            threadPosArr[off++] = 0; threadPosArr[off++] = 0; threadPosArr[off++] = 0;
            continue;
          }
          const b = bodyMap.get(te.doc_id)!;
          threadPosArr[off++] = b.x;
          threadPosArr[off++] = src.y * depthBlend;
          threadPosArr[off++] = b.y;
          threadPosArr[off++] = b.x;
          threadPosArr[off++] = dst.y * depthBlend;
          threadPosArr[off++] = b.y;
        }
        (threadGeo.attributes.position as THREE.BufferAttribute).needsUpdate = true;
      }

      // Update Wikilink Arcs in-place (head-to-head)
      for (const lo of docLinkObjects) {
        const sHead = activeHeadByDoc.get(lo.dl.source_doc);
        const tHead = activeHeadByDoc.get(lo.dl.target_doc);
        if (!sHead || !tHead) {
          lo.line.visible = false;
          continue;
        }
        lo.line.visible = true;
        const sb = bodyMap.get(lo.dl.source_doc)!;
        const tb = bodyMap.get(lo.dl.target_doc)!;
        const sy = sHead.y * depthBlend;
        const ty = tHead.y * depthBlend;
        const archHeight = (2.0 + Math.hypot(tb.x - sb.x, tb.y - sb.y) * 0.06) * depthBlend;

        const mx = (sb.x + tb.x) * 0.5;
        const mz = (sb.y + tb.y) * 0.5;
        const my = (sy + ty) * 0.5 + archHeight;

        let idx = 0;
        for (let i = 0; i <= ARC_SEGS; i++) {
          const t = i / ARC_SEGS;
          const inv = 1 - t;
          lo.arr[idx++] = inv * inv * sb.x + 2 * inv * t * mx + t * t * tb.x;
          lo.arr[idx++] = inv * inv * sy + 2 * inv * t * my + t * t * ty;
          lo.arr[idx++] = inv * inv * sb.y + 2 * inv * t * mz + t * t * tb.y;
        }
        (lo.geo.attributes.position as THREE.BufferAttribute).needsUpdate = true;

        const touchedFocus = focusDoc && (lo.dl.source_doc === focusDoc || lo.dl.target_doc === focusDoc);
        const touchedMatch = hasSearch && (matchDocs.has(lo.dl.source_doc) || matchDocs.has(lo.dl.target_doc));
        if (focusDoc) {
          lo.mat.opacity = touchedFocus ? 0.92 : 0.06;
          lo.mat.color.setHex(touchedFocus ? accentColors.hi : 0x52525b);
        } else if (hasSearch) {
          lo.mat.opacity = touchedMatch ? 0.72 : 0.06;
          lo.mat.color.setHex(touchedMatch ? accentColors.hi : 0x52525b);
        } else {
          lo.mat.opacity = 0.24;
          lo.mat.color.setHex(accentColors.main);
        }
      }

      // Optional Tag nodes & links
      tagLinkLines.visible = st.showTags;
      let tOff = 0;
      for (const tm of tagMeshes) {
        tm.mesh.visible = st.showTags;
        if (st.showTags) {
          const b = bodyMap.get(tm.id)!;
          tm.mesh.position.set(b.x, 0, b.y);
        }
      }
      if (st.showTags) {
        for (const tl of data.tag_links) {
          const head = activeHeadByDoc.get(tl.source_doc);
          if (!head) {
            tagLinkArr[tOff++] = 0; tagLinkArr[tOff++] = 0; tagLinkArr[tOff++] = 0;
            tagLinkArr[tOff++] = 0; tagLinkArr[tOff++] = 0; tagLinkArr[tOff++] = 0;
            continue;
          }
          const db = bodyMap.get(tl.source_doc)!;
          const tb = bodyMap.get(tl.target_tag)!;
          tagLinkArr[tOff++] = db.x; tagLinkArr[tOff++] = head.y * depthBlend; tagLinkArr[tOff++] = db.y;
          tagLinkArr[tOff++] = tb.x; tagLinkArr[tOff++] = 0; tagLinkArr[tOff++] = tb.y;
        }
        (tagLinkGeo.attributes.position as THREE.BufferAttribute).needsUpdate = true;
      }

      // Optional Unresolved Ghost nodes & links
      ghostLinkLines.visible = !st.hideUnresolved;
      for (const gm of ghostMeshes) {
        gm.mesh.visible = !st.hideUnresolved;
        if (!st.hideUnresolved) {
          const b = bodyMap.get(gm.id)!;
          gm.mesh.position.set(b.x, 0, b.y);
        }
      }
      if (!st.hideUnresolved) {
        let gOff = 0;
        for (const ul of data.unresolved_links) {
          const head = activeHeadByDoc.get(ul.source_doc);
          if (!head) {
            ghostLinkArr[gOff++] = 0; ghostLinkArr[gOff++] = 0; ghostLinkArr[gOff++] = 0;
            ghostLinkArr[gOff++] = 0; ghostLinkArr[gOff++] = 0; ghostLinkArr[gOff++] = 0;
            continue;
          }
          const db = bodyMap.get(ul.source_doc)!;
          const ub = bodyMap.get(ul.target_unresolved)!;
          ghostLinkArr[gOff++] = db.x; ghostLinkArr[gOff++] = head.y * depthBlend; ghostLinkArr[gOff++] = db.y;
          ghostLinkArr[gOff++] = ub.x; ghostLinkArr[gOff++] = 0; ghostLinkArr[gOff++] = ub.y;
        }
        (ghostLinkGeo.attributes.position as THREE.BufferAttribute).needsUpdate = true;
      }

      // Time ruler labels projection
      const cw = wrap.clientWidth;
      const ch = wrap.clientHeight;
      rulerLine.visible = depthBlend > 0.05;
      rulerMat.opacity = 0.65 * depthBlend;
      for (const tk of tickEntries) {
        tk.line.visible = depthBlend > 0.05;
        tk.mat.opacity = 0.55 * depthBlend;
        if (depthBlend <= 0.05) {
          tk.el.style.display = 'none';
          continue;
        }
        tmpVec.set(RULER_X - 1.1, tk.y * depthBlend, 0).project(camera);
        if (tmpVec.z > 1) {
          tk.el.style.display = 'none';
          continue;
        }
        tk.el.style.display = 'block';
        tk.el.style.opacity = String(depthBlend);
        tk.el.style.left = `${(tmpVec.x * 0.5 + 0.5) * cw}px`;
        tk.el.style.top = `${(-tmpVec.y * 0.5 + 0.5) * ch}px`;
      }

      // Obsidian-style zoom-fade doc labels (pinned always visible; nearby nodes fade in smoothly as camera approaches)
      const labelCandidates: {
        el: HTMLDivElement;
        sx: number;
        sy: number;
        opacity: number;
        pinned: boolean;
        priority: number;
      }[] = [];

      for (const d of data.docs) {
        const el = docLabelEls.get(d.doc_id);
        if (!el) continue;
        if (!visibleDocs.has(d.doc_id)) {
          el.style.display = 'none';
          continue;
        }
        const isPinned =
          st.selectedDocId === d.doc_id ||
          hoveredDocId === d.doc_id ||
          matchDocs.has(d.doc_id) ||
          st.activeNotePath === d.doc_id;
        const isNeighbor = Boolean(focusDoc && focusNeighbors?.has(d.doc_id));
        const b = bodyMap.get(d.doc_id)!;
        const head = activeHeadByDoc.get(d.doc_id)!;
        tmpWorldPos.set(b.x, head.y * depthBlend, b.y);
        const nodeDist = tmpWorldPos.distanceTo(camera.position);

        // Hub nodes (higher degree) fade in slightly earlier on zoom-in, matching Obsidian's graph feel
        const hubBonus = Math.min(14, Math.sqrt(Math.max(0, d.degree)) * 4.2);
        const fadeStart = 48 + hubBonus;
        const fadeEnd = 20 + hubBonus * 0.45;

        let opacity = 0;
        if (isPinned) {
          opacity = 1;
        } else if (st.showLabels) {
          opacity = 0.92;
        } else if (isNeighbor && nodeDist < 72) {
          opacity = 0.88;
        } else if (nodeDist < fadeStart) {
          const t = THREE.MathUtils.clamp((fadeStart - nodeDist) / Math.max(1, fadeStart - fadeEnd), 0, 1);
          opacity = t * t * (3 - 2 * t) * 0.92;
        }

        if (opacity < 0.04) {
          el.style.display = 'none';
          continue;
        }

        if (!isPinned && ((hasSearch && !matchDocs.has(d.doc_id)) || (focusDoc && !isNeighbor))) {
          opacity *= 0.18;
          if (opacity < 0.05) {
            el.style.display = 'none';
            continue;
          }
        }

        tmpVec.copy(tmpWorldPos).project(camera);
        if (
          tmpVec.z < -1 ||
          tmpVec.z > 1 ||
          tmpVec.x < -1.08 ||
          tmpVec.x > 1.08 ||
          tmpVec.y < -1.08 ||
          tmpVec.y > 1.08
        ) {
          el.style.display = 'none';
          continue;
        }

        const sx = (tmpVec.x * 0.5 + 0.5) * cw;
        const sy = (-tmpVec.y * 0.5 + 0.5) * ch;
        labelCandidates.push({
          el,
          sx,
          sy,
          opacity,
          pinned: isPinned,
          priority: (isPinned ? 10000 : 0) + (isNeighbor ? 2000 : 0) + d.degree * 12 - nodeDist,
        });
      }

      // Screen-space decluttering to keep zoomed-in labels clean and readable
      labelCandidates.sort((a, b) => b.priority - a.priority);
      const placedLabels: { sx: number; sy: number }[] = [];
      for (const c of labelCandidates) {
        if (!c.pinned && !st.showLabels) {
          let overlaps = false;
          for (const p of placedLabels) {
            if (Math.abs(c.sx - p.sx) < 92 && Math.abs(c.sy - p.sy) < 18) {
              overlaps = true;
              break;
            }
          }
          if (overlaps) {
            c.el.style.display = 'none';
            continue;
          }
        }
        placedLabels.push({ sx: c.sx, sy: c.sy });
        c.el.style.display = 'block';
        c.el.style.opacity = c.opacity.toFixed(2);
        c.el.style.zIndex = c.pinned ? '3' : '1';
        c.el.style.left = `${c.sx}px`;
        c.el.style.top = `${c.sy}px`;
      }

      // Tag labels fade in on zoom-in too (or always when showLabels is enabled)
      for (const tm of tagMeshes) {
        const tEl = tagLabelEls.get(tm.id);
        if (!tEl) continue;
        if (!st.showTags) {
          tEl.style.display = 'none';
          continue;
        }
        const tb = bodyMap.get(tm.id)!;
        tmpWorldPos.set(tb.x, 0, tb.y);
        const tagDist = tmpWorldPos.distanceTo(camera.position);
        let tagOpacity = st.showLabels ? 0.88 : 0;
        if (!st.showLabels && tagDist < 42) {
          const t = THREE.MathUtils.clamp((42 - tagDist) / 20, 0, 1);
          tagOpacity = t * t * (3 - 2 * t) * 0.85;
        }
        if (tagOpacity < 0.05) {
          tEl.style.display = 'none';
          continue;
        }
        tmpVec.copy(tmpWorldPos).project(camera);
        if (tmpVec.z < -1 || tmpVec.z > 1 || tmpVec.x < -1.08 || tmpVec.x > 1.08 || tmpVec.y < -1.08 || tmpVec.y > 1.08) {
          tEl.style.display = 'none';
          continue;
        }
        tEl.style.display = 'block';
        tEl.style.opacity = tagOpacity.toFixed(2);
        tEl.style.left = `${(tmpVec.x * 0.5 + 0.5) * cw}px`;
        tEl.style.top = `${(-tmpVec.y * 0.5 + 0.5) * ch}px`;
      }

      renderer.render(scene, camera);
    };

    animate();

    return () => {
      cancelAnimationFrame(rafId);
      sim.stop();
      resizeObs.disconnect();
      renderer.domElement.removeEventListener('pointerdown', onPointerDown);
      window.removeEventListener('pointermove', onPointerMove);
      window.removeEventListener('pointerup', onPointerUp);
      renderer.domElement.removeEventListener('dblclick', onDblClick);
      controls.dispose();
      renderer.dispose();
    };
  }, [data]);

  // Compute live bounding radius of visible nodes so Top/3D/Fit All always frames everything cleanly
  const computeFitDistance = () => {
    const w = wrapRef.current?.clientWidth || 800;
    const h = wrapRef.current?.clientHeight || 600;
    const aspect = w / Math.max(1, h);
    let maxR = 16;
    const bodies = bodyByIdRef.current;
    if (data) {
      for (const d of data.docs) {
        if (activeCategory !== '전체' && d.category !== activeCategory) continue;
        if (!showOrphans && d.is_orphan) continue;
        if (!showMetaNodes && d.is_meta) continue;
        const b = bodies.get(d.doc_id);
        if (!b) continue;
        const r = Math.hypot(b.x, b.y);
        if (r > maxR) maxR = r;
      }
    }
    const vFovRad = (42 * Math.PI) / 180;
    const hFovRad = 2 * Math.atan(Math.tan(vFovRad / 2) * aspect);
    const minHalfFov = Math.min(vFovRad, hFovRad) / 2;
    const paddedR = Math.max(maxR, 18) * 1.28;
    return Math.min(340, Math.max(36, paddedR / Math.sin(minHalfFov)));
  };

  const flyTopView = () => {
    const dist = computeFitDistance();
    setViewPreset('top');
    camAnimRef.current = {
      active: true,
      targetPos: new THREE.Vector3(0, dist, 0.05),
      targetLook: new THREE.Vector3(0, 0, 0),
    };
  };

  const fly3DView = () => {
    const dist = computeFitDistance();
    setViewPreset('3d');
    camAnimRef.current = {
      active: true,
      targetPos: new THREE.Vector3(dist * 0.42, dist * 0.34, dist * 0.85),
      targetLook: new THREE.Vector3(0, 0, 0),
    };
  };

  const focusActiveNote = () => {
    if (!activeNotePath || !data) return;
    flyToDoc(activeNotePath);
  };

  const flyToDoc = (docId: string) => {
    if (!data) return;
    const b = bodyByIdRef.current.get(docId);
    const doc = data.docs.find((d) => d.doc_id === docId);
    if (!b || !doc) return;
    setSelectedDocId(docId);
    setSelectedVer(null);
    if (wrapRef.current && wrapRef.current.clientWidth < 720) {
      setHudCollapsed(true);
    }
    camAnimRef.current = {
      active: true,
      targetPos: new THREE.Vector3(b.x + 12, doc.latest_y + 12, b.y + 16),
      targetLook: new THREE.Vector3(b.x, doc.latest_y * 0.5, b.y),
    };
  };

  const searchMatches = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q || !data) return [];
    return data.docs
      .filter((d) => {
        if (!showMetaNodes && d.is_meta) return false;
        if (!showOrphans && d.is_orphan) return false;
        if (activeCategory !== '전체' && d.category !== activeCategory) return false;
        return (
          d.title.toLowerCase().includes(q) ||
          d.stem.toLowerCase().includes(q) ||
          d.tags.some((t) => t.toLowerCase().includes(q))
        );
      })
      .sort((a, b) => b.degree - a.degree)
      .slice(0, 8);
  }, [search, data, showMetaNodes, showOrphans, activeCategory]);

  const selectedDoc = useMemo(
    () => (selectedDocId && data ? data.docs.find((d) => d.doc_id === selectedDocId) || null : null),
    [selectedDocId, data]
  );

  const selectedNeighbors = useMemo(() => {
    if (!selectedDocId || !data) return [];
    const set = new Set<string>();
    for (const dl of data.doc_links) {
      if (dl.source_doc === selectedDocId) set.add(dl.target_doc);
      if (dl.target_doc === selectedDocId) set.add(dl.source_doc);
    }
    return data.docs.filter((d) => set.has(d.doc_id));
  }, [selectedDocId, data]);

  const currentDateLabel =
    showAllDates || !data?.unique_dates.length
      ? tx('전체 시기', 'All time')
      : data.unique_dates[Math.min(dateIdx, data.unique_dates.length - 1)];

  return (
    <div className="g3d-root">
      <div ref={wrapRef} className="g3d-canvas" />
      <div ref={labelsRef} className="g3d-labels" />
      <div ref={tooltipRef} className="g3d-tooltip" style={{ display: 'none' }} />

      {loading && !data && (
        <div
          style={{
            position: 'absolute',
            inset: 0,
            zIndex: 20,
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            gap: 10,
            background: 'rgba(18, 18, 18, 0.72)',
            color: '#efefef',
            fontSize: 13,
          }}
        >
          <Loader2 size={24} className="spin" style={{ color: 'var(--color-lavender)' }} />
          <span>{tx('3D 지식 그래프를 구성하는 중…', 'Building 3D knowledge graph…')}</span>
        </div>
      )}

      {/* Top-Left HUD */}
      <div className="g3d-hud">
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
          <div>
            <div style={{ fontSize: 13.5, fontWeight: 700, color: '#efefef' }}>{tx('통합 물리 3D 시간축', 'Unified 3D Physics + Time Axis')}</div>
            <div style={{ fontSize: 11, color: '#a3a3a3' }}>
              {loading
                ? tx('그래프 빌드 중...', 'Building graph...')
                : tx(
                    `${data?.total_docs ?? 0}문서 · ${data?.total_versions ?? 0}버전 · ${data?.total_doc_links ?? 0}링크`,
                    `${data?.total_docs ?? 0} notes · ${data?.total_versions ?? 0} versions · ${data?.total_doc_links ?? 0} links`
                  )}
            </div>
          </div>
          <div style={{ display: 'flex', gap: 4 }}>
            <button className="icon-btn" title={tx('그래프 재빌드', 'Rebuild graph')} onClick={() => void loadGraph(true)}>
              <RefreshCw size={13} />
            </button>
            <button className="icon-btn" title={tx('HUD 접기/펼치기', 'Toggle HUD')} onClick={() => setHudCollapsed(!hudCollapsed)}>
              {hudCollapsed ? <ChevronDown size={14} /> : <ChevronUp size={14} />}
            </button>
          </div>
        </div>

        {/* Camera Viewpoint Presets */}
        <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
          <button
            className={`chip ${viewPreset === 'top' ? 'active' : ''}`}
            onClick={flyTopView}
            title={tx('위에서 내려다보며 라이브 물리 그래프 탐색', 'Explore live physics graph from top view')}
          >
            {tx('탑뷰 (평면)', 'Top View')}
          </button>
          <button
            className={`chip ${viewPreset === '3d' ? 'active' : ''}`}
            onClick={fly3DView}
            title={tx('기울여서 Git 시간축 수직 스레드 확인', 'Tilt to view vertical Git time-axis threads')}
          >
            {tx('3D 시간축', '3D Time Axis')}
          </button>
          <button
            className="chip"
            onClick={() => (viewPreset === 'top' ? flyTopView() : fly3DView())}
            title={tx('모든 노드가 화면에 들어오게 자동 맞춤', 'Fit all nodes to screen')}
          >
            {tx('전체 맞춤', 'Fit All')}
          </button>
          {activeNotePath && (
            <button className="chip" onClick={focusActiveNote} title={tx('현재 열린 노트 포커스', 'Focus active note')}>
              <Crosshair size={11} />
              {tx('현재 노트', 'Active Note')}
            </button>
          )}
          <button
            className={`chip ${physicsOpen ? 'active' : ''}`}
            onClick={() => {
              if (!physicsOpen) setHudCollapsed(false);
              setPhysicsOpen(!physicsOpen);
            }}
          >
            <SlidersHorizontal size={11} />
            {tx('물리', 'Physics')}
          </button>
        </div>

        {!hudCollapsed && (
          <>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              <input
                className="ui-input"
                style={{ background: '#171717', borderColor: '#3f3f3f', padding: '5px 9px', fontSize: 12.5 }}
                placeholder={tx('노트 제목 · 태그 검색 (Enter로 이동)...', 'Search notes or tags (Enter to jump)...')}
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && searchMatches[0]) {
                    e.preventDefault();
                    flyToDoc(searchMatches[0].doc_id);
                  }
                }}
              />
              {searchMatches.length > 0 && (
                <div
                  style={{
                    background: '#171717',
                    border: '1px solid #3f3f3f',
                    borderRadius: 6,
                    maxHeight: 170,
                    overflowY: 'auto',
                    display: 'flex',
                    flexDirection: 'column',
                  }}
                >
                  {searchMatches.map((m) => (
                    <button
                      key={m.doc_id}
                      type="button"
                      onClick={() => flyToDoc(m.doc_id)}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 8,
                        padding: '5px 8px',
                        fontSize: 11.5,
                        color: '#e5e5e5',
                        textAlign: 'left',
                        borderBottom: '1px solid rgba(255,255,255,0.06)',
                      }}
                    >
                      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{m.title}</span>
                      <span style={{ fontSize: 10.5, color: '#a3a3a3', flexShrink: 0 }}>{m.category}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>

            {graphHighlightPaths.length > 0 && (
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', fontSize: 11.5, color: '#c4b5fd' }}>
                <span>{tx(`검색 강조 ${graphHighlightPaths.length}건 활성`, `${graphHighlightPaths.length} search highlights active`)}</span>
                <button className="chip" onClick={() => setGraphHighlightPaths([])}>{tx('해제', 'Clear')}</button>
              </div>
            )}

            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
              {['전체', ...(data?.cat_centers.map((c) => c.category) || [])].map((cat) => (
                <button
                  key={cat}
                  className={`chip ${activeCategory === cat ? 'active' : ''}`}
                  onClick={() => setActiveCategory(cat)}
                >
                  {cat === '전체' ? tx('전체', 'All') : cat}
                </button>
              ))}
            </div>

            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, fontSize: 11.5, color: '#bcbcbc' }}>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4, cursor: 'pointer' }}>
                <input type="checkbox" checked={showTags} onChange={(e) => setShowTags(e.target.checked)} />
                {tx('태그', 'Tags')}
              </label>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4, cursor: 'pointer' }}>
                <input type="checkbox" checked={showOrphans} onChange={(e) => setShowOrphans(e.target.checked)} />
                {tx('고아 노트', 'Orphans')}
              </label>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4, cursor: 'pointer' }}>
                <input type="checkbox" checked={!hideUnresolved} onChange={(e) => setHideUnresolved(!e.target.checked)} />
                {tx('미생성 링크', 'Unresolved')}
              </label>
              <label
                style={{ display: 'inline-flex', alignItems: 'center', gap: 4, cursor: 'pointer' }}
                title={tx('대문(_전체_대시보드), *_지도, _LOG/_SCHEMA 등 인덱스·메타 노드 표시', 'Show index/meta nodes (_LOG, _SCHEMA, maps)')}
              >
                <input type="checkbox" checked={showMetaNodes} onChange={(e) => setShowMetaNodes(e.target.checked)} />
                {tx('대문·지도', 'Meta/Maps')}
              </label>
              <label
                style={{ display: 'inline-flex', alignItems: 'center', gap: 4, cursor: 'pointer' }}
                title={tx('체크 해제 시 옵시디언처럼 줌인하면 라벨이 자동으로 나타납니다', 'When unchecked, labels appear automatically on zoom')}
              >
                <input type="checkbox" checked={showLabels} onChange={(e) => setShowLabels(e.target.checked)} />
                {tx('라벨 항상', 'Always Labels')}
              </label>
            </div>

            {physicsOpen && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6, paddingTop: 4, borderTop: '1px solid rgba(255,255,255,0.08)' }}>
                <label className="g3d-slider-row">
                  <span>{tx('중심력', 'Center')}</span>
                  <input type="range" min={0} max={2} step={0.05} value={centerStrength} onChange={(e) => setCenterStrength(Number(e.target.value))} />
                  <span>{centerStrength.toFixed(2)}</span>
                </label>
                <label className="g3d-slider-row">
                  <span>{tx('반발력', 'Repel')}</span>
                  <input type="range" min={2} max={30} step={0.5} value={repelStrength} onChange={(e) => setRepelStrength(Number(e.target.value))} />
                  <span>{repelStrength.toFixed(1)}</span>
                </label>
                <label className="g3d-slider-row">
                  <span>{tx('링크력', 'Link')}</span>
                  <input type="range" min={0.1} max={3} step={0.1} value={linkStrength} onChange={(e) => setLinkStrength(Number(e.target.value))} />
                  <span>{linkStrength.toFixed(1)}</span>
                </label>
                <label className="g3d-slider-row">
                  <span>{tx('링크거리', 'Distance')}</span>
                  <input type="range" min={80} max={480} step={10} value={linkDistance} onChange={(e) => setLinkDistance(Number(e.target.value))} />
                  <span>{linkDistance}</span>
                </label>
                <label className="g3d-slider-row">
                  <span>{tx('카테고리', 'Cluster')}</span>
                  <input type="range" min={0} max={0.35} step={0.01} value={clusterStrength} onChange={(e) => setClusterStrength(Number(e.target.value))} />
                  <span>{clusterStrength.toFixed(2)}</span>
                </label>
                <div style={{ display: 'flex', justifyContent: 'flex-end', paddingTop: 2 }}>
                  <button
                    className="chip"
                    onClick={() => {
                      setActiveCategory('전체');
                      setShowTags(false);
                      setShowOrphans(config?.graph.showOrphans ?? true);
                      setHideUnresolved(config?.graph.hideUnresolved ?? true);
                      setShowLabels(false);
                      setShowMetaNodes(false);
                      setCenterStrength(config?.graph.centerStrength ?? 0.5);
                      setRepelStrength(config?.graph.repelStrength ?? 10);
                      setLinkStrength(config?.graph.linkStrength ?? 1.0);
                      setLinkDistance(config?.graph.linkDistance ?? 220);
                      setClusterStrength(0.08);
                      try {
                        window.localStorage.removeItem(GRAPH_SETTINGS_KEY);
                      } catch {
                        // ignore storage failure
                      }
                      notify(tx('3D 그래프 설정을 기본값으로 복원했습니다.', 'Reset 3D graph settings to defaults.'));
                    }}
                  >
                    {tx('기본값 복원', 'Reset Defaults')}
                  </button>
                </div>
              </div>
            )}
          </>
        )}
      </div>

      {/* Bottom Timeline Bar */}
      <div className="g3d-timeline">
        <button
          className="icon-btn"
          title={playing ? tx('일시정지', 'Pause') : tx('지식 성장 타임라인 재생', 'Play knowledge growth timeline')}
          onClick={() => {
            if (!playing && dateIdx >= (data?.unique_dates.length ?? 1) - 1) setDateIdx(0);
            setPlaying(!playing);
          }}
        >
          {playing ? <Pause size={14} /> : <Play size={14} />}
        </button>
        <span style={{ fontSize: 12, fontWeight: 600, color: '#efefef', minWidth: 68, whiteSpace: 'nowrap' }}>{currentDateLabel}</span>
        <input
          type="range"
          min={0}
          max={Math.max(0, (data?.unique_dates.length ?? 1) - 1)}
          value={showAllDates ? Math.max(0, (data?.unique_dates.length ?? 1) - 1) : dateIdx}
          style={{ width: 'min(200px, 38%)', minWidth: 80, flex: 1, accentColor: 'var(--color-amethyst)' }}
          onChange={(e) => {
            setShowAllDates(false);
            setPlaying(false);
            setDateIdx(Number(e.target.value));
          }}
        />
        <button
          className={`chip ${showAllDates ? 'active' : ''}`}
          onClick={() => {
            setPlaying(false);
            setShowAllDates(true);
            setDateIdx(Math.max(0, (data?.unique_dates.length ?? 1) - 1));
          }}
        >
          {tx('전체 보기', 'Show All')}
        </button>
      </div>

      {/* Right Preview Drawer */}
      {selectedDoc && (
        <aside className="g3d-drawer">
          <div style={{ padding: '12px 14px', borderBottom: '1px solid rgba(255,255,255,0.08)', display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 }}>
            <div style={{ minWidth: 0 }}>
              <div style={{ fontSize: 14.5, fontWeight: 700, color: '#efefef', wordBreak: 'keep-all' }}>
                {selectedDoc.title}
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 6 }}>
                <span className="chip accent">{selectedDoc.category}</span>
                <span className="chip">{tx(`이력 ${selectedDoc.version_count}회`, `${selectedDoc.version_count} rev`)}</span>
                <span className="chip">{tx(`링크 ${selectedDoc.degree}`, `${selectedDoc.degree} links`)}</span>
                {selectedVer && <span className="chip">{selectedVer.date}</span>}
              </div>
            </div>
            <button className="icon-btn" onClick={() => setSelectedDocId(null)}>
              <X size={15} />
            </button>
          </div>

          <div style={{ flex: 1, overflowY: 'auto', padding: '12px 14px', display: 'flex', flexDirection: 'column', gap: 10, fontSize: 12.5, color: '#bcbcbc' }}>
            <button
              className="ui-btn primary"
              style={{ justifyContent: 'center' }}
              onClick={() => openFile(selectedDoc.doc_id)}
            >
              <ExternalLink size={13} />
              {tx('에디터에서 열기', 'Open in Editor')}
            </button>

            {selectedVer?.commit_msg && (
              <div style={{ background: '#171717', padding: '7px 10px', borderRadius: 6, fontSize: 11.5 }}>
                <span style={{ color: 'var(--color-lavender)' }}>{selectedVer.commit_hash}</span> · {selectedVer.commit_msg}
              </div>
            )}

            {selectedNeighbors.length > 0 && (
              <div>
                <div style={{ fontSize: 11.5, fontWeight: 600, color: '#efefef', marginBottom: 6 }}>
                  {tx('연결된 노트', 'Connected Notes')} ({selectedNeighbors.length})
                </div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                  {selectedNeighbors.map((nb) => (
                    <button
                      key={nb.doc_id}
                      className="chip accent"
                      onClick={() => {
                        setSelectedDocId(nb.doc_id);
                        setSelectedVer(null);
                      }}
                    >
                      {nb.stem}
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.55, background: '#171717', borderRadius: 8, padding: '10px 12px' }}>
              {selectedDoc.preview}
            </div>
          </div>
        </aside>
      )}
    </div>
  );
}
