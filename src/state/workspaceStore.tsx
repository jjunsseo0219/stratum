import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { api, subscribeServerEvents } from '../api/client';
import type {
  EditorViewMode,
  GitStatusResponse,
  LeftPanelMode,
  NoteDetail,
  ObsidianConfig,
  PaletteId,
  PaneNode,
  PluginManifestSummary,
  RightPanelMode,
  SyncStatus,
  TimelineEvent,
  VaultFileNode,
  VaultTreeResponse,
  WorkspaceTab,
} from '../types/vault';
import { firstLeaf, uid, updateLeaf } from './hooks/paneTree';
import {
  useWorkspaceDialogs,
  type ActiveModal,
  type ConfirmDialogRequest,
  type DialogRequest,
  type HoverPreviewState,
  type InputDialogRequest,
  type ReviewSection,
  type ToastMsg,
} from './hooks/useWorkspaceDialogs';
import { useWorkspaceNotes, type NoteBufferState } from './hooks/useWorkspaceNotes';
import { useWorkspacePlugins } from './hooks/useWorkspacePlugins';
import { useWorkspacePreferences } from './hooks/useWorkspacePreferences';
import { useWorkspaceTabs } from './hooks/useWorkspaceTabs';
import { useWorkspaceVault } from './hooks/useWorkspaceVault';

export type {
  ActiveModal,
  ConfirmDialogRequest,
  DialogRequest,
  HoverPreviewState,
  InputDialogRequest,
  NoteBufferState,
  ReviewSection,
  ToastMsg,
};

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

type WorkspaceCoreContextValue = Omit<WorkspaceContextValue, 'buffers'>;

const WorkspaceCoreContext = createContext<WorkspaceCoreContextValue | null>(null);
const NoteBuffersContext = createContext<Record<string, NoteBufferState>>({});

