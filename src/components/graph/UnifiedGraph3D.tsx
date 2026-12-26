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
import { useWorkspaceCore } from '../../state/workspaceStore';
import type { Graph3DData, GraphDoc, GraphVersionNode } from '../../types/vault';
import type {
  PhysicsWorkerInMsg,
  PhysicsWorkerOutMsg,
  WorkerBodyInit,
  WorkerFilterFlags,
  WorkerLinkInit,
  WorkerPhysicsParams,
} from './graphPhysics.worker';
import { createGpuBezierArcs, createGpuThreadLines, createImpostorNodesMesh } from './graphShaders';
import { pickGraphNode, type PickLayer } from './graphPicking';
import {
  declutterLabels,
  renderGraphLabelsCanvas,
  type LabelCandidate,
  type TickLabelItem,
} from './graphLabelCanvas';

interface FallbackPhysicsBody extends d3Force.SimulationNodeDatum {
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

const GRAPH_SETTINGS_KEY = 'stratum.graph3d.settings.v1';
const ACCENT_HEX_MAP: Record<string, { main: number; hi: number }> = {
  'terra-amber': { main: 0xe09145, hi: 0xf4c38d },
  'slate-violet': { main: 0xa78bfa, hi: 0xc4b5fd },
  'sage-pine': { main: 0x72c89e, hi: 0xa7e3c5 },
  'nord-cyan': { main: 0x7fd1f2, hi: 0xb3e5fa },
};

interface SavedGraphSettings {
  activeCategory?: string;
  showTags?: boolean;
  showOrphans?: boolean;
  hideUnresolved?: boolean;
  showLabels?: boolean;
  showMetaNodes?: boolean;
  showSynapseWeights?: boolean;
  centerStrength?: number;
  repelStrength?: number;
  linkStrength?: number;
  linkDistance?: number;
  clusterStrength?: number;
  physicsOpen?: boolean;
  maxNodes?: number;
  recentDays?: number;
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
    if (typeof o.showSynapseWeights === 'boolean') out.showSynapseWeights = o.showSynapseWeights;
    if (typeof o.centerStrength === 'number' && Number.isFinite(o.centerStrength)) out.centerStrength = o.centerStrength;
    if (typeof o.repelStrength === 'number' && Number.isFinite(o.repelStrength)) out.repelStrength = o.repelStrength;
    if (typeof o.linkStrength === 'number' && Number.isFinite(o.linkStrength)) out.linkStrength = o.linkStrength;
    if (typeof o.linkDistance === 'number' && Number.isFinite(o.linkDistance)) out.linkDistance = o.linkDistance;
    if (typeof o.clusterStrength === 'number' && Number.isFinite(o.clusterStrength)) out.clusterStrength = o.clusterStrength;
    if (typeof o.physicsOpen === 'boolean') out.physicsOpen = o.physicsOpen;
    if (typeof o.maxNodes === 'number' && Number.isFinite(o.maxNodes) && o.maxNodes >= 0) out.maxNodes = Math.floor(o.maxNodes);
    if (typeof o.recentDays === 'number' && Number.isFinite(o.recentDays) && o.recentDays >= 0) out.recentDays = Math.floor(o.recentDays);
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
    theme,
    inspectedNotePath,
    openFile,
    graphHighlightPaths,
    setGraphHighlightPaths,
    graphVersion,
    notify,
  } = useWorkspaceCore();

  const activeNotePath = inspectedNotePath;

  const wrapRef = useRef<HTMLDivElement | null>(null);
  const labelsCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const tooltipRef = useRef<HTMLDivElement | null>(null);

  const initialSettings = useMemo(() => loadSavedGraphSettings(), []);
  const [rawData, setRawData] = useState<Graph3DData | null>(null);
  const [loading, setLoading] = useState(true);
  const [hudCollapsed, setHudCollapsed] = useState(false);
  const [hudAutoChecked, setHudAutoChecked] = useState(false);
  const [physicsOpen, setPhysicsOpen] = useState(initialSettings.physicsOpen ?? false);
  const [viewPreset, setViewPreset] = useState<'top' | '3d'>('3d');
  const [maxNodes, setMaxNodes] = useState<number>(initialSettings.maxNodes ?? 400);
  const [recentDays, setRecentDays] = useState<number>(initialSettings.recentDays ?? 0);

