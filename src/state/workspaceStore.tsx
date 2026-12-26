import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { api, subscribeServerEvents } from '../api/client';
import { isDesktopApp, trashFile } from '../api/desktop';
import type {
  EditorViewMode,
  GitStatusResponse,
  LeftPanelMode,
  NoteDetail,
  ObsidianConfig,
  PaletteId,
  PaneLeaf,
  PaneNode,
  PluginManifestSummary,
  RightPanelMode,
  SyncStatus,
  TabKind,
  TimelineEvent,
  VaultFileNode,
  VaultTreeResponse,
  WorkspaceTab,
} from '../types/vault';
import { resolveVaultFile } from '../utils/markdown';

function uid(prefix: string): string {
  return `${prefix}_${Math.random().toString(36).slice(2, 9)}`;
}

function createEmptyLeaf(): PaneLeaf {
  return { type: 'leaf', id: uid('pane'), tabs: [], activeTabId: null };
}

function findLeaf(node: PaneNode, paneId: string): PaneLeaf | null {
  if (node.type === 'leaf') return node.id === paneId ? node : null;
  return findLeaf(node.children[0], paneId) || findLeaf(node.children[1], paneId);
}

function firstLeaf(node: PaneNode): PaneLeaf {
  if (node.type === 'leaf') return node;
  return firstLeaf(node.children[0]);
}

function updateLeaf(node: PaneNode, paneId: string, fn: (leaf: PaneLeaf) => PaneLeaf): PaneNode {
  if (node.type === 'leaf') return node.id === paneId ? fn(node) : node;
  return {
    ...node,
    children: [updateLeaf(node.children[0], paneId, fn), updateLeaf(node.children[1], paneId, fn)],
  };
}

function splitLeafNode(node: PaneNode, paneId: string, direction: 'row' | 'column', newLeaf: PaneLeaf): PaneNode {
  if (node.type === 'leaf') {
    if (node.id !== paneId) return node;
    return {
      type: 'split',
      id: uid('split'),
      direction,
      children: [node, newLeaf],
      ratio: 0.5,
    };
  }
  return {
    ...node,
    children: [
      splitLeafNode(node.children[0], paneId, direction, newLeaf),
      splitLeafNode(node.children[1], paneId, direction, newLeaf),
    ],
  };
}

function removeLeafNode(node: PaneNode, paneId: string): PaneNode | null {
  if (node.type === 'leaf') return node.id === paneId ? null : node;
  const left = removeLeafNode(node.children[0], paneId);
  const right = removeLeafNode(node.children[1], paneId);
  if (!left) return right;
  if (!right) return left;
  return { ...node, children: [left, right] };
}

function updateSplitRatio(node: PaneNode, splitId: string, ratio: number): PaneNode {
  if (node.type === 'leaf') return node;
  if (node.id === splitId) return { ...node, ratio: Math.max(0.2, Math.min(0.8, ratio)) };
  return {
    ...node,
    children: [updateSplitRatio(node.children[0], splitId, ratio), updateSplitRatio(node.children[1], splitId, ratio)],
  };
}

export interface NoteBufferState {
  detail: NoteDetail;
  draft: string;
  dirty: boolean;
  saving: boolean;
  lastSavedAt?: string;
}

export interface ToastMsg {
  id: string;
  text: string;
  kind?: 'info' | 'error';
}

export interface HoverPreviewState {
  target: string;
  x: number;
  y: number;
}

export type ReviewSection = 'proposals' | 'exams' | 'office';

export interface InputDialogRequest {
  kind: 'input';
  title: string;
  message?: string;
  defaultValue?: string;
  placeholder?: string;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
}

export interface ConfirmDialogRequest {
  kind: 'confirm';
  title: string;
  message: string;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
}

export type DialogRequest = InputDialogRequest | ConfirmDialogRequest;

export type ActiveModal = null | 'switcher' | 'palette' | 'lint' | 'recovery' | 'git' | 'settings' | 'proposals';

interface WorkspaceContextValue {
  config: ObsidianConfig | null;
  tree: VaultTreeResponse | null;
  files: VaultFileNode[];
  theme: 'dark' | 'light';
  setTheme: (t: 'dark' | 'light') => void;
  palette: PaletteId;
  setPalette: (p: PaletteId) => void;
  readableLineLength: boolean;
  setReadableLineLength: (v: boolean) => void;
  includePast: boolean;
  setIncludePast: (v: boolean) => void;

  leftOpen: boolean;
  setLeftOpen: (v: boolean) => void;
  leftMode: LeftPanelMode;
  setLeftMode: (m: LeftPanelMode) => void;
  leftWidth: number;
  setLeftWidth: (w: number) => void;
  rightOpen: boolean;
  setRightOpen: (v: boolean) => void;
  rightMode: RightPanelMode;
  setRightMode: (m: RightPanelMode) => void;
  rightWidth: number;
  setRightWidth: (w: number) => void;

  rootPane: PaneNode;
  activePaneId: string;
  setActivePaneId: (id: string) => void;
  activeTab: WorkspaceTab | null;
  activeNotePath: string | null;
  inspectedNotePath: string | null;

  openFile: (path: string, opts?: { split?: 'row' | 'column'; targetLine?: number; paneId?: string }) => void;
  openSplitPair: (leftPath: string, rightPath: string) => void;
  openWikilink: (rawTarget: string, opts?: { split?: 'row' | 'column' }) => void;
  openGraph3D: (opts?: { split?: 'row' | 'column' }) => void;
  openKanban: (opts?: { split?: 'row' | 'column' }) => void;
  openChronicle: (opts?: { split?: 'row' | 'column' }) => void;
  closeTab: (paneId: string, tabId: string) => void;
  moveTab: (fromPaneId: string, tabId: string, toPaneId: string, toIndex?: number) => void;
  activateTab: (paneId: string, tabId: string) => void;
  cycleTab: (dir: 1 | -1) => void;
  setTabViewMode: (paneId: string, tabId: string, mode: EditorViewMode) => void;
  splitPane: (paneId: string, direction: 'row' | 'column') => void;
  resizeSplit: (splitId: string, ratio: number) => void;
  navigateHistory: (dir: -1 | 1) => void;
  jumpToLine: (line: number) => void;
  jumpRequest: { path: string; line: number; nonce: number } | null;

  buffers: Record<string, NoteBufferState>;
  loadNote: (path: string, force?: boolean) => Promise<NoteDetail | null>;
  updateNoteDraft: (path: string, nextContent: string) => void;
  forceSaveNote: (path: string) => Promise<void>;
  insertTextIntoActiveEditor: (text: string) => void;
  editorInsertRequest: { path: string; text: string; nonce: number } | null;

  createNewNote: (folder?: string) => Promise<void>;
  renameVaultEntry: (oldPath: string, newPath: string) => Promise<void>;
  deleteVaultEntry: (path: string) => Promise<boolean>;
  archiveVaultNote: (path: string, reason: string, mode: 'snapshot' | 'move') => Promise<void>;
  refreshTree: () => Promise<void>;
  refreshGitStatus: () => Promise<void>;
  gitStatus: GitStatusResponse | null;
  syncStatus: SyncStatus | null;
  pendingProposalsCount: number;
  refreshProposalsCount: () => Promise<void>;
  reviewExamsCount: number;
  refreshReviewExamsCount: () => Promise<void>;
  reviewHandoffsCount: number;
  refreshReviewHandoffsCount: () => Promise<void>;
  handoffVersion: number;
  queuedInboxCount: number;
  automationEnabled: boolean;
  setAutomationEnabled: (v: boolean) => void;
  plugins: PluginManifestSummary[];
  refreshPlugins: () => Promise<void>;
  enabledPlugins: Record<string, boolean>;
  isPluginEnabled: (id: string) => boolean;
  hasUiContribution: (slotKey: string) => boolean;
  hasInboxContribution: (inboxKey: string) => boolean;
  setPluginEnabledLocal: (id: string, enabled: boolean) => void;