export function WorkspaceProvider({ children }: { children: React.ReactNode }) {
  const prefs = useWorkspacePreferences();
  const dialogs = useWorkspaceDialogs();
  const pluginsState = useWorkspacePlugins();

  const [graphHighlightPaths, setGraphHighlightPaths] = useState<string[]>([]);
  const [graphVersion, setGraphVersion] = useState(0);
  const [searchSeedQuery, setSearchSeedQuery] = useState('');
  const bumpGraphVersion = useCallback(() => setGraphVersion((v) => v + 1), []);

  const refreshGitStatusRef = useRef<() => Promise<void>>(async () => {});
  const refreshHealthRef = useRef<() => Promise<void>>(async () => {});
  const stableRefreshGitStatus = useCallback(() => refreshGitStatusRef.current(), []);
  const stableRefreshHealth = useCallback(() => refreshHealthRef.current(), []);

  const notes = useWorkspaceNotes({
    notify: dialogs.notify,
    refreshGitStatus: stableRefreshGitStatus,
    refreshHealth: stableRefreshHealth,
    onGraphChanged: bumpGraphVersion,
  });

  const tabs = useWorkspaceTabs({
    buffers: notes.buffers,
    saveTimers: notes.saveTimers,
    loadNote: notes.loadNote,
    forceSaveNote: notes.forceSaveNote,
    notify: dialogs.notify,
  });

  const vault = useWorkspaceVault({
    includePast: prefs.includePast,
    rootPane: tabs.rootPane,
    setRootPane: tabs.setRootPane,
    activePaneId: tabs.activePaneId,
    buffers: notes.buffers,
    setBuffers: notes.setBuffers,
    saveTimers: notes.saveTimers,
    loadNote: notes.loadNote,
    openFile: tabs.openFile,
    notify: dialogs.notify,
    requestConfirm: dialogs.requestConfirm,
    onGraphChanged: bumpGraphVersion,
  });

  refreshGitStatusRef.current = vault.refreshGitStatus;
  refreshHealthRef.current = vault.refreshHealth;

  // Initial load
  useEffect(() => {
    let mounted = true;
    (async () => {
      try {
        const [cfg, t] = await Promise.all([api.config(), api.tree(prefs.includePast)]);
        if (!mounted) return;
        vault.setConfig(cfg);
        if (!prefs.hasSavedThemeRef.current) prefs.setThemeState(cfg.theme);
        if (!prefs.hasSavedReadableRef.current) prefs.setReadableLineLengthState(cfg.readableLineLength);
        vault.setTree(t);
        void vault.refreshGitStatus();
        void vault.refreshHealth();
        void api
          .plugins()
          .then((res) => {
            if (!mounted) return;
            pluginsState.applyPluginsList(res.plugins || []);
          })
          .catch(() => {
            // keep default visibility if plugins endpoint is unavailable
          });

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
          tabs.setRootPane((prev) =>
            updateLeaf(prev, firstLeaf(prev).id, (leaf) => ({
              ...leaf,
              tabs: [homeTab],
              activeTabId: homeTab.id,
            }))
          );
          void notes.loadNote(home.path);
        }
      } catch (err) {
        dialogs.notify(`백엔드 연결 대기 중: ${String(err)}`, 'error');
      }
    })();
    return () => {
      mounted = false;
    };
  }, []);

  // Re-fetch tree when includePast toggles
  useEffect(() => {
    if (vault.config) void vault.refreshTree();
  }, [prefs.includePast]);

  const openFileRef = useRef(tabs.openFile);
  useEffect(() => {
    openFileRef.current = tabs.openFile;
  }, [tabs.openFile]);

  // SSE live updates from external changes (Git / MCP / Automation)
  useEffect(() => {
    return subscribeServerEvents({
      onVaultChanged: (ev) => {
        void vault.refreshTree();
        void vault.refreshGitStatus();
        bumpGraphVersion();
        for (const p of ev.modified || []) {
          notes.setBuffers((prev) => {
            if (prev[p] && !prev[p].dirty) {
              void notes.loadNote(p);
            }
            return prev;
          });
        }
      },
      onOpenNoteRequested: (ev) => {
        if (!ev?.path) return;
        openFileRef.current(ev.path, {
          targetLine: typeof ev.line === 'number' && ev.line > 0 ? ev.line : undefined,
          split: ev.split === 'row' || ev.split === 'column' ? ev.split : undefined,
        });
        dialogs.notify(`외부 요청으로 열기: ${ev.path}`);
      },
      onProposalCreated: (ev) => {
        void vault.refreshProposalsCount();
        dialogs.notify(`수정 제안 도착 (${ev.source || 'mcp'}): ${ev.path} — Ctrl+Shift+R로 검수`);
      },
      onProposalUpdated: () => {
        void vault.refreshProposalsCount();
      },
      onInboxSubmitted: (ev) => {
        vault.setQueuedInboxCount((c) => c + 1);
        dialogs.notify(`Inbox 등록 (${ev.plugin_id}): ${ev.filename}`);
      },
      onExamAnalyzed: (ev) => {
        void vault.refreshReviewExamsCount();
        void vault.refreshTree();
        dialogs.notify(`시험지 분석 완료 (확인 필요): ${ev.filename} — Ctrl+Shift+R로 검수`);
      },
      onExamUpdated: () => {
        void vault.refreshReviewExamsCount();
      },
      onHandoffChanged: (ev) => {
        void vault.refreshReviewHandoffsCount();
        vault.setHandoffVersion((v) => v + 1);
        if (ev.card?.status === '확인 필요' && ev.action !== 'deleted') {
          dialogs.notify(`핸드오프 확인 필요: ${ev.card.title}`);
        }
      },
      onOfficeConverted: (ev) => {
        void vault.refreshTree();
        dialogs.notify(`문서 변환 완료: ${ev.filename}`);
      },
      onAutomationEvent: (ev) => {
        if (ev.kind === 'proposal_auto_approved') {
          void vault.refreshProposalsCount();
          void vault.refreshTree();
          dialogs.notify(`저위험 제안 자동 승인: ${ev.target}`);
        } else if (ev.kind === 'exam_auto_approved') {
          void vault.refreshReviewExamsCount();
          void vault.refreshTree();
          dialogs.notify(`시험지 자동 확정: ${ev.target}`);
        } else if (ev.kind === 'exam_analyzed') {
          void vault.refreshReviewExamsCount();
          void vault.refreshTree();
        } else if (ev.kind === 'office_converted') {
          void vault.refreshTree();
        } else if (ev.kind === 'error') {
          dialogs.notify(`자동화 오류 (${ev.target}): ${ev.detail}`, 'error');
        }
      },
    });
  }, [
    vault.refreshTree,
    vault.refreshGitStatus,
    vault.refreshProposalsCount,
    vault.refreshReviewExamsCount,
    vault.refreshReviewHandoffsCount,
    notes.loadNote,
    dialogs.notify,
    bumpGraphVersion,
  ]);

  // Global keyboard shortcuts (Obsidian 1.13.7 spec)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey;
      const key = e.key.toLowerCase();

      if (mod && key === 'o') {
        e.preventDefault();
        dialogs.setModal((m) => (m === 'switcher' ? null : 'switcher'));
      } else if (mod && key === 'p') {
        e.preventDefault();
        dialogs.setModal((m) => (m === 'palette' ? null : 'palette'));
      } else if (e.altKey && e.key === 'ArrowLeft') {
        e.preventDefault();
        tabs.navigateHistory(-1);
      } else if (e.altKey && e.key === 'ArrowRight') {
        e.preventDefault();
        tabs.navigateHistory(1);
      } else if (mod && e.altKey && key === 'l') {
        e.preventDefault();
        prefs.setLeftOpen((v) => !v);
      } else if (mod && e.altKey && key === 'r') {
        e.preventDefault();
        prefs.setRightOpen((v) => !v);
      } else if (mod && e.shiftKey && key === 'f') {
        e.preventDefault();
        prefs.setLeftOpen(true);
        prefs.setLeftMode('search');
      } else if (mod && e.shiftKey && key === 'r') {
        e.preventDefault();
        dialogs.setModal((m) => (m === 'proposals' ? null : 'proposals'));
      } else if (mod && key === 'e') {
        e.preventDefault();
        if (tabs.activeTab?.kind === 'markdown') {
          const order: EditorViewMode[] = ['live', 'reading', 'source'];
          const cur = tabs.activeTab.viewMode || 'live';
          const next = order[(order.indexOf(cur) + 1) % order.length];
          tabs.setTabViewMode(tabs.activePane.id, tabs.activeTab.id, next);
        }
      } else if (mod && key === 'n') {
        e.preventDefault();
        void vault.createNewNote();
      } else if (mod && key === 'w') {
        e.preventDefault();
        if (tabs.activeTab) tabs.closeTab(tabs.activePane.id, tabs.activeTab.id);
      } else if (mod && key === 'tab') {
        e.preventDefault();
        tabs.cycleTab(e.shiftKey ? -1 : 1);
      } else if (mod && key === '\\') {
        e.preventDefault();
        tabs.splitPane(tabs.activePane.id, 'row');
      } else if (mod && key === 'g') {
        e.preventDefault();
        tabs.openGraph3D();
      } else if (mod && key === ',') {
        e.preventDefault();
        dialogs.setModal((m) => (m === 'settings' ? null : 'settings'));
      } else if (mod && key === 's') {
        e.preventDefault();
        if (tabs.activeNotePath) {
          void notes.forceSaveNote(tabs.activeNotePath).then(() => dialogs.notify('저장 및 동기화 완료'));
        }
      } else if (e.key === 'Escape') {
        dialogs.setModal(null);
        dialogs.setTimelineTarget(null);
        dialogs.setHoverPreview(null);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [
    tabs.activeNotePath,
    tabs.activePane.id,
    tabs.activeTab,
    tabs.closeTab,
    vault.createNewNote,
    tabs.cycleTab,
    notes.forceSaveNote,
    tabs.navigateHistory,
    dialogs.notify,
    tabs.openGraph3D,
    tabs.setTabViewMode,
    tabs.splitPane,
  ]);

  const coreValue = useMemo<WorkspaceCoreContextValue>(
    () => ({
      config: vault.config,
      tree: vault.tree,
      files: vault.files,
      theme: prefs.theme,
      setTheme: prefs.setTheme,
      palette: prefs.palette,
      setPalette: prefs.setPalette,
      readableLineLength: prefs.readableLineLength,
      setReadableLineLength: prefs.setReadableLineLength,
      includePast: prefs.includePast,
      setIncludePast: prefs.setIncludePast,
      leftOpen: prefs.leftOpen,
      setLeftOpen: prefs.setLeftOpen,
      leftMode: prefs.leftMode,
      setLeftMode: prefs.setLeftMode,
      leftWidth: prefs.leftWidth,
      setLeftWidth: prefs.setLeftWidth,
      rightOpen: prefs.rightOpen,
      setRightOpen: prefs.setRightOpen,
      rightMode: prefs.rightMode,
      setRightMode: prefs.setRightMode,
      rightWidth: prefs.rightWidth,
      setRightWidth: prefs.setRightWidth,
      rootPane: tabs.rootPane,
      activePaneId: tabs.activePaneId,
      setActivePaneId: tabs.setActivePaneId,
      activeTab: tabs.activeTab,
      activeNotePath: tabs.activeNotePath,
      inspectedNotePath: tabs.inspectedNotePath,
      openFile: tabs.openFile,
      openSplitPair: tabs.openSplitPair,
      openWikilink: vault.openWikilink,
      openGraph3D: tabs.openGraph3D,
      openKanban: tabs.openKanban,
      openChronicle: tabs.openChronicle,
      closeTab: tabs.closeTab,
      moveTab: tabs.moveTab,
      activateTab: tabs.activateTab,
      cycleTab: tabs.cycleTab,
      setTabViewMode: tabs.setTabViewMode,
      splitPane: tabs.splitPane,
      resizeSplit: tabs.resizeSplit,
      navigateHistory: tabs.navigateHistory,
      jumpToLine: tabs.jumpToLine,
      jumpRequest: tabs.jumpRequest,
      loadNote: notes.loadNote,
      updateNoteDraft: notes.updateNoteDraft,
      forceSaveNote: notes.forceSaveNote,
      insertTextIntoActiveEditor: tabs.insertTextIntoActiveEditor,
      editorInsertRequest: tabs.editorInsertRequest,
      createNewNote: vault.createNewNote,
      renameVaultEntry: vault.renameVaultEntry,
      deleteVaultEntry: vault.deleteVaultEntry,
      archiveVaultNote: vault.archiveVaultNote,
      refreshTree: vault.refreshTree,
      refreshGitStatus: vault.refreshGitStatus,
      gitStatus: vault.gitStatus,
      syncStatus: vault.syncStatus,
      pendingProposalsCount: vault.pendingProposalsCount,
      refreshProposalsCount: vault.refreshProposalsCount,
      reviewExamsCount: vault.reviewExamsCount,
      refreshReviewExamsCount: vault.refreshReviewExamsCount,
      reviewHandoffsCount: vault.reviewHandoffsCount,
      refreshReviewHandoffsCount: vault.refreshReviewHandoffsCount,
      handoffVersion: vault.handoffVersion,
      queuedInboxCount: vault.queuedInboxCount,
      automationEnabled: vault.automationEnabled,
      setAutomationEnabled: vault.setAutomationEnabled,
      plugins: pluginsState.plugins,
      refreshPlugins: pluginsState.refreshPlugins,
      enabledPlugins: pluginsState.enabledPlugins,
      isPluginEnabled: pluginsState.isPluginEnabled,
      hasUiContribution: pluginsState.hasUiContribution,
      hasInboxContribution: pluginsState.hasInboxContribution,
      setPluginEnabledLocal: pluginsState.setPluginEnabledLocal,
      graphHighlightPaths,
      setGraphHighlightPaths,
      graphVersion,
      searchSeedQuery,
      setSearchSeedQuery,
      modal: dialogs.modal,
      setModal: dialogs.setModal,
      proposalSection: dialogs.proposalSection,
      setProposalSection: dialogs.setProposalSection,
      openReviewModal: dialogs.openReviewModal,
      dialogState: dialogs.dialogState,
      resolveDialog: dialogs.resolveDialog,
      requestInput: dialogs.requestInput,
      requestConfirm: dialogs.requestConfirm,
      timelineTarget: dialogs.timelineTarget,
      setTimelineTarget: dialogs.setTimelineTarget,
      hoverPreview: dialogs.hoverPreview,
      setHoverPreview: dialogs.setHoverPreview,
      scheduleCloseHoverPreview: dialogs.scheduleCloseHoverPreview,
      cancelCloseHoverPreview: dialogs.cancelCloseHoverPreview,
      toasts: dialogs.toasts,
      notify: dialogs.notify,
      dismissToast: dialogs.dismissToast,
    }),
    [
      vault,
      prefs,
      tabs,
      notes.loadNote,
      notes.updateNoteDraft,
      notes.forceSaveNote,
      pluginsState,
      graphHighlightPaths,
      graphVersion,
      searchSeedQuery,
      dialogs,
    ]
  );

  return (
    <WorkspaceCoreContext.Provider value={coreValue}>
      <NoteBuffersContext.Provider value={notes.buffers}>{children}</NoteBuffersContext.Provider>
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