  // Filters (persisted to localStorage; default showMetaNodes=false for pure knowledge links)
  const [search, setSearch] = useState('');
  const [activeCategory, setActiveCategory] = useState(initialSettings.activeCategory ?? '전체');
  const [showTags, setShowTags] = useState(initialSettings.showTags ?? false);
  const [showOrphans, setShowOrphans] = useState(initialSettings.showOrphans ?? config?.graph.showOrphans ?? true);
  const [hideUnresolved, setHideUnresolved] = useState(initialSettings.hideUnresolved ?? config?.graph.hideUnresolved ?? true);
  const [showLabels, setShowLabels] = useState(initialSettings.showLabels ?? false);
  const [showMetaNodes, setShowMetaNodes] = useState(initialSettings.showMetaNodes ?? false);
  const [showSynapseWeights, setShowSynapseWeights] = useState(initialSettings.showSynapseWeights ?? true);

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
        showSynapseWeights,
        centerStrength,
        repelStrength,
        linkStrength,
        linkDistance,
        clusterStrength,
        physicsOpen,
        maxNodes,
        recentDays,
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
    showSynapseWeights,
    centerStrength,
    repelStrength,
    linkStrength,
    linkDistance,
    clusterStrength,
    physicsOpen,
    maxNodes,
    recentDays,
  ]);

  // Timeline
  const [showAllDates, setShowAllDates] = useState(true);
  const [dateIdx, setDateIdx] = useState(0);
  const [playing, setPlaying] = useState(false);

  // Selected drawer
  const [selectedDocId, setSelectedDocId] = useState<string | null>(null);
  const [selectedVer, setSelectedVer] = useState<GraphVersionNode | null>(null);
  const [selectedPreview, setSelectedPreview] = useState<string | null>(null);

  useEffect(() => {
    if (!selectedDocId) {
      setSelectedPreview(null);
      return;
    }
    let alive = true;
    setSelectedPreview(null);
    api
      .readNote(selectedDocId, { preview: true })
      .then((d) => {
        if (alive) setSelectedPreview(d.body.slice(0, 2200));
      })
      .catch(() => {
        if (alive) setSelectedPreview(null);
      });
    return () => {
      alive = false;
    };
  }, [selectedDocId]);

  const wakeRenderRef = useRef<(() => void) | null>(null);
  const dirtyRef = useRef({ style: true, positions: true, labels: true });
  const pushPhysicsRef = useRef<((params: WorkerPhysicsParams, filters: WorkerFilterFlags) => void) | null>(null);
  const posXZRef = useRef<Float32Array | null>(null);
  const bodyIdxByIdRef = useRef<Map<string, number>>(new Map());

  // Camera flight target ref (pure camera viewpoint animation, never a mode switch)
  const camAnimRef = useRef<{
    active: boolean;
    targetPos: THREE.Vector3;
    targetLook: THREE.Vector3;
  }>({ active: false, targetPos: new THREE.Vector3(), targetLook: new THREE.Vector3() });

  // Refs read inside RAF loop without re-creating Three.js scene
  const highlightSet = useMemo(() => new Set(graphHighlightPaths), [graphHighlightPaths]);
  const stateRef = useRef({
    search: '',
    activeCategory: '전체',
    showTags: false,
    showOrphans: true,
    hideUnresolved: true,
    showLabels: false,
    showMetaNodes: false,
    showSynapseWeights: true,
    showAllDates: true,
    dateIdx: 0,
    selectedDocId: null as string | null,
    activeNotePath: null as string | null,
    highlightSet: new Set<string>(),
    playing: false,
    palette: 'terra-amber',
    theme: 'dark' as 'dark' | 'light',
  });

  stateRef.current.search = search.trim().toLowerCase();
  stateRef.current.activeCategory = activeCategory;
  stateRef.current.showTags = showTags;
  stateRef.current.showOrphans = showOrphans;
  stateRef.current.hideUnresolved = hideUnresolved;
  stateRef.current.showLabels = showLabels;
  stateRef.current.showMetaNodes = showMetaNodes;
  stateRef.current.showSynapseWeights = showSynapseWeights;
  stateRef.current.showAllDates = showAllDates;
  stateRef.current.dateIdx = dateIdx;
  stateRef.current.selectedDocId = selectedDocId;
  stateRef.current.activeNotePath = activeNotePath;
  stateRef.current.highlightSet = highlightSet;
  stateRef.current.playing = playing;
  stateRef.current.palette = palette;
  stateRef.current.theme = theme;

  const physicsRef = useRef<WorkerPhysicsParams>({
    centerStrength,
    repelStrength,
    linkStrength,
    linkDistance,
    clusterStrength,
  });
  physicsRef.current = { centerStrength, repelStrength, linkStrength, linkDistance, clusterStrength };

  useEffect(() => {
    dirtyRef.current.style = true;
    dirtyRef.current.labels = true;
    wakeRenderRef.current?.();
  }, [
    search,
    activeCategory,
    showTags,
    showOrphans,
    hideUnresolved,
    showLabels,
    showMetaNodes,
    showSynapseWeights,
    showAllDates,
    dateIdx,
    selectedDocId,
    activeNotePath,
    highlightSet,
    playing,
    palette,
    theme,
  ]);

  const loadGraph = async (rebuild = false) => {
    setLoading(true);
    try {
      const g = await api.graph3d(rebuild);
      setRawData(g);
      setDateIdx(Math.max(0, g.unique_dates.length - 1));
    } catch (err) {
      notify(`3D 그래프 로드 실패: ${String(err)}`, 'error');
    } finally {
      setLoading(false);
    }
  };

  // Large-vault performance guard: filter by recentDays and cap docs by maxNodes without rebuilding on node clicks
  const data = useMemo<Graph3DData | null>(() => {
    if (!rawData) return null;
    let docs = rawData.docs;
    if (recentDays > 0) {
      const cutoff = new Date(Date.now() - recentDays * 86400 * 1000).toISOString().slice(0, 10);
      docs = docs.filter((d) => (d.latest_date || '') >= cutoff || d.doc_id === stateRef.current.activeNotePath);
    }
    const capped = maxNodes > 0 && docs.length > maxNodes;
    if (capped) {
      const prioritySet = new Set<string>(stateRef.current.highlightSet);
      if (stateRef.current.activeNotePath) prioritySet.add(stateRef.current.activeNotePath);
      if (stateRef.current.selectedDocId) prioritySet.add(stateRef.current.selectedDocId);
      docs = [...docs]
        .sort((a, b) => {
          const ap = prioritySet.has(a.doc_id) ? 1 : 0;
          const bp = prioritySet.has(b.doc_id) ? 1 : 0;
          if (ap !== bp) return bp - ap;
          if (a.degree !== b.degree) return b.degree - a.degree;
          return (b.latest_date || '').localeCompare(a.latest_date || '');
        })
        .slice(0, maxNodes);
    }
    if (!capped && recentDays === 0) return rawData;
    const allowedIds = new Set(docs.map((d) => d.doc_id));
    const versionNodes = rawData.version_nodes.filter((v) => allowedIds.has(v.doc_id));
    const allowedVerIds = new Set(versionNodes.map((v) => v.id));
    const threadEdges = rawData.thread_edges.filter((e) => allowedIds.has(e.doc_id) && allowedVerIds.has(e.source) && allowedVerIds.has(e.target));
    const docLinks = rawData.doc_links.filter((e) => allowedIds.has(e.source_doc) && allowedIds.has(e.target_doc));
    const tagLinks = rawData.tag_links.filter((e) => allowedIds.has(e.source_doc));
    const usedTags = new Set(tagLinks.map((e) => e.target_tag));
    const tagNodes = rawData.tag_nodes.filter((t) => usedTags.has(t.id));
    const unresolvedLinks = rawData.unresolved_links.filter((e) => allowedIds.has(e.source_doc));
    const usedUnres = new Set(unresolvedLinks.map((e) => e.target_unresolved));
    const unresolvedNodes = rawData.unresolved_nodes.filter((u) => usedUnres.has(u.id));
    const dateSet = new Set(docs.map((d) => d.latest_date).filter(Boolean));
    const uniqueDates = rawData.unique_dates.filter((dt) => dateSet.has(dt));
    return {
      ...rawData,
      docs,
      version_nodes: versionNodes,
      thread_edges: threadEdges,
      doc_links: docLinks,
      tag_nodes: tagNodes,
      tag_links: tagLinks,
      unresolved_nodes: unresolvedNodes,
      unresolved_links: unresolvedLinks,
      unique_dates: uniqueDates.length > 0 ? uniqueDates : rawData.unique_dates,
    };
  }, [rawData, maxNodes, recentDays]);

  const totalRawDocs = rawData?.docs.length ?? 0;
  const visibleDocsCount = data?.docs.length ?? 0;
  const isGraphCapped = rawData !== null && visibleDocsCount < totalRawDocs;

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

  // Forward physics parameters & visibility toggles to worker/fallback without destroying simulation
  useEffect(() => {
    pushPhysicsRef.current?.(
      { centerStrength, repelStrength, linkStrength, linkDistance, clusterStrength },
      { showTags, hideUnresolved, showMetaNodes }
    );
    dirtyRef.current.style = true;
    dirtyRef.current.positions = true;
    dirtyRef.current.labels = true;
    wakeRenderRef.current?.();
  }, [centerStrength, repelStrength, linkStrength, linkDistance, clusterStrength, showTags, hideUnresolved, showMetaNodes, data]);

  // Auto-collapse HUD on narrow split panes once on mount so the graph is unobstructed
  useEffect(() => {
    if (hudAutoChecked || !wrapRef.current) return;
    if (wrapRef.current.clientWidth > 0) {
      if (wrapRef.current.clientWidth < 560) setHudCollapsed(true);
      setHudAutoChecked(true);
    }
  }, [data, hudAutoChecked]);

  // Main unified Three.js + GLSL shaders + Web Worker + 2D Canvas labels lifecycle
  useEffect(() => {
    if (!data || !wrapRef.current || !labelsCanvasRef.current) return;
    const wrap = wrapRef.current;
    const labelsCanvas = labelsCanvasRef.current;
    const labelCtx = labelsCanvas.getContext('2d');

    const width = wrap.clientWidth || 800;
    const height = wrap.clientHeight || 600;
    const aspect = width / Math.max(1, height);
    const aspectScale = aspect < 0.9 ? Math.min(1.85, 0.95 / Math.max(0.45, aspect)) : 1;

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(42, aspect, 0.2, 1400);
    camera.position.set(16 * aspectScale, 42 * aspectScale, 44 * aspectScale);

    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: 'high-performance' });
    const applyClearColor = () => {
      const bgVar = getComputedStyle(document.documentElement).getPropertyValue('--bg-abyss').trim() || '#141416';
      renderer.setClearColor(new THREE.Color(bgVar), 1);
    };
    applyClearColor();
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

    controls.addEventListener('start', () => {
      camAnimRef.current.active = false;
    });

    // Subtle ground reference grid at y=0
    const polarGrid = new THREE.PolarGridHelper(24, 8, 3, 48, 0x32323a, 0x26262e);
    polarGrid.position.y = -0.05;
    scene.add(polarGrid);

    // ---- Pre-indexed flat typed arrays (zero per-frame Map/Set GC churn) ----
    const numDocs = data.docs.length;
    const numTags = data.tag_nodes.length;
    const numGhosts = data.unresolved_nodes.length;
    const totalBodies = numDocs + numTags + numGhosts;

    const docIdxById = new Map<string, number>();
    const bodyIdxById = new Map<string, number>();
    const docBaseColors = new Array<THREE.Color>(numDocs);
    const docBaseScales = new Float32Array(numDocs);
    const docTitleLow = new Array<string>(numDocs);
    const docStemLow = new Array<string>(numDocs);
    const docTagsLow = new Array<string[]>(numDocs);
    const docLabelTexts = new Array<string>(numDocs);
    const docNeighborsIdx: number[][] = Array.from({ length: numDocs }, () => []);

    const workerBodies: WorkerBodyInit[] = new Array(totalBodies);
    const posXZ = new Float32Array(totalBodies * 2);
    const metaBodyFlags = new Uint8Array(totalBodies);

    for (let i = 0; i < numDocs; i++) {
      const d = data.docs[i];
      docIdxById.set(d.doc_id, i);
      bodyIdxById.set(d.doc_id, i);
      docBaseColors[i] = new THREE.Color(d.color);
      // Obsidian-style power-law hub scaling: 0 links -> 0.24, 5 -> 0.56, 20 -> 0.95, 50+ -> 1.42
      docBaseScales[i] = Math.min(1.42, 0.24 + Math.pow(Math.max(0, d.degree), 0.58) * 0.125);
      docTitleLow[i] = d.title.toLowerCase();
      docStemLow[i] = d.stem.toLowerCase();
      docTagsLow[i] = d.tags.map((t) => t.toLowerCase());
      docLabelTexts[i] = d.stem.length > 22 ? d.stem.slice(0, 22) + '…' : d.stem;
      posXZ[i * 2] = d.initial_x;
      posXZ[i * 2 + 1] = d.initial_z;
      metaBodyFlags[i] = d.is_meta ? 1 : 0;
      workerBodies[i] = {
        kind: 'doc',
        isMeta: Boolean(d.is_meta),
        x: d.initial_x,
        y: d.initial_z,
        radius: docBaseScales[i],
        cat_cx: d.cat_cx,
        cat_cz: d.cat_cz,
      };
    }

    const tagBaseScales = new Float32Array(numTags);
    for (let i = 0; i < numTags; i++) {
      const t = data.tag_nodes[i];
      const bi = numDocs + i;
      bodyIdxById.set(t.id, bi);
      tagBaseScales[i] = Math.min(1.6, 0.85 + Math.sqrt(t.count) * 0.14) * 0.32;
      const rx = (Math.random() - 0.5) * 18;
      const rz = (Math.random() - 0.5) * 18;
      posXZ[bi * 2] = rx;
      posXZ[bi * 2 + 1] = rz;
      workerBodies[bi] = { kind: 'tag', x: rx, y: rz };
    }

    for (let i = 0; i < numGhosts; i++) {
      const u = data.unresolved_nodes[i];
      const bi = numDocs + numTags + i;
      bodyIdxById.set(u.id, bi);
      const rx = (Math.random() - 0.5) * 20;
      const rz = (Math.random() - 0.5) * 20;
      posXZ[bi * 2] = rx;
      posXZ[bi * 2 + 1] = rz;
      workerBodies[bi] = { kind: 'unresolved', x: rx, y: rz };
    }

    posXZRef.current = posXZ;
    bodyIdxByIdRef.current = bodyIdxById;

    // Pre-index version entries
    const verEntries: { vn: GraphVersionNode; docIdx: number; doc: GraphDoc }[] = [];
    const verIdxById = new Map<string, number>();
    const versionsByDocIdx: number[][] = Array.from({ length: numDocs }, () => []);
    for (let i = 0; i < data.version_nodes.length; i++) {
      const vn = data.version_nodes[i];
      const docIdx = docIdxById.get(vn.doc_id);
      if (docIdx === undefined) continue;
      const vi = verEntries.length;
      verIdxById.set(vn.id, vi);
      verEntries.push({ vn, docIdx, doc: data.docs[docIdx] });
      versionsByDocIdx[docIdx].push(vi);
    }
    const numVersions = verEntries.length;

    // Pre-index edges for worker + O(1) GPU attribute updates
    const workerLinks: WorkerLinkInit[] = [];
    const docLinkSrcIdx: number[] = [];
    const docLinkDstIdx: number[] = [];
    const docLinkWeightsList: number[] = [];
    for (let i = 0; i < data.doc_links.length; i++) {
      const dl = data.doc_links[i];
      const si = docIdxById.get(dl.source_doc);
      const di = docIdxById.get(dl.target_doc);
      if (si === undefined || di === undefined) continue;
      const w = typeof dl.weight === 'number' && Number.isFinite(dl.weight) ? Math.min(1, Math.max(0.15, dl.weight)) : 0.35;
      docLinkSrcIdx.push(si);
      docLinkDstIdx.push(di);
      docLinkWeightsList.push(w);
      docNeighborsIdx[si].push(di);
      docNeighborsIdx[di].push(si);
      workerLinks.push({
        sourceIdx: si,
        targetIdx: di,
        weight: w,
        kind: 'doc',
        touchesMeta: metaBodyFlags[si] === 1 || metaBodyFlags[di] === 1,
      });
    }
    const numDocLinks = docLinkSrcIdx.length;
    const docLinkWeights = new Float32Array(docLinkWeightsList);
    let edgeWeightMin = 1.0;
    let edgeWeightMax = 0.0;
    for (let i = 0; i < numDocLinks; i++) {
      const w = docLinkWeights[i];
      if (w < edgeWeightMin) edgeWeightMin = w;
      if (w > edgeWeightMax) edgeWeightMax = w;
    }
    const hasWeightSpread = numDocLinks > 1 && edgeWeightMax - edgeWeightMin >= 0.04;
    const edgeWeightSpan = hasWeightSpread ? edgeWeightMax - edgeWeightMin : 0.85;
    if (!hasWeightSpread) {
      edgeWeightMin = 0.15;
    }

    const tagLinkSrcDocIdx: number[] = [];
    const tagLinkTagBodyIdx: number[] = [];
    for (let i = 0; i < data.tag_links.length; i++) {
      const tl = data.tag_links[i];
      const si = docIdxById.get(tl.source_doc);
      const ti = bodyIdxById.get(tl.target_tag);
      if (si === undefined || ti === undefined) continue;
      tagLinkSrcDocIdx.push(si);
      tagLinkTagBodyIdx.push(ti);
      workerLinks.push({
        sourceIdx: si,
        targetIdx: ti,
        weight: 0.2,
        kind: 'tag',
        touchesMeta: metaBodyFlags[si] === 1,
      });
    }
    const numTagLinks = tagLinkSrcDocIdx.length;

    const ghostLinkSrcDocIdx: number[] = [];
    const ghostLinkBodyIdx: number[] = [];
    for (let i = 0; i < data.unresolved_links.length; i++) {
      const ul = data.unresolved_links[i];
      const si = docIdxById.get(ul.source_doc);
      const ui = bodyIdxById.get(ul.target_unresolved);
      if (si === undefined || ui === undefined) continue;
      ghostLinkSrcDocIdx.push(si);
      ghostLinkBodyIdx.push(ui);
      workerLinks.push({
        sourceIdx: si,
        targetIdx: ui,
        weight: 0.25,
        kind: 'unresolved',
        touchesMeta: metaBodyFlags[si] === 1,
      });
    }
    const numGhostLinks = ghostLinkSrcDocIdx.length;

    const threadDocIdx: number[] = [];
    const threadSrcY: number[] = [];
    const threadDstY: number[] = [];
    const threadDstVerIdx: number[] = [];
    for (let i = 0; i < data.thread_edges.length; i++) {
      const te = data.thread_edges[i];
      const di = docIdxById.get(te.doc_id);
      const svi = verIdxById.get(te.source);
      const dvi = verIdxById.get(te.target);
      if (di === undefined || svi === undefined || dvi === undefined) continue;
      threadDocIdx.push(di);
      threadSrcY.push(verEntries[svi].vn.y);
      threadDstY.push(verEntries[dvi].vn.y);
      threadDstVerIdx.push(dvi);
    }
    const numThreads = threadDocIdx.length;

    // Reusable per-doc state arrays (zero allocation per frame)
    const activeHeadVerIdx = new Int32Array(numDocs);
    const activeHeadY = new Float32Array(numDocs);
    const visibleDocFlags = new Uint8Array(numDocs);
    const matchDocFlags = new Uint8Array(numDocs);
    const isNeighborFlags = new Uint8Array(numDocs);
    activeHeadVerIdx.fill(-1);

    // ---- Custom GLSL GPU Impostors & Arcs (1 draw call each!) ----
    const initialDepthBlend = THREE.MathUtils.smoothstep(controls.getPolarAngle(), 0.14, 0.44);
    const docImpostor = createImpostorNodesMesh(numVersions, 'sphere', initialDepthBlend, 1.0);
    const tagImpostor = createImpostorNodesMesh(numTags, 'diamond', initialDepthBlend, 1.0);
    const ghostImpostor = createImpostorNodesMesh(numGhosts, 'ring', initialDepthBlend, 0.78);
    docImpostor.mesh.renderOrder = 2;
    tagImpostor.mesh.renderOrder = 3;
    ghostImpostor.mesh.renderOrder = 3;
    scene.add(docImpostor.mesh);
    scene.add(tagImpostor.mesh);
    scene.add(ghostImpostor.mesh);

    // Initialize fixed tag/ghost colors & scales once
    for (let i = 0; i < numTags; i++) {
      tagImpostor.scaleArr[i] = tagBaseScales[i];
      tagImpostor.colorArr[i * 3] = 0x34 / 255;
      tagImpostor.colorArr[i * 3 + 1] = 0xd3 / 255;
      tagImpostor.colorArr[i * 3 + 2] = 0x99 / 255;
    }
    tagImpostor.scaleAttr.needsUpdate = true;
    tagImpostor.colorAttr.needsUpdate = true;

    for (let i = 0; i < numGhosts; i++) {
      ghostImpostor.scaleArr[i] = 0.24;
      ghostImpostor.colorArr[i * 3] = 0x8a / 255;
      ghostImpostor.colorArr[i * 3 + 1] = 0x8a / 255;
      ghostImpostor.colorArr[i * 3 + 2] = 0x94 / 255;
    }
    ghostImpostor.scaleAttr.needsUpdate = true;
    ghostImpostor.colorAttr.needsUpdate = true;

    const initDpr = renderer.getPixelRatio();
    const docArcs = createGpuBezierArcs(numDocLinks, 12, initialDepthBlend);
    docArcs.material.uniforms.uPixelRatio.value = initDpr;
    docArcs.material.uniforms.uResolution.value.set(width * initDpr, height * initDpr);
    docArcs.lines.renderOrder = 1;
    scene.add(docArcs.lines);

    const threadLines = createGpuThreadLines(numThreads, 0x71717a, 0.60, initialDepthBlend, true);
    const tagLinkLines = createGpuThreadLines(numTagLinks, 0x34d399, 0.32, initialDepthBlend, false);
    const ghostLinkLines = createGpuThreadLines(numGhostLinks, 0x52525b, 0.42, initialDepthBlend, false);
    threadLines.lines.renderOrder = 1;
    tagLinkLines.lines.renderOrder = 1;
    ghostLinkLines.lines.renderOrder = 1;
    scene.add(threadLines.lines);
    scene.add(tagLinkLines.lines);
    scene.add(ghostLinkLines.lines);

    // Time ruler line + ticks (GPU depth-scaled, zero CPU work on camera tilt!)
    const RULER_X = -22;
    const rulerLines = createGpuThreadLines(1 + data.ticks.length, 0x62626d, 0.65, initialDepthBlend, true);
    rulerLines.posArr[0] = RULER_X; rulerLines.posArr[1] = -21; rulerLines.posArr[2] = 0;
    rulerLines.posArr[3] = RULER_X; rulerLines.posArr[4] = 21; rulerLines.posArr[5] = 0;
    for (let i = 0; i < data.ticks.length; i++) {
      const off = (i + 1) * 6;
      const ty = data.ticks[i].y;
      rulerLines.posArr[off] = RULER_X - 0.8; rulerLines.posArr[off + 1] = ty; rulerLines.posArr[off + 2] = 0;
      rulerLines.posArr[off + 3] = RULER_X + 0.8; rulerLines.posArr[off + 4] = ty; rulerLines.posArr[off + 5] = 0;
    }
    rulerLines.posAttr.needsUpdate = true;
    scene.add(rulerLines.lines);

    // Selection & Active Editor Rings
    const initAccent = ACCENT_HEX_MAP[stateRef.current.palette] ?? ACCENT_HEX_MAP['terra-amber'];
    const selRingMat = new THREE.MeshBasicMaterial({
      color: initAccent.main,
      side: THREE.DoubleSide,
      transparent: true,
      opacity: 0.95,
    });
    const selRing = new THREE.Mesh(new THREE.RingGeometry(0.62, 0.8, 32), selRingMat);
    selRing.rotation.x = -Math.PI / 2;
    selRing.visible = false;
    selRing.renderOrder = 4;
    scene.add(selRing);

    const activeRing = new THREE.Mesh(
      new THREE.RingGeometry(0.76, 0.92, 32),
      new THREE.MeshBasicMaterial({ color: 0x22d3ee, side: THREE.DoubleSide, transparent: true, opacity: 0.9 })
    );
    activeRing.rotation.x = -Math.PI / 2;
    activeRing.visible = false;
    activeRing.renderOrder = 4;
    scene.add(activeRing);

    // Pre-allocated colors (re-assigned when palette changes)
    const colMain = new THREE.Color(initAccent.main);
    const colHi = new THREE.Color(initAccent.hi);
    const colDim = new THREE.Color(0x27272a);
    const colMutedEdge = new THREE.Color(0x6c6e7e);
    const colWhite = new THREE.Color(0xffffff);
    const colActive = new THREE.Color(0x22d3ee);
    const colTemp = new THREE.Color();

    // ---- Physics Engine: Web Worker (primary) with synchronous d3-force fallback ----
    let worker: Worker | null = null;
    let fallbackSim: d3Force.Simulation<FallbackPhysicsBody, d3Force.SimulationLinkDatum<FallbackPhysicsBody>> | null = null;
    let fallbackBodies: FallbackPhysicsBody[] = [];
    let workerAlpha = 0.9;
    let draggingBodyIdx = -1;
    let disposed = false;

    const applyFallbackForces = (params: WorkerPhysicsParams, filters: WorkerFilterFlags) => {
      if (!fallbackSim) return;
      const basePull = Math.max(0.06, params.centerStrength * 0.16);
      const linkF = fallbackSim.force('link') as d3Force.ForceLink<FallbackPhysicsBody, d3Force.SimulationLinkDatum<FallbackPhysicsBody>> | undefined;
      const baseDist = Math.max(2.2, params.linkDistance * 0.022);
      linkF?.distance((l) => {
        const edge = l as unknown as { weight: number; kind: string };
        if (edge.kind === 'doc') {
          const w = Math.min(1, Math.max(0.15, edge.weight));
          return baseDist * (1.35 - 0.65 * w);
        }
        return baseDist;
      }).strength((l) => {
        const edge = l as unknown as { weight: number; kind: string; touchesMeta: boolean };
        if (edge.touchesMeta && !filters.showMetaNodes) return 0;
        if (edge.kind === 'tag' && !filters.showTags) return 0;
        if (edge.kind === 'unresolved' && filters.hideUnresolved) return 0;
        if (edge.kind === 'doc') {
          const w = Math.min(1, Math.max(0.15, edge.weight));
          return params.linkStrength * (0.22 + 0.65 * w);
        }
        return params.linkStrength * 0.45 * edge.weight;
      });
      const charge = fallbackSim.force('charge') as d3Force.ForceManyBody<FallbackPhysicsBody> | undefined;
      charge?.strength((d) => {
        if (d.kind === 'doc') return d.isMeta && !filters.showMetaNodes ? 0 : -params.repelStrength * 0.85;
        if (d.kind === 'tag') return filters.showTags ? -params.repelStrength * 0.35 : 0;
        return !filters.hideUnresolved ? -params.repelStrength * 0.25 : 0;
      });
      const pull = (d: FallbackPhysicsBody) => {
        if (d.kind === 'doc') {
          if (d.isMeta && !filters.showMetaNodes) return 0;
          return params.clusterStrength > 0.005 ? Math.max(basePull * 0.6, params.clusterStrength) : basePull;
        }
        if (d.kind === 'tag') return filters.showTags ? basePull : 0;
        return !filters.hideUnresolved ? basePull : 0;
      };
      (fallbackSim.force('x') as d3Force.ForceX<FallbackPhysicsBody> | undefined)?.strength(pull);
      (fallbackSim.force('y') as d3Force.ForceY<FallbackPhysicsBody> | undefined)?.strength(pull);
    };

    const initPhysics = () => {
      const initParams = physicsRef.current;
      const initFilters: WorkerFilterFlags = {
        showTags: stateRef.current.showTags,
        hideUnresolved: stateRef.current.hideUnresolved,
        showMetaNodes: stateRef.current.showMetaNodes,
      };
      try {
        if (typeof Worker !== 'undefined') {
          worker = new Worker(new URL('./graphPhysics.worker.ts', import.meta.url), { type: 'module' });
          worker.onmessage = (ev: MessageEvent<PhysicsWorkerOutMsg>) => {
            if (disposed || ev.data?.type !== 'positions') return;
            const incoming = ev.data.positions;
            const len = Math.min(incoming.length, posXZ.length);
            for (let i = 0; i < len; i++) {
              // Keep cursor-dragged node pinned directly on main thread for zero-latency tracking
              if (draggingBodyIdx >= 0 && (i === draggingBodyIdx * 2 || i === draggingBodyIdx * 2 + 1)) {
                continue;
              }
              posXZ[i] = incoming[i];
            }
            workerAlpha = ev.data.alpha;
            dirtyRef.current.positions = true;
            dirtyRef.current.labels = true;
            wakeRender();
          };
          worker.onerror = () => {
            worker?.terminate();
            worker = null;
          };
          const initMsg: PhysicsWorkerInMsg = {
            type: 'init',
            bodies: workerBodies,
            links: workerLinks,
            params: initParams,
            filters: initFilters,
          };
          worker.postMessage(initMsg);
          return;
        }
      } catch {
        worker = null;
      }

      // Synchronous main-thread fallback (used only in non-Worker environments)
      fallbackBodies = workerBodies.map((b, i) => ({
        index: i,
        kind: b.kind,
        isMeta: Boolean(b.isMeta),
        x: b.x,
        y: b.y,
        radius: b.radius,
        cat_cx: b.cat_cx,
        cat_cz: b.cat_cz,
      }));
      const fbLinks = workerLinks.map((l) => ({
        source: l.sourceIdx,
        target: l.targetIdx,
        weight: l.weight,
        kind: l.kind,
        touchesMeta: l.touchesMeta,
      }));
      fallbackSim = d3Force
        .forceSimulation<FallbackPhysicsBody>(fallbackBodies)
        .force('link', d3Force.forceLink(fbLinks as d3Force.SimulationLinkDatum<FallbackPhysicsBody>[]).id((d) => (d as FallbackPhysicsBody).index))
        .force('charge', d3Force.forceManyBody<FallbackPhysicsBody>())
        .force('x', d3Force.forceX<FallbackPhysicsBody>((d) => (d.kind === 'doc' && d.cat_cx !== undefined ? d.cat_cx * 0.55 : 0)))
        .force('y', d3Force.forceY<FallbackPhysicsBody>((d) => (d.kind === 'doc' && d.cat_cz !== undefined ? d.cat_cz * 0.55 : 0)))
        .force(
          'collide',
          d3Force.forceCollide<FallbackPhysicsBody>((d) =>
            d.kind === 'doc' ? Math.max(0.62, (d.radius ?? 0.36) * 1.48) : 0.38
          )
        )
        .velocityDecay(0.34)
        .alpha(0.9);
      applyFallbackForces(initParams, initFilters);
      fallbackSim.on('tick', () => {
        for (let i = 0; i < fallbackBodies.length; i++) {
          posXZ[i * 2] = fallbackBodies[i].x;
          posXZ[i * 2 + 1] = fallbackBodies[i].y;
        }
        workerAlpha = fallbackSim?.alpha() ?? 0;
        dirtyRef.current.positions = true;
        dirtyRef.current.labels = true;
        wakeRender();
      });
    };

    pushPhysicsRef.current = (params: WorkerPhysicsParams, filters: WorkerFilterFlags) => {
      if (worker) {
        const msg: PhysicsWorkerInMsg = { type: 'updatePhysics', params, filters, restartAlpha: 0.38 };
        worker.postMessage(msg);
      } else if (fallbackSim) {
        applyFallbackForces(params, filters);
        fallbackSim.alpha(0.38).restart();
      }
    };

    // ---- Analytical Ray-Sphere Picking (zero triangle intersections!) ----
    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();
    const dragPlane = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0);
    const hitPoint = new THREE.Vector3();
    let currentDepthBlend = initialDepthBlend;

    const pickLayers: PickLayer[] = [
      { kind: 'doc', count: numVersions, posArr: docImpostor.posArr, scaleArr: docImpostor.scaleArr, visible: true, hitScaleMultiplier: 1.22 },
      { kind: 'tag', count: numTags, posArr: tagImpostor.posArr, scaleArr: tagImpostor.scaleArr, visible: false, hitScaleMultiplier: 1.6 },
      { kind: 'unresolved', count: numGhosts, posArr: ghostImpostor.posArr, scaleArr: ghostImpostor.scaleArr, visible: false, hitScaleMultiplier: 1.6 },
    ];

    let pointerDownPos = { x: 0, y: 0 };
    let movedDuringDrag = false;
    let hoveredDocId: string | null = null;
    let hoverRaf = 0;
    let pendingHoverEv: PointerEvent | null = null;

    const toNdc = (ev: PointerEvent | MouseEvent) => {
      const rect = renderer.domElement.getBoundingClientRect();
      pointer.x = ((ev.clientX - rect.left) / rect.width) * 2 - 1;
      pointer.y = -((ev.clientY - rect.top) / rect.height) * 2 + 1;
      return { rx: ev.clientX - rect.left, ry: ev.clientY - rect.top };
    };

    const pickNode = () => {
      pickLayers[1].visible = stateRef.current.showTags;
      pickLayers[2].visible = !stateRef.current.hideUnresolved;
      raycaster.setFromCamera(pointer, camera);
      return pickGraphNode(raycaster.ray, currentDepthBlend, pickLayers);
    };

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

    const onDragMove = (ev: PointerEvent) => {
      if (draggingBodyIdx < 0) return;
      toNdc(ev);
      if (Math.hypot(ev.clientX - pointerDownPos.x, ev.clientY - pointerDownPos.y) > 4) {
        movedDuringDrag = true;
      }
      raycaster.setFromCamera(pointer, camera);
      if (raycaster.ray.intersectPlane(dragPlane, hitPoint)) {
        posXZ[draggingBodyIdx * 2] = hitPoint.x;
        posXZ[draggingBodyIdx * 2 + 1] = hitPoint.z;
        if (worker) {
          worker.postMessage({ type: 'dragMove', idx: draggingBodyIdx, x: hitPoint.x, y: hitPoint.z } satisfies PhysicsWorkerInMsg);
        } else if (fallbackBodies[draggingBodyIdx]) {
          fallbackBodies[draggingBodyIdx].fx = hitPoint.x;
          fallbackBodies[draggingBodyIdx].fy = hitPoint.z;
        }
        dirtyRef.current.positions = true;
        dirtyRef.current.labels = true;
      }
      if (tooltipRef.current) tooltipRef.current.style.display = 'none';
      wakeRender();
    };

    const processHover = () => {
      hoverRaf = 0;
      const ev = pendingHoverEv;
      pendingHoverEv = null;
      if (!ev || draggingBodyIdx >= 0) return;
      const { rx, ry } = toNdc(ev);
      const hit = pickNode();
      const prevHovered = hoveredDocId;
      if (hit && hit.kind === 'doc') {
        const entry = verEntries[hit.index];
        hoveredDocId = entry.doc.doc_id;
        renderer.domElement.style.cursor = 'pointer';
        if (tooltipRef.current) {
          tooltipRef.current.style.display = 'block';
          tooltipRef.current.style.left = `${Math.min(wrap.clientWidth - 270, rx + 14)}px`;
          tooltipRef.current.style.top = `${Math.max(10, ry - 12)}px`;
          renderTooltip(tooltipRef.current, entry.doc.title, `${entry.doc.category} · ${entry.vn.date} · 링크 ${entry.doc.degree}개`);
        }
      } else if (hit && hit.kind === 'tag') {
        const te = data.tag_nodes[hit.index];
        hoveredDocId = null;
        renderer.domElement.style.cursor = 'pointer';
        if (tooltipRef.current) {
          tooltipRef.current.style.display = 'block';
          tooltipRef.current.style.left = `${Math.min(wrap.clientWidth - 270, rx + 14)}px`;
          tooltipRef.current.style.top = `${Math.max(10, ry - 12)}px`;
          renderTooltip(tooltipRef.current, te.label, `태그 · 연결된 문서 ${te.count}개 (클릭 시 필터)`, '#6ee7b7');
        }
      } else if (hit && hit.kind === 'unresolved') {
        const ue = data.unresolved_nodes[hit.index];
        hoveredDocId = null;
        renderer.domElement.style.cursor = 'default';
        if (tooltipRef.current) {
          tooltipRef.current.style.display = 'block';
          tooltipRef.current.style.left = `${Math.min(wrap.clientWidth - 270, rx + 14)}px`;
          tooltipRef.current.style.top = `${Math.max(10, ry - 12)}px`;
          renderTooltip(tooltipRef.current, `[[${ue.label}]]`, '아직 생성되지 않은 링크', '#d4d4d8');
        }
      } else {
        hoveredDocId = null;
        renderer.domElement.style.cursor = 'grab';
        if (tooltipRef.current) tooltipRef.current.style.display = 'none';
      }
      if (hoveredDocId !== prevHovered) {
        dirtyRef.current.style = true;
        dirtyRef.current.labels = true;
        wakeRender();
      }
    };

    const onPointerMoveCanvas = (ev: PointerEvent) => {
      if (draggingBodyIdx >= 0) return;
      pendingHoverEv = ev;
      if (!hoverRaf) {
        hoverRaf = requestAnimationFrame(processHover);
      }
    };

    const onPointerUp = (ev: PointerEvent) => {
      window.removeEventListener('pointermove', onDragMove);
      window.removeEventListener('pointerup', onPointerUp);
      if (draggingBodyIdx >= 0) {
        const draggedDocIdx = draggingBodyIdx;
        const draggedId = draggedDocIdx < numDocs ? data.docs[draggedDocIdx].doc_id : null;
        if (worker) {
          worker.postMessage({ type: 'dragEnd', idx: draggingBodyIdx } satisfies PhysicsWorkerInMsg);
        } else if (fallbackBodies[draggingBodyIdx]) {
          fallbackBodies[draggingBodyIdx].fx = null;
          fallbackBodies[draggingBodyIdx].fy = null;
          fallbackSim?.alphaTarget(0);
        }
        draggingBodyIdx = -1;
        controls.enabled = true;

        if (!movedDuringDrag && draggedId) {
          toNdc(ev);
          const hit = pickNode();
          if (hit && hit.kind === 'doc') {
            setSelectedDocId(draggedId);
            setSelectedVer(verEntries[hit.index].vn);
          }
        }
        dirtyRef.current.style = true;
        dirtyRef.current.labels = true;
        wakeRender();
      } else {
        const dist = Math.hypot(ev.clientX - pointerDownPos.x, ev.clientY - pointerDownPos.y);
        if (dist < 4 && ev.button === 0) {
          toNdc(ev);
          const hit = pickNode();
          if (hit && hit.kind === 'tag') {
            setSearch(data.tag_nodes[hit.index].tag);
            setHudCollapsed(false);
          } else {
            setSelectedDocId(null);
            setSelectedVer(null);
          }
          dirtyRef.current.style = true;
          dirtyRef.current.labels = true;
          wakeRender();
        }
      }
    };

    const onPointerDown = (ev: PointerEvent) => {
      if (ev.button !== 0) return;
      toNdc(ev);
      pointerDownPos = { x: ev.clientX, y: ev.clientY };
      movedDuringDrag = false;
      const hit = pickNode();
      if (hit && hit.kind === 'doc') {
        const entry = verEntries[hit.index];
        const bi = entry.docIdx;
        draggingBodyIdx = bi;
        dragPlane.set(new THREE.Vector3(0, 1, 0), -hit.point.y);
        controls.enabled = false;
        const bx = posXZ[bi * 2];
        const bz = posXZ[bi * 2 + 1];
        if (worker) {
          worker.postMessage({ type: 'dragStart', idx: bi, x: bx, y: bz } satisfies PhysicsWorkerInMsg);
        } else if (fallbackBodies[bi]) {
          fallbackBodies[bi].fx = bx;
          fallbackBodies[bi].fy = bz;
          fallbackSim?.alphaTarget(0.28).restart();
        }
      }
      window.addEventListener('pointermove', onDragMove);
      window.addEventListener('pointerup', onPointerUp);
      wakeRender();
    };

    const onDblClick = (ev: MouseEvent) => {
      toNdc(ev);
      const hit = pickNode();
      if (hit && hit.kind === 'doc') {
        openFile(verEntries[hit.index].doc.doc_id);
      }
    };

    let rafId = 0;
    let idleFrames = 0;
    let inAnimate = false;
    let controlsChangedInFrame = false;

    const scheduleFrame = () => {
      if (!rafId && !disposed) {
        rafId = requestAnimationFrame(animate);
      }
    };

    const wakeRender = () => {
      idleFrames = 0;
      if (inAnimate) {
        controlsChangedInFrame = true;
        return;
      }
      scheduleFrame();
    };
    wakeRenderRef.current = wakeRender;

    const onControlsChange = () => {
      dirtyRef.current.labels = true;
      wakeRender();
    };
    controls.addEventListener('change', onControlsChange);
    renderer.domElement.addEventListener('pointerdown', onPointerDown);
    renderer.domElement.addEventListener('pointermove', onPointerMoveCanvas);
    renderer.domElement.addEventListener('dblclick', onDblClick);

    const resizeObs = new ResizeObserver(() => {
      const w = wrap.clientWidth;
      const h = wrap.clientHeight;
      if (w > 0 && h > 0) {
        camera.aspect = w / h;
        camera.updateProjectionMatrix();
        renderer.setSize(w, h);
        const dpr = renderer.getPixelRatio();
        docArcs.material.uniforms.uPixelRatio.value = dpr;
        docArcs.material.uniforms.uResolution.value.set(w * dpr, h * dpr);
        dirtyRef.current.labels = true;
        wakeRender();
      }
    });
    resizeObs.observe(wrap);

    // ---- 3-tier Dirty-Flag Render Pipeline ----
    dirtyRef.current = { style: true, positions: true, labels: true };
    const tmpVec = new THREE.Vector3();
    const tmpWorldPos = new THREE.Vector3();
    const lastCamMatrix = new THREE.Matrix4();
    let lastPreset: 'top' | '3d' = '3d';
    let lastDepthBlend = -1;
    let lastCutoffDate = '';
    let lastHeadBand = false; // tracks depthBlend < 0.05 crossing for non-head versions
    let lastTheme: 'dark' | 'light' = stateRef.current.theme;

    const updateStyleBuffers = (st: typeof stateRef.current, depthBlend: number, cutoffDate: string) => {
      // Live palette & theme update without tearing down WebGL scene
      if (st.theme !== lastTheme) {
        lastTheme = st.theme;
        applyClearColor();
      }
      const accent = ACCENT_HEX_MAP[st.palette] ?? ACCENT_HEX_MAP['terra-amber'];
      colMain.setHex(accent.main);
      colHi.setHex(accent.hi);
      colMutedEdge.setHex(st.theme === 'light' ? 0x767b89 : 0x6c6e7e);
      selRingMat.color.setHex(accent.main);

      const hasSearch = st.search.length > 0 || st.highlightSet.size > 0;
      const cutoffChanged = cutoffDate !== lastCutoffDate;
      lastCutoffDate = cutoffDate;

      for (let i = 0; i < numDocs; i++) {
        const d = data.docs[i];
        let vis = 1;
        if (st.activeCategory !== '전체' && d.category !== st.activeCategory) vis = 0;
        if (vis && !st.showOrphans && d.is_orphan) vis = 0;
        if (vis && !st.showMetaNodes && d.is_meta) vis = 0;

        let headVi = -1;
        if (vis) {
          const vers = versionsByDocIdx[i];
          for (let j = 0; j < vers.length; j++) {
            const vi = vers[j];
            if (verEntries[vi].vn.date <= cutoffDate) headVi = vi;
          }
        }
        activeHeadVerIdx[i] = headVi;
        activeHeadY[i] = headVi >= 0 ? verEntries[headVi].vn.y : 0;
        visibleDocFlags[i] = headVi >= 0 ? 1 : 0;

        let matched = 0;
        if (headVi >= 0 && hasSearch) {
          if (st.search.length > 0) {
            if (docTitleLow[i].includes(st.search) || docStemLow[i].includes(st.search)) {
              matched = 1;
            } else {
              const tags = docTagsLow[i];
              for (let ti = 0; ti < tags.length; ti++) {
                if (tags[ti].includes(st.search)) {
                  matched = 1;
                  break;
                }
              }
            }
          }
          if (!matched && st.highlightSet.has(d.doc_id)) matched = 1;
        }
        matchDocFlags[i] = matched;
        isNeighborFlags[i] = 0;
      }

      const focusDocId = st.selectedDocId || hoveredDocId;
      const focusDocIdx = focusDocId ? (docIdxById.get(focusDocId) ?? -1) : -1;
      if (focusDocIdx >= 0) {
        const nbs = docNeighborsIdx[focusDocIdx];
        for (let i = 0; i < nbs.length; i++) isNeighborFlags[nbs[i]] = 1;
      }
      const activeEditorIdx = st.activeNotePath ? (docIdxById.get(st.activeNotePath) ?? -1) : -1;
      const isFlat = depthBlend < 0.05;

      // Update version impostor scales & colors
      const dScale = docImpostor.scaleArr;
      const dColor = docImpostor.colorArr;
      for (let i = 0; i < numVersions; i++) {
        const { vn, docIdx } = verEntries[i];
        const isDocVis = visibleDocFlags[docIdx] === 1 && vn.date <= cutoffDate;
        const isHead = activeHeadVerIdx[docIdx] === i;
        if (!isDocVis || (!isHead && isFlat)) {
          dScale[i] = 0;
          continue;
        }

        let sc = isHead ? docBaseScales[docIdx] : Math.min(0.32, docBaseScales[docIdx] * 0.45);
        const baseColor = docBaseColors[docIdx];
        if (hasSearch) {
          if (matchDocFlags[docIdx] === 1) {
            sc *= 1.38;
            colTemp.copy(colHi);
          } else {
            sc *= 0.72;
            colTemp.copy(baseColor).lerp(colDim, 0.78);
          }
        } else if (focusDocIdx >= 0) {
          if (docIdx === focusDocIdx) {
            sc *= 1.25;
            colTemp.copy(colWhite);
          } else if (isNeighborFlags[docIdx] === 1) {
            colTemp.copy(baseColor);
          } else {
            sc *= 0.72;
            colTemp.copy(baseColor).lerp(colDim, 0.75);
          }
        } else if (docIdx === activeEditorIdx && isHead) {
          colTemp.copy(colActive);
        } else if (!isHead) {
          colTemp.copy(baseColor).lerp(colDim, 0.42);
        } else {
          colTemp.copy(baseColor);
        }

        dScale[i] = sc;
        const ci = i * 3;
        dColor[ci] = colTemp.r;
        dColor[ci + 1] = colTemp.g;
        dColor[ci + 2] = colTemp.b;
      }
      docImpostor.scaleAttr.needsUpdate = true;
      docImpostor.colorAttr.needsUpdate = true;

      // Update wikilink GPU Bezier ribbon colors, alpha & pixel width (Hebbian synapse weighting)
      const aCol = docArcs.colorArr;
      const aWidth = docArcs.widthArr;
      for (let i = 0; i < numDocLinks; i++) {
        const si = docLinkSrcIdx[i];
        const di = docLinkDstIdx[i];
        const ci = i * 4;
        if (visibleDocFlags[si] !== 1 || visibleDocFlags[di] !== 1) {
          aCol[ci + 3] = 0;
          aWidth[i] = 0;
          continue;
        }
        const w = docLinkWeights[i];
        const wNorm = THREE.MathUtils.clamp((w - edgeWeightMin) / edgeWeightSpan, 0, 1);
        const wCurve = Math.pow(wNorm, 1.15);
        let alpha = 0.64;
        let widthPx = 1.15;
        if (focusDocIdx >= 0) {
          const touched = si === focusDocIdx || di === focusDocIdx;
          if (touched) {
            colTemp.copy(colHi);
            alpha = st.showSynapseWeights ? 0.68 + 0.3 * wCurve : 0.94;
            widthPx = st.showSynapseWeights ? 1.15 + 1.45 * wCurve : 1.75;
          } else {
            colTemp.copy(colMutedEdge).multiplyScalar(0.5);
            alpha = 0.2;
            widthPx = 0.75;
          }
        } else if (hasSearch) {
          const touched = matchDocFlags[si] === 1 || matchDocFlags[di] === 1;
          if (touched) {
            colTemp.copy(colHi);
            alpha = st.showSynapseWeights ? 0.68 + 0.3 * wCurve : 0.94;
            widthPx = st.showSynapseWeights ? 1.15 + 1.45 * wCurve : 1.75;
          } else {
            colTemp.copy(colMutedEdge).multiplyScalar(0.5);
            alpha = 0.18;
            widthPx = 0.75;
          }
        } else if (st.showSynapseWeights) {
          colTemp.copy(colMutedEdge).lerp(colMain, wCurve);
          if (wNorm > 0.42) {
            colTemp.lerp(colHi, Math.pow((wNorm - 0.42) / 0.58, 1.1) * 0.9);
          }
          alpha = 0.3 + 0.68 * wCurve;
          widthPx = 0.8 + 1.75 * wCurve;
        } else {
          colTemp.copy(colMutedEdge).lerp(colMain, 0.48);
          alpha = 0.64;
          widthPx = 1.15;
        }
        aCol[ci] = colTemp.r;
        aCol[ci + 1] = colTemp.g;
        aCol[ci + 2] = colTemp.b;
        aCol[ci + 3] = alpha;
        aWidth[i] = widthPx;
      }
      docArcs.colorAttr.needsUpdate = true;
      docArcs.widthAttr.needsUpdate = true;

      if (cutoffChanged) {
        dirtyRef.current.positions = true;
      }
    };

    const updatePositionBuffers = (st: typeof stateRef.current, cutoffDate: string) => {
      // 1) Version impostor node raw positions (x, rawY, z)
      const dPos = docImpostor.posArr;
      for (let i = 0; i < numVersions; i++) {
        const { vn, docIdx } = verEntries[i];
        const off = i * 3;
        dPos[off] = posXZ[docIdx * 2];
        dPos[off + 1] = vn.y;
        dPos[off + 2] = posXZ[docIdx * 2 + 1];
      }
      docImpostor.posAttr.needsUpdate = true;

      // 2) GPU Bezier arc endpoints (rawY, curved on GPU!)
      const sArr = docArcs.startArr;
      const eArr = docArcs.endArr;
      for (let i = 0; i < numDocLinks; i++) {
        const si = docLinkSrcIdx[i];
        const di = docLinkDstIdx[i];
        const off = i * 3;
        sArr[off] = posXZ[si * 2];
        sArr[off + 1] = activeHeadY[si];
        sArr[off + 2] = posXZ[si * 2 + 1];
        eArr[off] = posXZ[di * 2];
        eArr[off + 1] = activeHeadY[di];
        eArr[off + 2] = posXZ[di * 2 + 1];
      }
      docArcs.startAttr.needsUpdate = true;
      docArcs.endAttr.needsUpdate = true;

      // 3) Git vertical threads (rawY, scaled & faded on GPU!)
      const tPos = threadLines.posArr;
      for (let i = 0; i < numThreads; i++) {
        const di = threadDocIdx[i];
        const off = i * 6;
        if (visibleDocFlags[di] !== 1 || verEntries[threadDstVerIdx[i]].vn.date > cutoffDate) {
          tPos[off] = 0; tPos[off + 1] = 0; tPos[off + 2] = 0;
          tPos[off + 3] = 0; tPos[off + 4] = 0; tPos[off + 5] = 0;
          continue;
        }
        const bx = posXZ[di * 2];
        const bz = posXZ[di * 2 + 1];
        tPos[off] = bx; tPos[off + 1] = threadSrcY[i]; tPos[off + 2] = bz;
        tPos[off + 3] = bx; tPos[off + 4] = threadDstY[i]; tPos[off + 5] = bz;
      }
      threadLines.posAttr.needsUpdate = true;

      // 4) Optional tag nodes & links
      tagImpostor.mesh.visible = st.showTags;
      tagLinkLines.lines.visible = st.showTags;
      if (st.showTags) {
        const tgPos = tagImpostor.posArr;
        for (let i = 0; i < numTags; i++) {
          const bi = numDocs + i;
          const off = i * 3;
          tgPos[off] = posXZ[bi * 2];
          tgPos[off + 1] = 0;
          tgPos[off + 2] = posXZ[bi * 2 + 1];
        }
        tagImpostor.posAttr.needsUpdate = true;

        const tlPos = tagLinkLines.posArr;
        for (let i = 0; i < numTagLinks; i++) {
          const si = tagLinkSrcDocIdx[i];
          const ti = tagLinkTagBodyIdx[i];
          const off = i * 6;
          if (visibleDocFlags[si] !== 1) {
            tlPos[off] = 0; tlPos[off + 1] = 0; tlPos[off + 2] = 0;
            tlPos[off + 3] = 0; tlPos[off + 4] = 0; tlPos[off + 5] = 0;
            continue;
          }
          tlPos[off] = posXZ[si * 2]; tlPos[off + 1] = activeHeadY[si]; tlPos[off + 2] = posXZ[si * 2 + 1];
          tlPos[off + 3] = posXZ[ti * 2]; tlPos[off + 4] = 0; tlPos[off + 5] = posXZ[ti * 2 + 1];
        }
        tagLinkLines.posAttr.needsUpdate = true;
      }

      // 5) Optional unresolved ghost nodes & links
      ghostImpostor.mesh.visible = !st.hideUnresolved;
      ghostLinkLines.lines.visible = !st.hideUnresolved;
      if (!st.hideUnresolved) {
        const gPos = ghostImpostor.posArr;
        for (let i = 0; i < numGhosts; i++) {
          const bi = numDocs + numTags + i;
          const off = i * 3;
          gPos[off] = posXZ[bi * 2];
          gPos[off + 1] = 0;
          gPos[off + 2] = posXZ[bi * 2 + 1];
        }
        ghostImpostor.posAttr.needsUpdate = true;

        const glPos = ghostLinkLines.posArr;
        for (let i = 0; i < numGhostLinks; i++) {
          const si = ghostLinkSrcDocIdx[i];
          const ui = ghostLinkBodyIdx[i];
          const off = i * 6;
          if (visibleDocFlags[si] !== 1) {
            glPos[off] = 0; glPos[off + 1] = 0; glPos[off + 2] = 0;
            glPos[off + 3] = 0; glPos[off + 4] = 0; glPos[off + 5] = 0;
            continue;
          }
          glPos[off] = posXZ[si * 2]; glPos[off + 1] = activeHeadY[si]; glPos[off + 2] = posXZ[si * 2 + 1];
          glPos[off + 3] = posXZ[ui * 2]; glPos[off + 4] = 0; glPos[off + 5] = posXZ[ui * 2 + 1];
        }
        ghostLinkLines.posAttr.needsUpdate = true;
      }
    };

    const drawLabels = (st: typeof stateRef.current, depthBlend: number) => {
      if (!labelCtx) return;
      const cw = wrap.clientWidth;
      const ch = wrap.clientHeight;
      if (cw <= 0 || ch <= 0) return;

      const ticks: TickLabelItem[] = [];
      if (depthBlend > 0.05) {
        for (let i = 0; i < data.ticks.length; i++) {
          const tk = data.ticks[i];
          tmpVec.set(RULER_X - 1.1, tk.y * depthBlend, 0).project(camera);
          if (tmpVec.z > 1 || tmpVec.z < -1) continue;
          ticks.push({
            text: tk.month,
            sx: (tmpVec.x * 0.5 + 0.5) * cw,
            sy: (-tmpVec.y * 0.5 + 0.5) * ch,
            opacity: depthBlend,
          });
        }
      }

      const hasSearch = st.search.length > 0 || st.highlightSet.size > 0;
      const focusDocId = st.selectedDocId || hoveredDocId;
      const focusDocIdx = focusDocId ? (docIdxById.get(focusDocId) ?? -1) : -1;
      const candidates: LabelCandidate[] = [];

      for (let i = 0; i < numDocs; i++) {
        if (visibleDocFlags[i] !== 1) continue;
        const d = data.docs[i];
        const isPinned =
          st.selectedDocId === d.doc_id ||
          hoveredDocId === d.doc_id ||
          matchDocFlags[i] === 1 ||
          st.activeNotePath === d.doc_id;
        const isNeighbor = focusDocIdx >= 0 && isNeighborFlags[i] === 1;

        const bx = posXZ[i * 2];
        const bz = posXZ[i * 2 + 1];
        tmpWorldPos.set(bx, activeHeadY[i] * depthBlend, bz);
        const nodeDist = tmpWorldPos.distanceTo(camera.position);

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
        if (opacity < 0.04) continue;
        if (!isPinned && ((hasSearch && matchDocFlags[i] !== 1) || (focusDocIdx >= 0 && !isNeighbor))) {
          opacity *= 0.18;
          if (opacity < 0.05) continue;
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
          continue;
        }

        candidates.push({
          text: docLabelTexts[i],
          sx: (tmpVec.x * 0.5 + 0.5) * cw,
          sy: (-tmpVec.y * 0.5 + 0.5) * ch + Math.min(12, Math.round(docBaseScales[i] * 7)),
          opacity,
          pinned: isPinned,
          priority: (isPinned ? 10000 : 0) + (isNeighbor ? 2000 : 0) + d.degree * 12 - nodeDist,
          color: isPinned ? '#f4f4f5' : '#d4d4d8',
        });
      }

      if (st.showTags) {
        for (let i = 0; i < numTags; i++) {
          const tm = data.tag_nodes[i];
          const bi = numDocs + i;
          tmpWorldPos.set(posXZ[bi * 2], 0, posXZ[bi * 2 + 1]);
          const tagDist = tmpWorldPos.distanceTo(camera.position);
          let tagOpacity = st.showLabels ? 0.88 : 0;
          if (!st.showLabels && tagDist < 42) {
            const t = THREE.MathUtils.clamp((42 - tagDist) / 20, 0, 1);
            tagOpacity = t * t * (3 - 2 * t) * 0.85;
          }
          if (tagOpacity < 0.05) continue;
          tmpVec.copy(tmpWorldPos).project(camera);
          if (
            tmpVec.z < -1 ||
            tmpVec.z > 1 ||
            tmpVec.x < -1.08 ||
            tmpVec.x > 1.08 ||
            tmpVec.y < -1.08 ||
            tmpVec.y > 1.08
          ) {
            continue;
          }
          candidates.push({
            text: tm.label,
            sx: (tmpVec.x * 0.5 + 0.5) * cw,
            sy: (-tmpVec.y * 0.5 + 0.5) * ch,
            opacity: tagOpacity,
            pinned: false,
            priority: 400 + tm.count * 5 - tagDist,
            color: '#6ee7b7',
            isTag: true,
          });
        }
      }

      const placed = declutterLabels(candidates, 96, 20, st.showLabels ? 180 : 90, st.showLabels);
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      renderGraphLabelsCanvas(labelCtx, cw, ch, dpr, ticks, placed);
    };

    const animate = () => {
      rafId = 0;
      if (disposed) return;
      inAnimate = true;
      controlsChangedInFrame = false;
      let st = stateRef.current;
      try {
        st = stateRef.current;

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

        const polar = controls.getPolarAngle();
        const depthBlend = THREE.MathUtils.smoothstep(polar, 0.14, 0.44);
        currentDepthBlend = depthBlend;
        const nextPreset: 'top' | '3d' = polar < 0.25 ? 'top' : '3d';
        if (nextPreset !== lastPreset) {
          lastPreset = nextPreset;
          setViewPreset(nextPreset);
        }

        // Single uniform update morphs ALL nodes, Bezier arcs, threads, and ruler smoothly on GPU!
        if (Math.abs(depthBlend - lastDepthBlend) > 0.0005) {
          lastDepthBlend = depthBlend;
          docImpostor.material.uniforms.uDepthBlend.value = depthBlend;
          tagImpostor.material.uniforms.uDepthBlend.value = depthBlend;
          ghostImpostor.material.uniforms.uDepthBlend.value = depthBlend;
          docArcs.material.uniforms.uDepthBlend.value = depthBlend;
          threadLines.material.uniforms.uDepthBlend.value = depthBlend;
          tagLinkLines.material.uniforms.uDepthBlend.value = depthBlend;
          ghostLinkLines.material.uniforms.uDepthBlend.value = depthBlend;
          rulerLines.material.uniforms.uDepthBlend.value = depthBlend;
          dirtyRef.current.labels = true;

          const isFlat = depthBlend < 0.05;
          if (isFlat !== lastHeadBand) {
            lastHeadBand = isFlat;
            dirtyRef.current.style = true;
          }
        }

        const cutoffDate =
          st.showAllDates || data.unique_dates.length === 0
            ? '9999-12-31'
            : data.unique_dates[Math.min(st.dateIdx, data.unique_dates.length - 1)];
        if (cutoffDate !== lastCutoffDate) {
          dirtyRef.current.style = true;
          dirtyRef.current.positions = true;
          dirtyRef.current.labels = true;
        }

        // Tier 1: style / filter / highlight buffer updates (skipped on camera-only frames!)
        if (dirtyRef.current.style) {
          dirtyRef.current.style = false;
          updateStyleBuffers(st, depthBlend, cutoffDate);
          dirtyRef.current.labels = true;
        }

        // Tier 2: physics / head-Y position buffer updates (skipped on camera-only frames!)
        if (dirtyRef.current.positions) {
          dirtyRef.current.positions = false;
          updatePositionBuffers(st, cutoffDate);
          dirtyRef.current.labels = true;
        }

        // Update tiny selection & active rings (scaled to actual hub sphere radius)
        const selIdx = st.selectedDocId ? (docIdxById.get(st.selectedDocId) ?? -1) : -1;
        if (selIdx >= 0 && visibleDocFlags[selIdx] === 1) {
          selRing.visible = true;
          selRing.scale.setScalar(Math.max(0.45, docBaseScales[selIdx]) / 0.52);
          selRing.position.set(posXZ[selIdx * 2], activeHeadY[selIdx] * depthBlend, posXZ[selIdx * 2 + 1]);
        } else {
          selRing.visible = false;
        }
        const actIdx = st.activeNotePath ? (docIdxById.get(st.activeNotePath) ?? -1) : -1;
        if (actIdx >= 0 && visibleDocFlags[actIdx] === 1) {
          activeRing.visible = true;
          activeRing.scale.setScalar(Math.max(0.45, docBaseScales[actIdx]) / 0.52);
          activeRing.position.set(posXZ[actIdx * 2], activeHeadY[actIdx] * depthBlend, posXZ[actIdx * 2 + 1]);
        } else {
          activeRing.visible = false;
        }

        // Tier 3: redraw single 2D label canvas ONLY when camera or graph state changed
        camera.updateMatrixWorld();
        const camMoved = !lastCamMatrix.equals(camera.matrixWorld);
        if (camMoved || dirtyRef.current.labels) {
          lastCamMatrix.copy(camera.matrixWorld);
          dirtyRef.current.labels = false;
          drawLabels(st, depthBlend);
        }

        renderer.render(scene, camera);
      } finally {
        inAnimate = false;
      }

      const isActive =
        controlsChangedInFrame ||
        workerAlpha > 0.004 ||
        camAnimRef.current.active ||
        draggingBodyIdx >= 0 ||
        st.playing ||
        dirtyRef.current.style ||
        dirtyRef.current.positions;
      if (isActive) {
        idleFrames = 0;
        scheduleFrame();
      } else {
        idleFrames += 1;
        if (idleFrames < 6) {
          scheduleFrame();
        }
      }
    };

    initPhysics();
    wakeRender();

    return () => {
      disposed = true;
      wakeRenderRef.current = null;
      pushPhysicsRef.current = null;
      posXZRef.current = null;
      bodyIdxByIdRef.current = new Map();
      if (rafId) cancelAnimationFrame(rafId);
      if (hoverRaf) cancelAnimationFrame(hoverRaf);
      if (worker) {
        try {
          worker.postMessage({ type: 'stop' } satisfies PhysicsWorkerInMsg);
        } catch {
          // ignore
        }
        worker.terminate();
        worker = null;
      }
      fallbackSim?.stop();
      fallbackSim = null;
      resizeObs.disconnect();
      controls.removeEventListener('change', onControlsChange);
      renderer.domElement.removeEventListener('pointerdown', onPointerDown);
      renderer.domElement.removeEventListener('pointermove', onPointerMoveCanvas);
      window.removeEventListener('pointermove', onDragMove);
      window.removeEventListener('pointerup', onPointerUp);
      renderer.domElement.removeEventListener('dblclick', onDblClick);
      if (labelCtx) {
        labelCtx.clearRect(0, 0, labelsCanvas.width, labelsCanvas.height);
      }
      scene.traverse((obj) => {
        const geo = (obj as { geometry?: THREE.BufferGeometry }).geometry;
        if (geo && typeof geo.dispose === 'function') geo.dispose();
        const mat = (obj as { material?: THREE.Material | THREE.Material[] }).material;
        if (mat) {
          const mats = Array.isArray(mat) ? mat : [mat];
          for (const m of mats) {
            const tex = (m as { map?: THREE.Texture | null }).map;
            if (tex && typeof tex.dispose === 'function') tex.dispose();
            m.dispose();
          }
        }
      });
      controls.dispose();
      renderer.dispose();
    };
  }, [data]);

  const getBodyXZ = (docId: string): { x: number; z: number } | null => {
    const idx = bodyIdxByIdRef.current.get(docId);
    const arr = posXZRef.current;
    if (idx === undefined || !arr || idx * 2 + 1 >= arr.length) return null;
    return { x: arr[idx * 2], z: arr[idx * 2 + 1] };
  };

  // Compute live bounding radius of visible nodes so Top/3D/Fit All always frames everything cleanly
  const computeFitDistance = () => {
    const w = wrapRef.current?.clientWidth || 800;
    const h = wrapRef.current?.clientHeight || 600;
    const aspect = w / Math.max(1, h);
    let maxR = 16;
    if (data) {
      for (const d of data.docs) {
        if (activeCategory !== '전체' && d.category !== activeCategory) continue;
        if (!showOrphans && d.is_orphan) continue;
        if (!showMetaNodes && d.is_meta) continue;
        const pos = getBodyXZ(d.doc_id);
        if (!pos) continue;
        const r = Math.hypot(pos.x, pos.z);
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
    wakeRenderRef.current?.();
  };

  const fly3DView = () => {
    const dist = computeFitDistance();
    setViewPreset('3d');
    camAnimRef.current = {
      active: true,
      targetPos: new THREE.Vector3(dist * 0.42, dist * 0.34, dist * 0.85),
      targetLook: new THREE.Vector3(0, 0, 0),
    };
    wakeRenderRef.current?.();
  };

  const focusActiveNote = () => {
    if (!activeNotePath || !data) return;
    flyToDoc(activeNotePath);
  };

  const flyToDoc = (docId: string) => {
    if (!data) return;
    const pos = getBodyXZ(docId);
    const doc = data.docs.find((d) => d.doc_id === docId);
    if (!pos || !doc) return;
    setSelectedDocId(docId);
    setSelectedVer(null);
    if (wrapRef.current && wrapRef.current.clientWidth < 720) {
      setHudCollapsed(true);
    }
    camAnimRef.current = {
      active: true,
      targetPos: new THREE.Vector3(pos.x + 12, doc.latest_y + 12, pos.z + 16),
      targetLook: new THREE.Vector3(pos.x, doc.latest_y * 0.5, pos.z),
    };
    wakeRenderRef.current?.();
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
    const weightMap = new Map<string, number>();
    for (const dl of data.doc_links) {
      const w = typeof dl.weight === 'number' ? dl.weight : 0.35;
      if (dl.source_doc === selectedDocId) weightMap.set(dl.target_doc, Math.max(weightMap.get(dl.target_doc) ?? 0, w));
      if (dl.target_doc === selectedDocId) weightMap.set(dl.source_doc, Math.max(weightMap.get(dl.source_doc) ?? 0, w));
    }
    return data.docs
      .filter((d) => weightMap.has(d.doc_id))
      .map((d) => ({ doc: d, weight: weightMap.get(d.doc_id) ?? 0.35 }))
      .sort((a, b) => b.weight - a.weight);
  }, [selectedDocId, data]);

  const currentDateLabel =
    showAllDates || !data?.unique_dates.length
      ? tx('전체 시기', 'All time')
      : data.unique_dates[Math.min(dateIdx, data.unique_dates.length - 1)];

  return (
    <div className="g3d-root">
      <div ref={wrapRef} className="g3d-canvas" />
      <canvas ref={labelsCanvasRef} className="g3d-labels" style={{ width: '100%', height: '100%', display: 'block' }} />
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
              <label
                style={{ display: 'inline-flex', alignItems: 'center', gap: 4, cursor: 'pointer' }}
                title={tx('의미 유사도 · 문맥 밀도 · 공동 열람(Hebbian) 가중치에 따라 링크 밝기를 강조합니다', 'Highlight links by semantic, structural, and Hebbian co-access synapse weight')}
              >
                <input type="checkbox" checked={showSynapseWeights} onChange={(e) => setShowSynapseWeights(e.target.checked)} />
                {tx('시냅스 강도', 'Synapse Weights')}
              </label>
            </div>

            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 6, fontSize: 11, color: '#bcbcbc', paddingTop: 4, borderTop: '1px solid rgba(255,255,255,0.08)' }}>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                <span>{tx('상한', 'Max')}</span>
                <select
                  className="ui-input"
                  style={{ padding: '2px 6px', fontSize: 11, width: 'auto', minWidth: 68 }}
                  value={maxNodes}
                  onChange={(e) => setMaxNodes(Number(e.target.value))}
                >
                  <option value={200}>200</option>
                  <option value={400}>400</option>
                  <option value={800}>800</option>
                  <option value={2000}>2000</option>
                  <option value={5000}>5000</option>
                  <option value={0}>{tx('전체', 'All')}</option>
                </select>
              </label>
              <div style={{ display: 'inline-flex', gap: 3 }}>
                {[0, 30, 90].map((d) => (
                  <button
                    key={d}
                    type="button"
                    className={`chip ${recentDays === d ? 'active' : ''}`}
                    onClick={() => setRecentDays(d)}
                  >
                    {d === 0 ? tx('전체', 'All') : tx(`${d}일`, `${d}d`)}
                  </button>
                ))}
              </div>
              {isGraphCapped && (
                <span className="chip accent" style={{ fontSize: 10.5 }}>
                  {tx(`표시 중: ${visibleDocsCount} / ${totalRawDocs} (성능 보호)`, `Showing ${visibleDocsCount} / ${totalRawDocs} (capped)`)}
                </span>
              )}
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
                  {selectedNeighbors.map(({ doc: nb, weight }) => (
                    <button
                      key={nb.doc_id}
                      className="chip accent"
                      onClick={() => {
                        setSelectedDocId(nb.doc_id);
                        setSelectedVer(null);
                      }}
                      title={tx(`시냅스 강도 ${weight.toFixed(2)}`, `Synapse weight ${weight.toFixed(2)}`)}
                    >
                      <span>{nb.stem}</span>
                      <span style={{ opacity: 0.72, fontSize: 10 }}>{weight.toFixed(2)}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.55, background: '#171717', borderRadius: 8, padding: '10px 12px' }}>
              {selectedPreview ?? selectedDoc.preview}
            </div>
          </div>
        </aside>
      )}
    </div>
  );
}