  graphHighlightPaths: string[];
  setGraphHighlightPaths: (paths: string[]) => void;
  graphVersion: number;

  searchSeedQuery: string;
  setSearchSeedQuery: (q: string) => void;

  modal: ActiveModal;
  setModal: (m: ActiveModal) => void;
  proposalSection: ReviewSection;
  setProposalSection: (s: ReviewSection) => void;
  openReviewModal: (section?: ReviewSection) => void;
  dialogState: DialogRequest | null;
  resolveDialog: (result: string | boolean | null) => void;
  requestInput: (opts: Omit<InputDialogRequest, 'kind'>) => Promise<string | null>;
  requestConfirm: (opts: Omit<ConfirmDialogRequest, 'kind'>) => Promise<boolean>;
  timelineTarget: { path: string; event?: TimelineEvent } | null;
  setTimelineTarget: (t: { path: string; event?: TimelineEvent } | null) => void;
  hoverPreview: HoverPreviewState | null;
  setHoverPreview: (p: HoverPreviewState | null) => void;
  scheduleCloseHoverPreview: (delayMs?: number) => void;
  cancelCloseHoverPreview: () => void;
  toasts: ToastMsg[];
  notify: (text: string, kind?: 'info' | 'error') => void;
  dismissToast: (id: string) => void;
}

