import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { EditorViewMode, NoteDetail, PaneLeaf, PaneNode, TabKind, WorkspaceTab } from '../../types/vault';
import {
  createEmptyLeaf,
  findLeaf,
  firstLeaf,
  hasOpenMarkdownPath,
  removeLeafNode,
  splitLeafNode,
  uid,
  updateLeaf,
  updateSplitRatio,
} from './paneTree';
import type { NoteBufferState } from './useWorkspaceNotes';

interface UseWorkspaceTabsOptions {
  buffers: Record<string, NoteBufferState>;
  saveTimers: React.MutableRefObject<Record<string, number>>;
  loadNote: (path: string, force?: boolean) => Promise<NoteDetail | null>;
  forceSaveNote: (path: string) => Promise<void>;
  notify: (text: string, kind?: 'info' | 'error') => void;
}

export function useWorkspaceTabs({
  buffers,
  saveTimers,
  loadNote,
  forceSaveNote,
  notify,
}: UseWorkspaceTabsOptions) {
  const initialLeaf = useMemo(() => createEmptyLeaf(), []);
  const [rootPane, setRootPane] = useState<PaneNode>(initialLeaf);
  const [activePaneId, setActivePaneId] = useState<string>(initialLeaf.id);
  const [jumpRequest, setJumpRequest] = useState<{ path: string; line: number; nonce: number } | null>(null);
  const [editorInsertRequest, setEditorInsertRequest] = useState<{
    path: string;
    text: string;
    nonce: number;
  } | null>(null);
  const [lastMarkdownPath, setLastMarkdownPath] = useState<string | null>(null);

  const navHistoryRef = useRef<{ entries: string[]; idx: number }>({ entries: [], idx: -1 });
  const isNavJumpRef = useRef(false);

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

  const openSingletonTab = useCallback(
    (kind: 'graph3d' | 'kanban' | 'chronicle', title: string, opts?: { split?: 'row' | 'column' }) => {
      setRootPane((prev) => {
        if (opts?.split) {
          const newTab: WorkspaceTab = {
            id: uid('tab'),
            kind,
            title,
            history: [{ kind, title }],
            historyIdx: 0,
          };
          const newLeaf: PaneLeaf = { type: 'leaf', id: uid('pane'), tabs: [newTab], activeTabId: newTab.id };
          setActivePaneId(newLeaf.id);
          return splitLeafNode(prev, activePaneId, opts.split, newLeaf);
        }
        const curLeaf = findLeaf(prev, activePaneId) || firstLeaf(prev);
        const existing = curLeaf.tabs.find((t) => t.kind === kind);
        if (existing) {
          return updateLeaf(prev, curLeaf.id, (l) => ({ ...l, activeTabId: existing.id }));
        }
        const newTab: WorkspaceTab = {
          id: uid('tab'),
          kind,
          title,
          history: [{ kind, title }],
          historyIdx: 0,
        };
        return updateLeaf(prev, curLeaf.id, (l) => ({ ...l, tabs: [...l.tabs, newTab], activeTabId: newTab.id }));
      });
    },
    [activePaneId]
  );

  const openGraph3D = useCallback(
    (opts?: { split?: 'row' | 'column' }) => openSingletonTab('graph3d', '3D 그래프', opts),
    [openSingletonTab]
  );
  const openKanban = useCallback(
    (opts?: { split?: 'row' | 'column' }) => openSingletonTab('kanban', '핸드오프 칸반', opts),
    [openSingletonTab]
  );
  const openChronicle = useCallback(
    (opts?: { split?: 'row' | 'column' }) => openSingletonTab('chronicle', '의사결정 연대기', opts),
    [openSingletonTab]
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
        const nextActive =
          leaf.activeTabId === tabId ? nextTabs[Math.min(idx, nextTabs.length - 1)].id : leaf.activeTabId;
        return updateLeaf(prev, paneId, (l) => ({ ...l, tabs: nextTabs, activeTabId: nextActive }));
      });
    },
    [buffers, forceSaveNote, rootPane, saveTimers]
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

  return {
    rootPane,
    setRootPane,
    activePane,
    activePaneId,
    setActivePaneId,
    activeTab,
    activeNotePath,
    inspectedNotePath,
    openFile,
    openSplitPair,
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
    insertTextIntoActiveEditor,
    editorInsertRequest,
  };
}
