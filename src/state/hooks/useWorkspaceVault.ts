import { useCallback, useState } from 'react';
import { api } from '../../api/client';
import { isDesktopApp, trashFile } from '../../api/desktop';
import type {
  GitStatusResponse,
  NoteDetail,
  ObsidianConfig,
  PaneNode,
  SyncStatus,
  VaultTreeResponse,
} from '../../types/vault';
import { resolveVaultFile } from '../../utils/markdown';
import { createEmptyLeaf, findLeaf, firstLeaf } from './paneTree';
import type { ConfirmDialogRequest } from './useWorkspaceDialogs';
import type { NoteBufferState } from './useWorkspaceNotes';

interface UseWorkspaceVaultOptions {
  includePast: boolean;
  rootPane: PaneNode;
  setRootPane: React.Dispatch<React.SetStateAction<PaneNode>>;
  activePaneId: string;
  buffers: Record<string, NoteBufferState>;
  setBuffers: React.Dispatch<React.SetStateAction<Record<string, NoteBufferState>>>;
  saveTimers: React.MutableRefObject<Record<string, number>>;
  loadNote: (path: string, force?: boolean) => Promise<NoteDetail | null>;
  openFile: (path: string, opts?: { split?: 'row' | 'column'; targetLine?: number; paneId?: string }) => void;
  notify: (text: string, kind?: 'info' | 'error') => void;
  requestConfirm: (opts: Omit<ConfirmDialogRequest, 'kind'>) => Promise<boolean>;
  onGraphChanged: () => void;
}

export function useWorkspaceVault({
  includePast,
  rootPane,
  setRootPane,
  activePaneId,
  buffers,
  setBuffers,
  saveTimers,
  loadNote,
  openFile,
  notify,
  requestConfirm,
  onGraphChanged,
}: UseWorkspaceVaultOptions) {
  const [config, setConfig] = useState<ObsidianConfig | null>(null);
  const [tree, setTree] = useState<VaultTreeResponse | null>(null);
  const [gitStatus, setGitStatus] = useState<GitStatusResponse | null>(null);
  const [syncStatus, setSyncStatus] = useState<SyncStatus | null>(null);
  const [pendingProposalsCount, setPendingProposalsCount] = useState(0);
  const [reviewExamsCount, setReviewExamsCount] = useState(0);
  const [reviewHandoffsCount, setReviewHandoffsCount] = useState(0);
  const [handoffVersion, setHandoffVersion] = useState(0);
  const [queuedInboxCount, setQueuedInboxCount] = useState(0);
  const [automationEnabled, setAutomationEnabled] = useState(true);

  const files = tree?.files ?? [];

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
        onGraphChanged();
        notify(`휴지통으로 이동: ${fileName}`);
        return true;
      } catch (err) {
        notify(`삭제 실패: ${String(err)}`, 'error');
        return false;
      }
    },
    [notify, onGraphChanged, refreshTree, requestConfirm, saveTimers, setBuffers, setRootPane]
  );

  const renameVaultEntry = useCallback(
    async (oldPath: string, newPath: string) => {
      const updateLinks = config?.alwaysUpdateLinks ?? true;
      const res = await api.renameEntry(oldPath, newPath, updateLinks);
      const newTitle = res.new_path.split('/').pop()?.replace(/\.md$/i, '') || res.new_path;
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
      onGraphChanged();
      const linkMsg = res.updated_links_files.length
        ? ` · 위키링크 ${res.updated_links_files.length}개 문서 자동 갱신`
        : '';
      notify(`이름 변경 완료: ${newTitle}${linkMsg}`);
    },
    [buffers, config?.alwaysUpdateLinks, loadNote, notify, onGraphChanged, refreshTree, setBuffers, setRootPane]
  );

  const archiveVaultNote = useCallback(
    async (path: string, reason: string, mode: 'snapshot' | 'move') => {
      const res = await api.archiveNote(path, reason, mode);
      notify(`past/ 아카이빙 완료: ${res.archive_path}`);
      if (mode === 'move') {
        await refreshTree();
        onGraphChanged();
      }
    },
    [notify, onGraphChanged, refreshTree]
  );

  return {
    config,
    setConfig,
    tree,
    setTree,
    files,
    gitStatus,
    syncStatus,
    pendingProposalsCount,
    reviewExamsCount,
    reviewHandoffsCount,
    handoffVersion,
    setHandoffVersion,
    queuedInboxCount,
    setQueuedInboxCount,
    automationEnabled,
    setAutomationEnabled,
    refreshTree,
    refreshGitStatus,
    refreshHealth,
    refreshProposalsCount,
    refreshReviewExamsCount,
    refreshReviewHandoffsCount,
    createNewNote,
    openWikilink,
    deleteVaultEntry,
    renameVaultEntry,
    archiveVaultNote,
  };
}