function extractGraphSignature(content: string): string {
  const fmMatch = content.match(/^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/);
  const fm = fmMatch ? fmMatch[1] : '';
  const body = fmMatch ? content.slice(fmMatch[0].length) : content;
  const h1Match = body.match(/^#\s+(.+?)\s*$/m);
  const h1 = h1Match ? h1Match[1].trim() : '';
  const links = Array.from(new Set(Array.from(body.matchAll(/\[\[([^\]|#]+)/g), (m) => m[1].trim().toLowerCase()))).sort();
  const tags = Array.from(
    new Set(Array.from(body.matchAll(/(?:^|\s)#([^\s#\[\],.;:!?()]+)/g), (m) => m[1].trim().toLowerCase()))
  ).sort();
  return `${fm}\x00${h1}\x00${links.join('\x01')}\x00${tags.join('\x01')}`;
}

function hasGraphRelevantChange(prevContent: string, nextContent: string): boolean {
  return extractGraphSignature(prevContent) !== extractGraphSignature(nextContent);
}

type WorkspaceCoreContextValue = Omit<WorkspaceContextValue, 'buffers'>;

const WorkspaceCoreContext = createContext<WorkspaceCoreContextValue | null>(null);
const NoteBuffersContext = createContext<Record<string, NoteBufferState>>({});

export function WorkspaceProvider({ children }: { children: React.ReactNode }) {
  const initialLeaf = useMemo(() => createEmptyLeaf(), []);
  const [config, setConfig] = useState<ObsidianConfig | null>(null);
  const [tree, setTree] = useState<VaultTreeResponse | null>(null);
  const [theme, setThemeState] = useState<'dark' | 'light'>(() => {
    try {
      const saved = window.localStorage.getItem('stratum.theme');
      if (saved === 'dark' || saved === 'light') return saved;
    } catch {
      // ignore storage failure
    }
    return 'dark';
  });
  const hasSavedThemeRef = useRef<boolean>((() => {
    try {
      const saved = window.localStorage.getItem('stratum.theme');
      return saved === 'dark' || saved === 'light';
    } catch {
      return false;
    }
  })());
  const setTheme = useCallback((t: 'dark' | 'light') => {
    hasSavedThemeRef.current = true;
    setThemeState(t);
    try {
      window.localStorage.setItem('stratum.theme', t);
    } catch {
      // ignore storage failure
    }
  }, []);
  const [palette, setPaletteState] = useState<PaletteId>(() => {
    try {
      const saved = window.localStorage.getItem('stratum.palette');
      if (saved === 'terra-amber' || saved === 'slate-violet' || saved === 'sage-pine' || saved === 'nord-cyan') {
        return saved;
      }
    } catch {
      // ignore storage failure
    }
    return 'terra-amber';
  });
  const setPalette = useCallback((p: PaletteId) => {
    setPaletteState(p);
    try {
      window.localStorage.setItem('stratum.palette', p);
    } catch {
      // ignore storage failure
    }
  }, []);
  const [readableLineLength, setReadableLineLengthState] = useState<boolean>(() => {
    try {
      const saved = window.localStorage.getItem('stratum.readableLineLength');
      if (saved === '1' || saved === '0') return saved === '1';
    } catch {
      // ignore storage failure
    }
    return true;
  });
  const hasSavedReadableRef = useRef<boolean>((() => {
    try {
      const saved = window.localStorage.getItem('stratum.readableLineLength');
      return saved === '1' || saved === '0';
    } catch {
      return false;
    }
  })());
  const setReadableLineLength = useCallback((v: boolean) => {
    hasSavedReadableRef.current = true;
    setReadableLineLengthState(v);
    try {
      window.localStorage.setItem('stratum.readableLineLength', v ? '1' : '0');
    } catch {
      // ignore storage failure
    }
  }, []);
  const [includePast, setIncludePastState] = useState<boolean>(() => {
    try {
      const saved = window.localStorage.getItem('stratum.includePast');
      if (saved === '1' || saved === '0') return saved === '1';
    } catch {
      // ignore storage failure
    }
    return false;
  });
  const setIncludePast = useCallback((v: boolean) => {
    setIncludePastState(v);
    try {
      window.localStorage.setItem('stratum.includePast', v ? '1' : '0');
    } catch {
      // ignore storage failure
    }
  }, []);

  const [leftOpen, setLeftOpen] = useState(true);
  const [leftMode, setLeftMode] = useState<LeftPanelMode>('explorer');
  const [leftWidth, setLeftWidth] = useState(268);
  const [rightOpen, setRightOpen] = useState(true);
  const [rightMode, setRightMode] = useState<RightPanelMode>('backlinks');
  const [rightWidth, setRightWidth] = useState(296);

  const [rootPane, setRootPane] = useState<PaneNode>(initialLeaf);
  const [activePaneId, setActivePaneId] = useState<string>(initialLeaf.id);
  const [buffers, setBuffers] = useState<Record<string, NoteBufferState>>({});
  const buffersRef = useRef<Record<string, NoteBufferState>>(buffers);
  buffersRef.current = buffers;
  const [graphHighlightPaths, setGraphHighlightPaths] = useState<string[]>([]);
  const [graphVersion, setGraphVersion] = useState(0);
  const [searchSeedQuery, setSearchSeedQuery] = useState('');
  const [modal, setModal] = useState<ActiveModal>(null);
  const [proposalSection, setProposalSection] = useState<ReviewSection>('proposals');
  const [dialogState, setDialogState] = useState<DialogRequest | null>(null);
  const dialogResolverRef = useRef<((val: string | boolean | null) => void) | null>(null);
  const hoverCloseTimerRef = useRef<number | null>(null);
  const [timelineTarget, setTimelineTarget] = useState<{ path: string; event?: TimelineEvent } | null>(null);
  const [hoverPreview, setHoverPreviewState] = useState<HoverPreviewState | null>(null);
  const [toasts, setToasts] = useState<ToastMsg[]>([]);

  const cancelCloseHoverPreview = useCallback(() => {
    if (hoverCloseTimerRef.current !== null) {
      window.clearTimeout(hoverCloseTimerRef.current);
      hoverCloseTimerRef.current = null;
    }
  }, []);

  const setHoverPreview = useCallback((p: HoverPreviewState | null) => {
    cancelCloseHoverPreview();
    setHoverPreviewState(p);
  }, [cancelCloseHoverPreview]);

  const scheduleCloseHoverPreview = useCallback((delayMs = 220) => {
    cancelCloseHoverPreview();
    hoverCloseTimerRef.current = window.setTimeout(() => {
      hoverCloseTimerRef.current = null;
      setHoverPreviewState(null);
    }, delayMs);
  }, [cancelCloseHoverPreview]);

  const openReviewModal = useCallback((section: ReviewSection = 'proposals') => {
    setProposalSection(section);
    setModal('proposals');
  }, []);

  const resolveDialog = useCallback((result: string | boolean | null) => {
    const fn = dialogResolverRef.current;
    dialogResolverRef.current = null;
    setDialogState(null);
    if (fn) fn(result);
  }, []);

  const requestInput = useCallback((opts: Omit<InputDialogRequest, 'kind'>): Promise<string | null> => {
    if (dialogResolverRef.current) {
      dialogResolverRef.current(null);
      dialogResolverRef.current = null;
    }
    return new Promise((resolve) => {
      dialogResolverRef.current = (val) => resolve(typeof val === 'string' ? val : null);
      setDialogState({ kind: 'input', ...opts });
    });
  }, []);

  const requestConfirm = useCallback((opts: Omit<ConfirmDialogRequest, 'kind'>): Promise<boolean> => {
    if (dialogResolverRef.current) {
      dialogResolverRef.current(false);
      dialogResolverRef.current = null;
    }
    return new Promise((resolve) => {
      dialogResolverRef.current = (val) => resolve(val === true);
      setDialogState({ kind: 'confirm', ...opts });
    });
  }, []);
  const [gitStatus, setGitStatus] = useState<GitStatusResponse | null>(null);
  const [syncStatus, setSyncStatus] = useState<SyncStatus | null>(null);
  const [pendingProposalsCount, setPendingProposalsCount] = useState(0);
  const [reviewExamsCount, setReviewExamsCount] = useState(0);
  const [reviewHandoffsCount, setReviewHandoffsCount] = useState(0);
  const [handoffVersion, setHandoffVersion] = useState(0);
  const [queuedInboxCount, setQueuedInboxCount] = useState(0);
  const [automationEnabled, setAutomationEnabled] = useState(true);
  const [plugins, setPlugins] = useState<PluginManifestSummary[]>([]);
  const [enabledPlugins, setEnabledPlugins] = useState<Record<string, boolean>>({});
  const refreshPlugins = useCallback(async () => {
    try {
      const res = await api.plugins();
      const list = res.plugins || [];
      setPlugins(list);
      const map: Record<string, boolean> = {};
      for (const p of list) {
        map[p.id] = Boolean(p.valid && p.enabled);
      }
      setEnabledPlugins(map);
    } catch {
      // keep existing visibility if plugins endpoint is unavailable
    }
  }, []);
  const isPluginEnabled = useCallback(
    (id: string) => enabledPlugins[id] ?? false,
    [enabledPlugins]
  );
  const hasUiContribution = useCallback(
    (slotKey: string) =>
      plugins.some((p) => {
        if (!p.valid || !(enabledPlugins[p.id] ?? p.enabled)) return false;
        const ui = (p.contributes as { ui?: unknown } | undefined)?.ui;
        return Array.isArray(ui) && ui.includes(slotKey);
      }),
    [plugins, enabledPlugins]
  );
  const hasInboxContribution = useCallback(
    (inboxKey: string) =>
      plugins.some((p) => {
        if (!p.valid || !(enabledPlugins[p.id] ?? p.enabled)) return false;
        const inbox = (p.contributes as { inbox?: unknown } | undefined)?.inbox;
        if (Array.isArray(inbox) && inbox.includes(inboxKey)) return true;
        return p.inbox_config?.subdir === inboxKey;
      }),
    [plugins, enabledPlugins]
  );
  const setPluginEnabledLocal = useCallback((id: string, enabled: boolean) => {
    setEnabledPlugins((prev) => ({ ...prev, [id]: enabled }));
    setPlugins((prev) => prev.map((p) => (p.id === id ? { ...p, enabled } : p)));
  }, []);
  const [jumpRequest, setJumpRequest] = useState<{ path: string; line: number; nonce: number } | null>(null);
  const [editorInsertRequest, setEditorInsertRequest] = useState<{ path: string; text: string; nonce: number } | null>(null);
  const [lastMarkdownPath, setLastMarkdownPath] = useState<string | null>(null);

  const navHistoryRef = useRef<{ entries: string[]; idx: number }>({ entries: [], idx: -1 });
  const isNavJumpRef = useRef(false);

  const saveTimers = useRef<Record<string, number>>({});
  const files = tree?.files ?? [];

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const notify = useCallback((text: string, kind: 'info' | 'error' = 'info') => {
    const id = uid('toast');
    setToasts((prev) => [...prev.slice(-3), { id, text, kind }]);
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, kind === 'error' ? 7500 : 3200);
  }, []);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);

  useEffect(() => {
    document.documentElement.dataset.palette = palette;
  }, [palette]);

  const refreshTree = useCallback(async () => {
    try {
      const t = await api.tree(includePast);
      setTree(t);
    } catch (err) {
      notify(`볼트 트리 로드 실패: ${String(err)}`, 'error');
    }
  }, [includePast, notify]);

  const refreshGitStatus = useCallback(async () => {
    try {
      setGitStatus(await api.gitStatus());
    } catch {
      // ignore
    }
  }, []);

  const refreshHealth = useCallback(async () => {
    try {
      const h = await api.status();
      setSyncStatus(h.sync);
      if (typeof h.pending_proposals === 'number') {
        setPendingProposalsCount(h.pending_proposals);
      }
      if (typeof h.queued_inbox === 'number') {
        setQueuedInboxCount(h.queued_inbox);
      }
      if (typeof h.review_exams === 'number') {
        setReviewExamsCount(h.review_exams);
      }
      if (typeof h.review_handoffs === 'number') {
        setReviewHandoffsCount(h.review_handoffs);
      }
      if (typeof h.automation?.enabled === 'boolean') {
        setAutomationEnabled(h.automation.enabled);
      }
    } catch {
      // ignore
    }
  }, []);

  const refreshReviewHandoffsCount = useCallback(async () => {
    try {
      const res = await api.handoffCards({ status: '확인 필요' });
      setReviewHandoffsCount(res.review_count);
    } catch {
      // ignore
    }
  }, []);

  const refreshReviewExamsCount = useCallback(async () => {
    try {
      const res = await api.inboxItems('review_needed', 'exam-analyzer');
      setReviewExamsCount(res.items.length);
    } catch {
      // ignore
    }
  }, []);

  const refreshProposalsCount = useCallback(async () => {
    try {
      const res = await api.proposals('pending');
      setPendingProposalsCount(res.pending_count);
    } catch {
      // ignore
    }
  }, []);

  const loadNote = useCallback(async (path: string, force = false): Promise<NoteDetail | null> => {
    try {
      const detail = await api.readNote(path);
      setBuffers((prev) => {
        const existing = prev[path];
        if (existing && existing.dirty && !force) return prev;
        return {
          ...prev,
          [path]: {
            detail,
            draft: detail.content,
            dirty: false,
            saving: false,
            lastSavedAt: detail.mtime_str,
          },
        };
      });
      return detail;
    } catch (err) {
      notify(`노트 열기 실패 (${path}): ${String(err)}`, 'error');
      return null;
    }
  }, [notify]);

  const forceSaveNote = useCallback(async (path: string) => {
    const timer = saveTimers.current[path];
    if (timer) {
      window.clearTimeout(timer);
      delete saveTimers.current[path];
    }
    let contentToSave = '';
    setBuffers((prev) => {
      const b = prev[path];
      if (!b) return prev;
      contentToSave = b.draft;
      return { ...prev, [path]: { ...b, saving: true } };
    });
    if (!contentToSave && !buffers[path]) return;
    try {
      const res = await api.saveNote(path, contentToSave, true);
      const fresh = await api.readNote(path);
      setBuffers((prev) => {
        const cur = prev[path];
        if (!cur) return prev;
        return {
          ...prev,
          [path]: {
            ...cur,
            detail: fresh,
            dirty: cur.draft !== contentToSave,
            saving: false,
            lastSavedAt: res.mtime_str,
          },
        };
      });
      void refreshGitStatus();
      void refreshHealth();
    } catch (err) {
      setBuffers((prev) => (prev[path] ? { ...prev, [path]: { ...prev[path], saving: false } } : prev));
      notify(`저장 실패: ${String(err)}`, 'error');
    }
  }, [buffers, notify, refreshGitStatus, refreshHealth]);

  const updateNoteDraft = useCallback((path: string, nextContent: string) => {
    setBuffers((prev) => {
      const cur = prev[path];
      if (!cur) return prev;
      return {
        ...prev,
        [path]: { ...cur, draft: nextContent, dirty: nextContent !== cur.detail.content },
      };
    });
    const prevTimer = saveTimers.current[path];
    if (prevTimer) window.clearTimeout(prevTimer);
    saveTimers.current[path] = window.setTimeout(async () => {
      delete saveTimers.current[path];
      const prevDetail = buffersRef.current[path]?.detail;
      const graphChanged = !prevDetail || hasGraphRelevantChange(prevDetail.content, nextContent);
      setBuffers((prev) => (prev[path] ? { ...prev, [path]: { ...prev[path], saving: true } } : prev));
      try {
        const res = await api.saveNote(path, nextContent, true);
        if (graphChanged) {
          const fresh = await api.readNote(path);
          setBuffers((prev) => {
            const cur = prev[path];
            if (!cur) return prev;
            return {
              ...prev,
              [path]: {
                ...cur,
                detail: fresh,
                dirty: cur.draft !== nextContent,
                saving: false,
                lastSavedAt: res.mtime_str,
              },
            };
          });
          setGraphVersion((v) => v + 1);
        } else {
          const fmMatch = nextContent.match(/^---\r?\n[\s\S]*?\r?\n---(?:\r?\n|$)/);
          const nextBody = fmMatch ? nextContent.slice(fmMatch[0].length) : nextContent;
          const wordCount = nextBody.trim() ? nextBody.trim().split(/\s+/).length : 0;
          setBuffers((prev) => {
            const cur = prev[path];
            if (!cur) return prev;
            return {
              ...prev,
              [path]: {
                ...cur,
                detail: {
                  ...cur.detail,
                  content: nextContent,
                  body: nextBody,
                  word_count: wordCount,
                  char_count: nextBody.length,
                  mtime: res.mtime,
                  mtime_str: res.mtime_str,
                },
                dirty: cur.draft !== nextContent,
                saving: false,
                lastSavedAt: res.mtime_str,
              },
            };
          });
        }
      } catch (err) {
        setBuffers((prev) => (prev[path] ? { ...prev, [path]: { ...prev[path], saving: false } } : prev));
        notify(`자동 저장 실패: ${String(err)}`, 'error');
      }
    }, 520);
  }, [notify]);

  // Initial load
  useEffect(() => {
    let mounted = true;
    (async () => {
      try {
        const [cfg, t] = await Promise.all([api.config(), api.tree(includePast)]);
        if (!mounted) return;
        setConfig(cfg);
        if (!hasSavedThemeRef.current) setThemeState(cfg.theme);
        if (!hasSavedReadableRef.current) setReadableLineLengthState(cfg.readableLineLength);
        setTree(t);
        void refreshGitStatus();
        void refreshHealth();
        void api
          .plugins()
          .then((res) => {
            if (!mounted) return;
            const list = res.plugins || [];
            setPlugins(list);
            const map: Record<string, boolean> = {};
            for (const p of list) {
              map[p.id] = Boolean(p.valid && p.enabled);
            }
            setEnabledPlugins(map);
          })
          .catch(() => {
            // keep default visibility if plugins endpoint is unavailable
          });

        // Open dashboard note (if present) or first markdown note, alongside Unified 3D Graph split!
        const mdFiles = t.files.filter((f) => f.kind === 'markdown');
        const home =
          mdFiles.find((f) => f.name === '_전체_대시보드.md') ||
          mdFiles.find((f) => !f.is_meta) ||
          mdFiles[0];
        if (home) {
          const homeTab: WorkspaceTab = {
            id: uid('tab'),
            kind: 'markdown',
            path: home.path,
            title: home.stem,
            viewMode: 'live',
            history: [{ kind: 'markdown', path: home.path, title: home.stem }],
            historyIdx: 0,
          };
          setRootPane((prev) =>
            updateLeaf(prev, firstLeaf(prev).id, (leaf) => ({
              ...leaf,
              tabs: [homeTab],
              activeTabId: homeTab.id,
            }))
          );
          void loadNote(home.path);
        }
      } catch (err) {
        notify(`백엔드 연결 대기 중: ${String(err)}`, 'error');
      }
    })();
    return () => {
      mounted = false;
    };
  }, []);

  // Re-fetch tree when includePast toggles
  useEffect(() => {
    if (config) void refreshTree();
  }, [includePast]);

  const openFileRef = useRef<
    ((path: string, opts?: { split?: 'row' | 'column'; targetLine?: number; paneId?: string }) => void) | null
  >(null);

  // SSE live updates from external changes (Antigravity / Pickle / Git / MCP)
  useEffect(() => {
    return subscribeServerEvents({
      onVaultChanged: (ev) => {
        void refreshTree();
        void refreshGitStatus();
        setGraphVersion((v) => v + 1);
        for (const p of ev.modified || []) {
          setBuffers((prev) => {
            if (prev[p] && !prev[p].dirty) {
              void loadNote(p);
            }
            return prev;
          });
        }
      },
      onOpenNoteRequested: (ev) => {
        if (!ev?.path) return;
        openFileRef.current?.(ev.path, {
          targetLine: typeof ev.line === 'number' && ev.line > 0 ? ev.line : undefined,
          split: ev.split === 'row' || ev.split === 'column' ? ev.split : undefined,
        });
        notify(`외부 요청으로 열기: ${ev.path}`);
      },
      onProposalCreated: (ev) => {
        void refreshProposalsCount();
        notify(`수정 제안 도착 (${ev.source || 'mcp'}): ${ev.path} — Ctrl+Shift+R로 검수`);
      },
      onProposalUpdated: () => {
        void refreshProposalsCount();
      },
      onInboxSubmitted: (ev) => {
        setQueuedInboxCount((c) => c + 1);
        notify(`Inbox 등록 (${ev.plugin_id}): ${ev.filename}`);
      },
      onExamAnalyzed: (ev) => {
        void refreshReviewExamsCount();
        void refreshTree();
        notify(`시험지 분석 완료 (확인 필요): ${ev.filename} — Ctrl+Shift+R로 검수`);
      },
      onExamUpdated: () => {
        void refreshReviewExamsCount();
      },
      onHandoffChanged: (ev) => {
        void refreshReviewHandoffsCount();
        setHandoffVersion((v) => v + 1);
        if (ev.card?.status === '확인 필요' && ev.action !== 'deleted') {
          notify(`핸드오프 확인 필요: ${ev.card.title}`);
        }
      },
      onOfficeConverted: (ev) => {
        void refreshTree();
        notify(`문서 변환 완료: ${ev.filename}`);
      },
      onAutomationEvent: (ev) => {
        if (ev.kind === 'proposal_auto_approved') {
          void refreshProposalsCount();
          void refreshTree();
          notify(`저위험 제안 자동 승인: ${ev.target}`);
        } else if (ev.kind === 'exam_auto_approved') {
          void refreshReviewExamsCount();
          void refreshTree();
          notify(`시험지 자동 확정: ${ev.target}`);
        } else if (ev.kind === 'exam_analyzed') {
          void refreshReviewExamsCount();
          void refreshTree();
        } else if (ev.kind === 'office_converted') {
          void refreshTree();
        } else if (ev.kind === 'error') {
          notify(`자동화 오류 (${ev.target}): ${ev.detail}`, 'error');
        }
      },
    });
  }, [refreshTree, refreshGitStatus, refreshProposalsCount, refreshReviewExamsCount, refreshReviewHandoffsCount, loadNote, notify]);

  const openFile = useCallback(
    (path: string, opts?: { split?: 'row' | 'column'; targetLine?: number; paneId?: string }) => {
      const ext = path.toLowerCase().slice(path.lastIndexOf('.'));
      const kind: TabKind = ext === '.pdf' ? 'pdf' : /\.(png|jpe?g|webp|gif|svg)$/.test(ext) ? 'image' : 'markdown';
      const baseTitle = path.split('/').pop()?.replace(/\.md$/i, '') || path;

      if (kind === 'markdown') {
        void loadNote(path);
      }
      if (opts?.targetLine) {
        setJumpRequest({ path, line: opts.targetLine, nonce: Date.now() });
      }

      setRootPane((prev) => {
        const targetPaneId = opts?.paneId || activePaneId;
        if (opts?.split) {
          const newTab: WorkspaceTab = {
            id: uid('tab'),
            kind,
            path,
            title: baseTitle,
            viewMode: kind === 'markdown' ? 'live' : undefined,
            history: [{ kind, path, title: baseTitle }],
            historyIdx: 0,
          };
          const newLeaf: PaneLeaf = { type: 'leaf', id: uid('pane'), tabs: [newTab], activeTabId: newTab.id };
          setActivePaneId(newLeaf.id);
          return splitLeafNode(prev, targetPaneId, opts.split, newLeaf);
        }
        const leaf = findLeaf(prev, targetPaneId) || firstLeaf(prev);
        const existing = leaf.tabs.find((t) => t.kind === kind && t.path === path);
        if (existing) {
          setActivePaneId(leaf.id);
          return updateLeaf(prev, leaf.id, (l) => ({ ...l, activeTabId: existing.id }));
        }
        const newTab: WorkspaceTab = {
          id: uid('tab'),
          kind,
          path,
          title: baseTitle,
          viewMode: kind === 'markdown' ? 'live' : undefined,
          history: [{ kind, path, title: baseTitle }],
          historyIdx: 0,
        };
        setActivePaneId(leaf.id);
        return updateLeaf(prev, leaf.id, (l) => ({ ...l, tabs: [...l.tabs, newTab], activeTabId: newTab.id }));
      });
    },
    [activePaneId, loadNote]
  );

  useEffect(() => {
    openFileRef.current = openFile;
  }, [openFile]);

  const openSplitPair = useCallback(
    (leftPath: string, rightPath: string) => {
      const makeTab = (p: string): WorkspaceTab => {
        const ext = p.toLowerCase().slice(p.lastIndexOf('.'));
        const kind: TabKind = ext === '.pdf' ? 'pdf' : /\.(png|jpe?g|webp|gif|svg)$/.test(ext) ? 'image' : 'markdown';
        const title = p.split('/').pop()?.replace(/\.md$/i, '') || p;
        return {
          id: uid('tab'),
          kind,
          path: p,
          title,
          viewMode: kind === 'markdown' ? 'live' : undefined,
          history: [{ kind, path: p, title }],
          historyIdx: 0,
        };
      };
      if (leftPath.toLowerCase().endsWith('.md')) void loadNote(leftPath);
      if (rightPath.toLowerCase().endsWith('.md')) void loadNote(rightPath);

      const leftTab = makeTab(leftPath);
      const rightTab = makeTab(rightPath);
      const leftLeaf: PaneLeaf = { type: 'leaf', id: uid('pane'), tabs: [leftTab], activeTabId: leftTab.id };
      const rightLeaf: PaneLeaf = { type: 'leaf', id: uid('pane'), tabs: [rightTab], activeTabId: rightTab.id };
      setRootPane({
        type: 'split',
        id: uid('split'),
        direction: 'row',
        children: [leftLeaf, rightLeaf],
        ratio: 0.5,
      });
      setActivePaneId(rightLeaf.id);
    },
    [loadNote]
  );

  const openGraph3D = useCallback(
    (opts?: { split?: 'row' | 'column' }) => {
      setRootPane((prev) => {
        if (opts?.split) {
          const newTab: WorkspaceTab = {
            id: uid('tab'),
            kind: 'graph3d',
            title: '3D 그래프',
            history: [{ kind: 'graph3d', title: '3D 그래프' }],
            historyIdx: 0,
          };
          const newLeaf: PaneLeaf = { type: 'leaf', id: uid('pane'), tabs: [newTab], activeTabId: newTab.id };
          setActivePaneId(newLeaf.id);
          return splitLeafNode(prev, activePaneId, opts.split, newLeaf);
        }
        // Check if any pane already has graph3d
        const curLeaf = findLeaf(prev, activePaneId) || firstLeaf(prev);
        const existing = curLeaf.tabs.find((t) => t.kind === 'graph3d');
        if (existing) {
          return updateLeaf(prev, curLeaf.id, (l) => ({ ...l, activeTabId: existing.id }));
        }
        const newTab: WorkspaceTab = {
          id: uid('tab'),
          kind: 'graph3d',
          title: '3D 그래프',
          history: [{ kind: 'graph3d', title: '3D 그래프' }],
          historyIdx: 0,
        };
        return updateLeaf(prev, curLeaf.id, (l) => ({ ...l, tabs: [...l.tabs, newTab], activeTabId: newTab.id }));
      });
    },
    [activePaneId]
  );

  const openKanban = useCallback(
    (opts?: { split?: 'row' | 'column' }) => {
      setRootPane((prev) => {
        if (opts?.split) {
          const newTab: WorkspaceTab = {
            id: uid('tab'),
            kind: 'kanban',
            title: '핸드오프 칸반',
            history: [{ kind: 'kanban', title: '핸드오프 칸반' }],
            historyIdx: 0,
          };
          const newLeaf: PaneLeaf = { type: 'leaf', id: uid('pane'), tabs: [newTab], activeTabId: newTab.id };
          setActivePaneId(newLeaf.id);
          return splitLeafNode(prev, activePaneId, opts.split, newLeaf);
        }
        const curLeaf = findLeaf(prev, activePaneId) || firstLeaf(prev);
        const existing = curLeaf.tabs.find((t) => t.kind === 'kanban');
        if (existing) {
          return updateLeaf(prev, curLeaf.id, (l) => ({ ...l, activeTabId: existing.id }));
        }
        const newTab: WorkspaceTab = {
          id: uid('tab'),
          kind: 'kanban',
          title: '핸드오프 칸반',
          history: [{ kind: 'kanban', title: '핸드오프 칸반' }],
          historyIdx: 0,
        };
        return updateLeaf(prev, curLeaf.id, (l) => ({ ...l, tabs: [...l.tabs, newTab], activeTabId: newTab.id }));
      });
    },
    [activePaneId]
  );

  const openChronicle = useCallback(
    (opts?: { split?: 'row' | 'column' }) => {
      setRootPane((prev) => {
        if (opts?.split) {
          const newTab: WorkspaceTab = {
            id: uid('tab'),
            kind: 'chronicle',
            title: '의사결정 연대기',
            history: [{ kind: 'chronicle', title: '의사결정 연대기' }],
            historyIdx: 0,
          };
          const newLeaf: PaneLeaf = { type: 'leaf', id: uid('pane'), tabs: [newTab], activeTabId: newTab.id };
          setActivePaneId(newLeaf.id);
          return splitLeafNode(prev, activePaneId, opts.split, newLeaf);
        }
        const curLeaf = findLeaf(prev, activePaneId) || firstLeaf(prev);
        const existing = curLeaf.tabs.find((t) => t.kind === 'chronicle');
        if (existing) {
          return updateLeaf(prev, curLeaf.id, (l) => ({ ...l, activeTabId: existing.id }));
        }
        const newTab: WorkspaceTab = {
          id: uid('tab'),
          kind: 'chronicle',
          title: '의사결정 연대기',
          history: [{ kind: 'chronicle', title: '의사결정 연대기' }],
          historyIdx: 0,
        };
        return updateLeaf(prev, curLeaf.id, (l) => ({ ...l, tabs: [...l.tabs, newTab], activeTabId: newTab.id }));
      });
    },
    [activePaneId]
  );

  const createNewNote = useCallback(
    async (folder?: string) => {
      const curLeaf = findLeaf(rootPane, activePaneId) || firstLeaf(rootPane);
      const curTab = curLeaf.tabs.find((t) => t.id === curLeaf.activeTabId);
      const curNotePath = curTab?.kind === 'markdown' ? curTab.path || null : null;
      const parentOfActive =
        curNotePath && curNotePath.includes('/')
          ? curNotePath.slice(0, curNotePath.lastIndexOf('/'))
          : '';
      const targetFolder = folder !== undefined ? folder.replace(/^\/+|\/+$/g, '') : parentOfActive;
      const stamp = new Date().toISOString().slice(0, 10);
      const baseName = `새 노트 ${stamp}`;
      let rel = targetFolder ? `${targetFolder}/${baseName}.md` : `${baseName}.md`;
      let i = 1;
      const existing = new Set(files.map((f) => f.path.toLowerCase()));
      while (existing.has(rel.toLowerCase())) {
        rel = targetFolder ? `${targetFolder}/${baseName} (${i}).md` : `${baseName} (${i}).md`;
        i++;
      }
      try {
        await api.createNote(rel);
        await refreshTree();
        openFile(rel);
        notify(`새 노트 생성: ${rel}`);
      } catch (err) {
        notify(`노트 생성 실패: ${String(err)}`, 'error');
      }
    },
    [activePaneId, files, notify, openFile, refreshTree, rootPane]
  );

  const openWikilink = useCallback(
    async (rawTarget: string, opts?: { split?: 'row' | 'column' }) => {
      const cleaned = rawTarget.split('|')[0].split('#')[0].trim();
      if (!cleaned) return;
      const match = resolveVaultFile(cleaned, files);
      if (match) {
        openFile(match.path, opts);
        return;
      }
      const shouldCreate = await requestConfirm({
        title: '새 노트 만들기',
        message: `"${cleaned}" 노트가 아직 없습니다.\n지금 새로 만들까요?`,
        confirmLabel: '만들기',
      });
      if (shouldCreate) {
        const curLeaf = findLeaf(rootPane, activePaneId) || firstLeaf(rootPane);
        const curTab = curLeaf.tabs.find((t) => t.id === curLeaf.activeTabId);
        const curNotePath = curTab?.kind === 'markdown' ? curTab.path || null : null;
        const parentOfActive =
          curNotePath && curNotePath.includes('/')
            ? curNotePath.slice(0, curNotePath.lastIndexOf('/'))
            : '';
        const rel = cleaned.includes('/')
          ? cleaned.endsWith('.md')
            ? cleaned
            : `${cleaned}.md`
          : parentOfActive
            ? `${parentOfActive}/${cleaned}.md`
            : `${cleaned}.md`;
        try {
          await api.createNote(rel);
          await refreshTree();
          openFile(rel, opts);
          notify(`새 노트 생성: ${rel}`);
        } catch (err) {
          notify(`노트 생성 실패: ${String(err)}`, 'error');
        }
      }
    },
    [activePaneId, files, notify, openFile, refreshTree, requestConfirm, rootPane]
  );

  const closeTab = useCallback(
    (paneId: string, tabId: string) => {
      const targetLeaf = findLeaf(rootPane, paneId);
      const closingTab = targetLeaf?.tabs.find((t) => t.id === tabId);
      if (closingTab?.kind === 'markdown' && closingTab.path) {
        const p = closingTab.path;
        if (saveTimers.current[p] || buffers[p]?.dirty) {
          void forceSaveNote(p);
        }
      }
      setRootPane((prev) => {
        const leaf = findLeaf(prev, paneId);
        if (!leaf) return prev;
        const idx = leaf.tabs.findIndex((t) => t.id === tabId);
        if (idx === -1) return prev;
        const nextTabs = leaf.tabs.filter((t) => t.id !== tabId);
        if (nextTabs.length === 0) {
          const collapsed = removeLeafNode(prev, paneId);
          if (collapsed) {
            setActivePaneId(firstLeaf(collapsed).id);
            return collapsed;
          }
          return { ...leaf, tabs: [], activeTabId: null };
        }
        const nextActive = leaf.activeTabId === tabId ? nextTabs[Math.min(idx, nextTabs.length - 1)].id : leaf.activeTabId;
        return updateLeaf(prev, paneId, (l) => ({ ...l, tabs: nextTabs, activeTabId: nextActive }));
      });
    },
    [buffers, forceSaveNote, rootPane]
  );

  const moveTab = useCallback((fromPaneId: string, tabId: string, toPaneId: string, toIndex?: number) => {
    setRootPane((prev) => {
      const fromLeaf = findLeaf(prev, fromPaneId);
      const toLeaf = findLeaf(prev, toPaneId);
      if (!fromLeaf || !toLeaf) return prev;
      const fromIdx = fromLeaf.tabs.findIndex((t) => t.id === tabId);
      if (fromIdx === -1) return prev;
      const movingTab = fromLeaf.tabs[fromIdx];

      if (fromPaneId === toPaneId) {
        const len = fromLeaf.tabs.length;
        const target = toIndex === undefined ? len - 1 : Math.max(0, Math.min(len, toIndex));
        if (target === fromIdx || target === fromIdx + 1) return prev;
        const nextTabs = [...fromLeaf.tabs];
        nextTabs.splice(fromIdx, 1);
        const insertAt = target > fromIdx ? target - 1 : target;
        nextTabs.splice(insertAt, 0, movingTab);
        return updateLeaf(prev, fromPaneId, (l) => ({ ...l, tabs: nextTabs }));
      }

      const nextFromTabs = fromLeaf.tabs.filter((t) => t.id !== tabId);
      const insertAt = toIndex === undefined ? toLeaf.tabs.length : Math.max(0, Math.min(toLeaf.tabs.length, toIndex));
      const nextToTabs = [...toLeaf.tabs];
      nextToTabs.splice(insertAt, 0, movingTab);

      let nextTree = updateLeaf(prev, toPaneId, (l) => ({
        ...l,
        tabs: nextToTabs,
        activeTabId: movingTab.id,
      }));
      if (nextFromTabs.length === 0) {
        const collapsed = removeLeafNode(nextTree, fromPaneId);
        if (collapsed) {
          nextTree = collapsed;
        } else {
          nextTree = updateLeaf(nextTree, fromPaneId, (l) => ({ ...l, tabs: [], activeTabId: null }));
        }
      } else {
        const nextFromActive =
          fromLeaf.activeTabId === tabId
            ? nextFromTabs[Math.min(fromIdx, nextFromTabs.length - 1)].id
            : fromLeaf.activeTabId;
        nextTree = updateLeaf(nextTree, fromPaneId, (l) => ({
          ...l,
          tabs: nextFromTabs,
          activeTabId: nextFromActive,
        }));
      }
      setActivePaneId(toPaneId);
      return nextTree;
    });
  }, []);

  const activateTab = useCallback((paneId: string, tabId: string) => {
    setActivePaneId(paneId);
    setRootPane((prev) => updateLeaf(prev, paneId, (l) => ({ ...l, activeTabId: tabId })));
  }, []);

  const cycleTab = useCallback(
    (dir: 1 | -1) => {
      const leaf = findLeaf(rootPane, activePaneId);
      if (!leaf || leaf.tabs.length < 2) return;
      const curIdx = leaf.tabs.findIndex((t) => t.id === leaf.activeTabId);
      const nextIdx = (curIdx + dir + leaf.tabs.length) % leaf.tabs.length;
      activateTab(activePaneId, leaf.tabs[nextIdx].id);
    },
    [activePaneId, activateTab, rootPane]
  );

  const setTabViewMode = useCallback((paneId: string, tabId: string, mode: EditorViewMode) => {
    setRootPane((prev) =>
      updateLeaf(prev, paneId, (l) => ({
        ...l,
        tabs: l.tabs.map((t) => (t.id === tabId ? { ...t, viewMode: mode } : t)),
      }))
    );
  }, []);

  const splitPane = useCallback(
    (paneId: string, direction: 'row' | 'column') => {
      const leaf = findLeaf(rootPane, paneId);
      const active = leaf?.tabs.find((t) => t.id === leaf.activeTabId);
      const cloneTab: WorkspaceTab | null = active
        ? { ...active, id: uid('tab'), history: [...active.history] }
        : null;
      const newLeaf: PaneLeaf = {
        type: 'leaf',
        id: uid('pane'),
        tabs: cloneTab ? [cloneTab] : [],
        activeTabId: cloneTab ? cloneTab.id : null,
      };
      setActivePaneId(newLeaf.id);
      setRootPane((prev) => splitLeafNode(prev, paneId, direction, newLeaf));
    },
    [rootPane]
  );

  const resizeSplit = useCallback((splitId: string, ratio: number) => {
    setRootPane((prev) => updateSplitRatio(prev, splitId, ratio));
  }, []);

  const navigateHistory = useCallback(
    (dir: -1 | 1) => {
      const hist = navHistoryRef.current;
      const nextIdx = hist.idx + dir;
      if (nextIdx < 0 || nextIdx >= hist.entries.length) return;
      const targetPath = hist.entries[nextIdx];
      hist.idx = nextIdx;
      isNavJumpRef.current = true;
      openFile(targetPath);
    },
    [openFile]
  );

  const deleteVaultEntry = useCallback(
    async (path: string): Promise<boolean> => {
      const fileName = path.split('/').pop() || path;
      const confirmed = await requestConfirm({
        title: '파일 삭제 (휴지통 이동)',
        message: `"${fileName}" 파일을 휴지통으로 이동할까요?\n나중에 휴지통(또는 .trash 폴더)에서 복구할 수 있습니다.`,
        confirmLabel: '삭제',
        danger: true,
      });
      if (!confirmed) return false;
      const timer = saveTimers.current[path];
      if (timer) {
        window.clearTimeout(timer);
        delete saveTimers.current[path];
      }
      try {
        if (isDesktopApp() && window.stratum?.trashFile) {
          const res = await trashFile(path);
          if (!res.ok) {
            notify(`삭제 실패: ${res.error || '알 수 없는 오류'}`, 'error');
            return false;
          }
        } else {
          await api.deleteEntry(path);
        }
        const stripTabs = (node: PaneNode): PaneNode | null => {
          if (node.type === 'leaf') {
            const nextTabs = node.tabs.filter((t) => t.path !== path);
            if (nextTabs.length === node.tabs.length) return node;
            const nextActive = nextTabs.some((t) => t.id === node.activeTabId)
              ? node.activeTabId
              : (nextTabs[nextTabs.length - 1]?.id ?? null);
            return { ...node, tabs: nextTabs, activeTabId: nextActive };
          }
          const left = stripTabs(node.children[0]);
          const right = stripTabs(node.children[1]);
          if (!left) return right;
          if (!right) return left;
          return { ...node, children: [left, right] };
        };
        setRootPane((prev) => stripTabs(prev) || createEmptyLeaf());
        setBuffers((prev) => {
          const next = { ...prev };
          delete next[path];
          return next;
        });
        await refreshTree();
        setGraphVersion((v) => v + 1);
        notify(`휴지통으로 이동: ${fileName}`);
        return true;
      } catch (err) {
        notify(`삭제 실패: ${String(err)}`, 'error');
        return false;
      }
    },
    [notify, refreshTree, requestConfirm]
  );

  const renameVaultEntry = useCallback(
    async (oldPath: string, newPath: string) => {
      const updateLinks = config?.alwaysUpdateLinks ?? true;
      const res = await api.renameEntry(oldPath, newPath, updateLinks);
      const newTitle = res.new_path.split('/').pop()?.replace(/\.md$/i, '') || res.new_path;
      // Update open tabs and buffers
      const replaceTabs = (node: PaneNode): PaneNode => {
        if (node.type === 'leaf') {
          return {
            ...node,
            tabs: node.tabs.map((t) =>
              t.path === res.old_path ? { ...t, path: res.new_path, title: newTitle } : t
            ),
          };
        }
        return { ...node, children: [replaceTabs(node.children[0]), replaceTabs(node.children[1])] };
      };
      setRootPane(replaceTabs);
      setBuffers((prev) => {
        const next = { ...prev };
        if (next[res.old_path]) {
          delete next[res.old_path];
        }
        return next;
      });
      await refreshTree();
      if (res.new_path.toLowerCase().endsWith('.md')) {
        await loadNote(res.new_path, true);
      }
      for (const updated of res.updated_links_files) {
        if (buffers[updated]) await loadNote(updated, true);
      }
      setGraphVersion((v) => v + 1);
      const linkMsg = res.updated_links_files.length ? ` · 위키링크 ${res.updated_links_files.length}개 문서 자동 갱신` : '';
      notify(`이름 변경 완료: ${newTitle}${linkMsg}`);
    },
    [buffers, config?.alwaysUpdateLinks, loadNote, notify, refreshTree]
  );

  const archiveVaultNote = useCallback(
    async (path: string, reason: string, mode: 'snapshot' | 'move') => {
      const res = await api.archiveNote(path, reason, mode);
      notify(`past/ 아카이빙 완료: ${res.archive_path}`);
      if (mode === 'move') {
        await refreshTree();
        setGraphVersion((v) => v + 1);
      }
    },
    [notify, refreshTree]
  );

  const activePane = findLeaf(rootPane, activePaneId) || firstLeaf(rootPane);
  const activeTab = activePane.tabs.find((t) => t.id === activePane.activeTabId) || null;
  const activeNotePath = activeTab?.kind === 'markdown' ? activeTab.path || null : null;

  useEffect(() => {
    if (activeNotePath) {
      setLastMarkdownPath(activeNotePath);
      if (isNavJumpRef.current) {
        isNavJumpRef.current = false;
      } else {
        const hist = navHistoryRef.current;
        if (hist.entries[hist.idx] !== activeNotePath) {
          const sliced = hist.entries.slice(0, hist.idx + 1);
          sliced.push(activeNotePath);
          if (sliced.length > 50) sliced.shift();
          navHistoryRef.current = { entries: sliced, idx: sliced.length - 1 };
        }
      }
    }
  }, [activeNotePath]);

  useEffect(() => {
    const onBeforeUnload = () => {
      for (const [p, buf] of Object.entries(buffers)) {
        if (saveTimers.current[p] || buf.dirty) {
          void forceSaveNote(p);
        }
      }
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [buffers, forceSaveNote]);

  const hasOpenMarkdownPath = (node: PaneNode, target: string): boolean => {
    if (node.type === 'leaf') return node.tabs.some((t) => t.kind === 'markdown' && t.path === target);
    return hasOpenMarkdownPath(node.children[0], target) || hasOpenMarkdownPath(node.children[1], target);
  };
  const inspectedNotePath =
    activeNotePath ?? (lastMarkdownPath && hasOpenMarkdownPath(rootPane, lastMarkdownPath) ? lastMarkdownPath : null);

  const jumpToLine = useCallback(
    (line: number) => {
      if (activeNotePath) {
        setJumpRequest({ path: activeNotePath, line, nonce: Date.now() });
      }
    },
    [activeNotePath]
  );

  const insertTextIntoActiveEditor = useCallback(
    (text: string) => {
      if (!activeNotePath) {
        notify('열려 있는 마크다운 노트가 없습니다.', 'error');
        return;
      }
      setEditorInsertRequest({ path: activeNotePath, text, nonce: Date.now() });
    },
    [activeNotePath, notify]
  );

  // Global keyboard shortcuts (Obsidian 1.13.7 spec)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey;
      const key = e.key.toLowerCase();

      if (mod && key === 'o') {
        e.preventDefault();
        setModal((m) => (m === 'switcher' ? null : 'switcher'));
      } else if (mod && key === 'p') {
        e.preventDefault();
        setModal((m) => (m === 'palette' ? null : 'palette'));
      } else if (e.altKey && e.key === 'ArrowLeft') {
        e.preventDefault();
        navigateHistory(-1);
      } else if (e.altKey && e.key === 'ArrowRight') {
        e.preventDefault();
        navigateHistory(1);
      } else if (mod && e.altKey && key === 'l') {
        e.preventDefault();
        setLeftOpen((v) => !v);
      } else if (mod && e.altKey && key === 'r') {
        e.preventDefault();
        setRightOpen((v) => !v);
      } else if (mod && e.shiftKey && key === 'f') {
        e.preventDefault();
        setLeftOpen(true);
        setLeftMode('search');
      } else if (mod && e.shiftKey && key === 'r') {
        e.preventDefault();
        setModal((m) => (m === 'proposals' ? null : 'proposals'));
      } else if (mod && key === 'e') {
        e.preventDefault();
        if (activeTab?.kind === 'markdown') {
          const order: EditorViewMode[] = ['live', 'reading', 'source'];
          const cur = activeTab.viewMode || 'live';
          const next = order[(order.indexOf(cur) + 1) % order.length];
          setTabViewMode(activePane.id, activeTab.id, next);
        }
      } else if (mod && key === 'n') {
        e.preventDefault();
        void createNewNote();
      } else if (mod && key === 'w') {
        e.preventDefault();
        if (activeTab) closeTab(activePane.id, activeTab.id);
      } else if (mod && key === 'tab') {
        e.preventDefault();
        cycleTab(e.shiftKey ? -1 : 1);
      } else if (mod && key === '\\') {
        e.preventDefault();
        splitPane(activePane.id, 'row');
      } else if (mod && key === 'g') {
        e.preventDefault();
        openGraph3D();
      } else if (mod && key === ',') {
        e.preventDefault();
        setModal((m) => (m === 'settings' ? null : 'settings'));
      } else if (mod && key === 's') {
        e.preventDefault();
        if (activeNotePath) {
          void forceSaveNote(activeNotePath).then(() => notify('저장 및 동기화 완료'));
        }
      } else if (e.key === 'Escape') {
        setModal(null);
        setTimelineTarget(null);
        setHoverPreview(null);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [activeNotePath, activePane.id, activeTab, closeTab, createNewNote, cycleTab, forceSaveNote, navigateHistory, notify, openGraph3D, setTabViewMode, splitPane]);

  const coreValue = useMemo<WorkspaceCoreContextValue>(
    () => ({
      config,
      tree,
      files,
      theme,
      setTheme,
      palette,
      setPalette,
      readableLineLength,
      setReadableLineLength,
      includePast,
      setIncludePast,
      leftOpen,
      setLeftOpen,
      leftMode,
      setLeftMode,
      leftWidth,
      setLeftWidth,
      rightOpen,
      setRightOpen,
      rightMode,
      setRightMode,
      rightWidth,
      setRightWidth,
      rootPane,
      activePaneId,
      setActivePaneId,
      activeTab,
      activeNotePath,
      inspectedNotePath,
      openFile,
      openSplitPair,
      openWikilink,
      openGraph3D,
      openKanban,
      openChronicle,
      closeTab,
      moveTab,
      activateTab,
      cycleTab,
      setTabViewMode,
      splitPane,
      resizeSplit,
      navigateHistory,
      jumpToLine,
      jumpRequest,
      loadNote,
      updateNoteDraft,
      forceSaveNote,
      insertTextIntoActiveEditor,
      editorInsertRequest,
      createNewNote,
      renameVaultEntry,
      deleteVaultEntry,
      archiveVaultNote,
      refreshTree,
      refreshGitStatus,
      gitStatus,
      syncStatus,
      pendingProposalsCount,
      refreshProposalsCount,
      reviewExamsCount,
      refreshReviewExamsCount,
      reviewHandoffsCount,
      refreshReviewHandoffsCount,
      handoffVersion,
      queuedInboxCount,
      automationEnabled,
      setAutomationEnabled,
      plugins,
      refreshPlugins,
      enabledPlugins,
      isPluginEnabled,
      hasUiContribution,
      hasInboxContribution,
      setPluginEnabledLocal,
      graphHighlightPaths,
      setGraphHighlightPaths,
      graphVersion,
      searchSeedQuery,
      setSearchSeedQuery,
      modal,
      setModal,
      proposalSection,
      setProposalSection,
      openReviewModal,
      dialogState,
      resolveDialog,
      requestInput,
      requestConfirm,
      timelineTarget,
      setTimelineTarget,
      hoverPreview,
      setHoverPreview,
      scheduleCloseHoverPreview,
      cancelCloseHoverPreview,
      toasts,
      notify,
      dismissToast,
    }),
    [
      config,
      tree,
      files,
      theme,
      setTheme,
      palette,
      setPalette,
      readableLineLength,
      setReadableLineLength,
      includePast,
      setIncludePast,
      leftOpen,
      leftMode,
      leftWidth,
      rightOpen,
      rightMode,
      rightWidth,
      rootPane,
      activePaneId,
      activeTab,
      activeNotePath,
      inspectedNotePath,
      openFile,
      openSplitPair,
      openWikilink,
      openGraph3D,
      openKanban,
      openChronicle,
      closeTab,
      moveTab,
      activateTab,
      cycleTab,
      setTabViewMode,
      splitPane,
      resizeSplit,
      navigateHistory,
      jumpToLine,
      jumpRequest,
      loadNote,
      updateNoteDraft,
      forceSaveNote,
      insertTextIntoActiveEditor,
      editorInsertRequest,
      createNewNote,
      renameVaultEntry,
      deleteVaultEntry,
      archiveVaultNote,
      refreshTree,
      refreshGitStatus,
      gitStatus,
      syncStatus,
      pendingProposalsCount,
      refreshProposalsCount,
      reviewExamsCount,
      refreshReviewExamsCount,
      reviewHandoffsCount,
      refreshReviewHandoffsCount,
      handoffVersion,
      queuedInboxCount,
      automationEnabled,
      plugins,
      refreshPlugins,
      enabledPlugins,
      isPluginEnabled,
      hasUiContribution,
      hasInboxContribution,
      setPluginEnabledLocal,
      graphHighlightPaths,
      graphVersion,
      searchSeedQuery,
      modal,
      proposalSection,
      openReviewModal,
      dialogState,
      resolveDialog,
      requestInput,
      requestConfirm,
      timelineTarget,
      hoverPreview,
      scheduleCloseHoverPreview,
      cancelCloseHoverPreview,
      toasts,
      notify,
      dismissToast,
    ]
  );

  return (
    <WorkspaceCoreContext.Provider value={coreValue}>
      <NoteBuffersContext.Provider value={buffers}>{children}</NoteBuffersContext.Provider>
    </WorkspaceCoreContext.Provider>
  );
}

export function useWorkspaceCore(): WorkspaceCoreContextValue {
  const ctx = useContext(WorkspaceCoreContext);
  if (!ctx) throw new Error('useWorkspaceCore must be used inside WorkspaceProvider');
  return ctx;
}

export function useNoteBuffers(): Record<string, NoteBufferState> {
  return useContext(NoteBuffersContext);
}

export function useWorkspace(): WorkspaceContextValue {
  const core = useWorkspaceCore();
  const buffers = useNoteBuffers();
  return useMemo(() => ({ ...core, buffers }), [core, buffers]);
}
