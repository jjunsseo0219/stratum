import { useEffect, useMemo, useState } from 'react';
import {
  Archive,
  ChevronDown,
  ChevronRight,
  ChevronsDownUp,
  Crosshair,
  ExternalLink,
  FilePlus,
  FileText,
  FolderOpen,
  FolderPlus,
  FolderSearch,
  Image as ImageIcon,
  Pencil,
  RefreshCw,
  Trash2,
} from 'lucide-react';
import { api } from '../../api/client';
import { isDesktopApp, openWithDefaultApp, pickVaultFolder, showInFolder, startFileDrag } from '../../api/desktop';
import { useI18n } from '../../i18n';
import { useWorkspaceCore } from '../../state/workspaceStore';
import type { VaultFileNode, VaultFolderNode, VaultTreeNode } from '../../types/vault';

export function FileExplorer() {
  const { tx } = useI18n();
  const {
    tree,
    activeNotePath,
    openFile,
    createNewNote,
    renameVaultEntry,
    deleteVaultEntry,
    archiveVaultNote,
    requestInput,
    refreshTree,
    includePast,
    setIncludePast,
    notify,
  } = useWorkspaceCore();

  const [filter, setFilter] = useState('');
  const [sortBy, setSortBy] = useState<'name' | 'mtime'>('name');
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [contextMenu, setContextMenu] = useState<{ x: number; y: number; node: VaultFileNode } | null>(null);
  const [folderMenu, setFolderMenu] = useState<{ x: number; y: number; folder: VaultFolderNode } | null>(null);
  const desktopEnabled = isDesktopApp();

  useEffect(() => {
    if (!contextMenu && !folderMenu) return;
    const close = () => {
      setContextMenu(null);
      setFolderMenu(null);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') close();
    };
    window.addEventListener('click', close);
    window.addEventListener('scroll', close, true);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('click', close);
      window.removeEventListener('scroll', close, true);
      window.removeEventListener('keydown', onKey);
    };
  }, [contextMenu, folderMenu]);

  const handleShowInFolder = async (path: string) => {
    setContextMenu(null);
    const res = await showInFolder(path);
    if (!res.ok) notify(`${tx('탐색기에서 열기 실패', 'Failed to reveal in folder')}: ${res.error || tx('알 수 없는 오류', 'Unknown error')}`, 'error');
  };

  const handleOpenDefaultApp = async (path: string) => {
    setContextMenu(null);
    const res = await openWithDefaultApp(path);
    if (!res.ok) notify(`${tx('기본 앱으로 열기 실패', 'Failed to open with default app')}: ${res.error || tx('알 수 없는 오류', 'Unknown error')}`, 'error');
  };

  const toggleDir = (p: string) => setExpanded((prev) => ({ ...prev, [p]: !prev[p] }));

  const revealActive = () => {
    if (!activeNotePath) return;
    const parts = activeNotePath.split('/');
    const next: Record<string, boolean> = { ...expanded };
    for (let i = 1; i < parts.length; i++) {
      next[parts.slice(0, i).join('/')] = true;
    }
    setExpanded(next);
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        const el = document.querySelector('.explorer-tree .tree-row.active');
        el?.scrollIntoView({ block: 'center', behavior: 'smooth' });
      });
    });
  };

  const handleNewFolder = async (parentPath = '') => {
    const name = await requestInput({
      title: tx('새 폴더 만들기', 'Create New Folder'),
      message: parentPath ? `${tx('상위 폴더', 'Parent')}: ${parentPath}/` : undefined,
      placeholder: tx('예: 프로젝트/하위폴더', 'e.g. projects/sub'),
      confirmLabel: tx('만들기', 'Create'),
    });
    if (!name?.trim()) return;
    const fullPath = parentPath ? `${parentPath}/${name.trim()}` : name.trim();
    try {
      await api.createFolder(fullPath);
      setExpanded((prev) => ({ ...prev, ...(parentPath ? { [parentPath]: true } : {}), [fullPath]: true }));
      await refreshTree();
      notify(`${tx('폴더 생성', 'Folder created')}: ${fullPath}`);
    } catch (err) {
      notify(`${tx('폴더 생성 실패', 'Failed to create folder')}: ${String(err)}`, 'error');
    }
  };

  const handleRename = async (oldPath: string, currentName: string) => {
    const dir = oldPath.includes('/') ? oldPath.slice(0, oldPath.lastIndexOf('/') + 1) : '';
    const nextName = await requestInput({
      title: tx('이름 변경', 'Rename'),
      defaultValue: currentName,
      confirmLabel: tx('변경', 'Rename'),
    });
    if (!nextName?.trim() || nextName.trim() === currentName) return;
    try {
      await renameVaultEntry(oldPath, `${dir}${nextName.trim()}`);
    } catch (err) {
      notify(`${tx('이름 변경 실패', 'Rename failed')}: ${String(err)}`, 'error');
    }
  };

  const handleArchive = async (path: string) => {
    const reason = await requestInput({
      title: tx('past/ 스냅샷 아카이브', 'Archive Snapshot to past/'),
      message: tx('보관 사유를 입력하세요 (선택)', 'Enter an archive reason (optional)'),
      defaultValue: tx('수동 스냅샷', 'Manual snapshot'),
      confirmLabel: tx('보관', 'Archive'),
    });
    if (reason === null) return;
    try {
      await archiveVaultNote(path, reason, 'snapshot');
    } catch (err) {
      notify(`${tx('아카이빙 실패', 'Archive failed')}: ${String(err)}`, 'error');
    }
  };

  const handlePickVault = async () => {
    const res = await pickVaultFolder();
    if (!res.canceled && !res.ok) {
      notify(res.error || tx('볼트 폴더 변경 실패', 'Failed to change vault folder'), 'error');
    }
  };

  const filterLow = filter.trim().toLowerCase();

  const sortNodes = (nodes: VaultTreeNode[]): VaultTreeNode[] => {
    const copied = [...nodes];
    copied.sort((a, b) => {
      if (a.type !== b.type) return a.type === 'folder' ? -1 : 1;
      if (sortBy === 'mtime' && a.type === 'file' && b.type === 'file') {
        return b.mtime - a.mtime;
      }
      return a.name.localeCompare(b.name, 'ko');
    });
    return copied;
  };

  const filteredTree = useMemo(() => {
    if (!tree?.tree) return [];
    const filterRec = (nodes: VaultTreeNode[]): VaultTreeNode[] => {
      const out: VaultTreeNode[] = [];
      for (const n of sortNodes(nodes)) {
        if (n.type === 'folder') {
          const kids = filterRec(n.children);
          if (kids.length > 0 || !filterLow || n.name.toLowerCase().includes(filterLow)) {
            out.push({ ...n, children: kids });
          }
        } else {
          if (!filterLow || n.name.toLowerCase().includes(filterLow) || n.path.toLowerCase().includes(filterLow)) {
            out.push(n);
          }
        }
      }
      return out;
    };
    return filterRec(tree.tree);
  }, [tree, filterLow, sortBy]);

  const renderNode = (node: VaultTreeNode, depth: number) => {
    if (node.type === 'folder') {
      const isOpen = Boolean(expanded[node.path] || filterLow);
      return (
        <div key={node.path}>
          <div
            className="tree-row"
            style={{ paddingLeft: 8 + depth * 13 }}
            onClick={() => toggleDir(node.path)}
            onContextMenu={(e) => {
              e.preventDefault();
              e.stopPropagation();
              setContextMenu(null);
              const x = Math.min(e.clientX, window.innerWidth - 210);
              const y = Math.min(e.clientY, window.innerHeight - 140);
              setFolderMenu({ x: Math.max(8, x), y: Math.max(8, y), folder: node });
            }}
          >
            {isOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            <FolderOpen size={14} style={{ color: 'var(--color-lavender)', flexShrink: 0 }} />
            <span className="tree-row-name">{node.name}</span>
            <span className="tree-row-count">{node.count}</span>
          </div>
          {isOpen && node.children.map((c) => renderNode(c, depth + 1))}
        </div>
      );
    }

    const isActive = activeNotePath === node.path;
    return (
      <div
        key={node.path}
        className={`tree-row ${isActive ? 'active' : ''}`}
        style={{ paddingLeft: 12 + depth * 13 }}
        draggable={desktopEnabled}
        onDragStart={(e) => {
          if (!desktopEnabled) return;
          e.preventDefault();
          startFileDrag(node.path);
        }}
        onContextMenu={(e) => {
          e.preventDefault();
          e.stopPropagation();
          const menuW = 210;
          const menuH = node.kind === 'markdown' ? 170 : 136;
          const x = Math.min(e.clientX, window.innerWidth - menuW - 8);
          const y = Math.min(e.clientY, window.innerHeight - menuH - 8);
          setContextMenu({ x: Math.max(8, x), y: Math.max(8, y), node });
        }}
        onClick={(e) => openFile(node.path, e.ctrlKey || e.metaKey ? { split: 'row' } : undefined)}
        title={`${node.path} (${node.mtime_str})${desktopEnabled ? ' · 드래그하여 외부 앱으로 보내기' : ''}`}
      >
        {node.kind === 'markdown' ? (
          <FileText size={13.5} style={{ flexShrink: 0, opacity: node.is_meta ? 0.55 : 0.85 }} />
        ) : node.kind === 'image' ? (
          <ImageIcon size={13.5} style={{ flexShrink: 0, color: 'rgb(var(--color-cyan-rgb))' }} />
        ) : (
          <span className="tree-kind-badge">PDF</span>
        )}
        <span className="tree-row-name">{node.kind === 'markdown' ? node.stem : node.name}</span>
        {node.kind === 'image' && <span className="tree-kind-badge img">IMG</span>}
        <button
          className="pane-tab-close"
          title="이름 변경"
          onClick={(e) => {
            e.stopPropagation();
            void handleRename(node.path, node.kind === 'markdown' ? node.stem : node.name);
          }}
        >
          <Pencil size={11} />
        </button>
        {node.kind === 'markdown' && (
          <button
            className="pane-tab-close"
            title="past/ 스냅샷 아카이브"
            onClick={(e) => {
              e.stopPropagation();
              void handleArchive(node.path);
            }}
          >
            <Archive size={11} />
          </button>
        )}
      </div>
    );
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0 }}>
      <div className="sidebar-header">
        <span className="sidebar-title">{tree?.vault_name || 'Local Wiki'}</span>
        <div style={{ display: 'flex', gap: 2 }}>
          <button className="icon-btn" title={tx('새 노트', 'New Note')} onClick={() => void createNewNote()}>
            <FilePlus size={14} />
          </button>
          <button className="icon-btn" title={tx('새 폴더', 'New Folder')} onClick={() => void handleNewFolder()}>
            <FolderPlus size={14} />
          </button>
          <button className="icon-btn" title={tx('모두 접기', 'Collapse All')} onClick={() => setExpanded({})}>
            <ChevronsDownUp size={14} />
          </button>
          <button className="icon-btn" title={tx('현재 노트 위치 펼치기', 'Reveal Active Note')} onClick={revealActive}>
            <Crosshair size={14} />
          </button>
          <button className="icon-btn" title={tx('새로고침', 'Refresh')} onClick={() => void refreshTree()}>
            <RefreshCw size={13} />
          </button>
        </div>
      </div>

      <div style={{ padding: '8px 8px 4px', display: 'flex', flexDirection: 'column', gap: 6 }}>
        <input
          className="ui-input"
          placeholder={tx('파일명 빠른 필터...', 'Quick filter by filename...')}
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        />
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', fontSize: 11.5, color: 'var(--text-faint)' }}>
          <span>{tx('문서', 'Notes')} {tree?.total_markdown ?? 0} · {tx('파일', 'Files')} {tree?.total_files ?? 0}</span>
          <div style={{ display: 'flex', gap: 4 }}>
            <button
              className={`chip ${sortBy === 'name' ? 'accent' : ''}`}
              onClick={() => setSortBy(sortBy === 'name' ? 'mtime' : 'name')}
              title={tx('정렬 전환', 'Toggle sort order')}
            >
              {sortBy === 'name' ? tx('이름순', 'Name') : tx('최신순', 'Recent')}
            </button>
            <button
              className={`chip ${includePast ? 'accent' : ''}`}
              onClick={() => setIncludePast(!includePast)}
              title={tx('past/ 아카이브 표시 여부', 'Show/hide past/ archive')}
            >
              past/
            </button>
          </div>
        </div>
      </div>

      <div className="explorer-tree">
        {filteredTree.map((n) => renderNode(n, 0))}
        {filteredTree.length === 0 && (
          filterLow ? (
            <div style={{ padding: 16, fontSize: 12.5, color: 'var(--text-faint)', textAlign: 'center' }}>
              {tx('일치하는 파일이 없습니다.', 'No matching files.')}
            </div>
          ) : (
            <div style={{ padding: '20px 14px', fontSize: 12.5, color: 'var(--text-muted)', display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 10, textAlign: 'center' }}>
              <div style={{ fontWeight: 600, color: 'var(--text-normal)' }}>
                {tx('볼트가 비어 있습니다', 'Your vault is empty')}
              </div>
              <div style={{ fontSize: 11.5, color: 'var(--text-faint)', lineHeight: 1.5 }}>
                {tx('기존 옵시디언/마크다운 폴더를 열거나 첫 노트를 만들어 시작하세요.', 'Open an existing Markdown folder or create your first note.')}
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6, width: '100%' }}>
                {desktopEnabled && (
                  <button className="ui-btn" style={{ justifyContent: 'center' }} onClick={() => void handlePickVault()}>
                    <FolderOpen size={13} />
                    {tx('기존 볼트 폴더 열기…', 'Open Existing Folder…')}
                  </button>
                )}
                <button className="ui-btn primary" style={{ justifyContent: 'center' }} onClick={() => void createNewNote('')}>
                  <FilePlus size={13} />
                  {tx('첫 노트 만들기', 'Create First Note')}
                </button>
              </div>
            </div>
          )
        )}
      </div>

      {folderMenu && (
        <div
          className="context-menu"
          style={{ left: folderMenu.x, top: folderMenu.y }}
          onClick={(e) => e.stopPropagation()}
        >
          <button
            className="context-menu-item"
            onClick={() => {
              const p = folderMenu.folder.path;
              setFolderMenu(null);
              setExpanded((prev) => ({ ...prev, [p]: true }));
              void createNewNote(p);
            }}
          >
            <FilePlus size={13} />
            <span>{tx('이 폴더에 새 노트', 'New Note Here')}</span>
          </button>
          <button
            className="context-menu-item"
            onClick={() => {
              const p = folderMenu.folder.path;
              setFolderMenu(null);
              void handleNewFolder(p);
            }}
          >
            <FolderPlus size={13} />
            <span>{tx('하위 폴더 만들기', 'New Subfolder')}</span>
          </button>
          <div className="context-menu-sep" />
          <button
            className="context-menu-item"
            onClick={() => {
              const f = folderMenu.folder;
              setFolderMenu(null);
              void handleRename(f.path, f.name);
            }}
          >
            <Pencil size={13} />
            <span>{tx('폴더 이름 변경', 'Rename Folder')}</span>
          </button>
        </div>
      )}

      {contextMenu && (
        <div
          className="context-menu"
          style={{ left: contextMenu.x, top: contextMenu.y }}
          onClick={(e) => e.stopPropagation()}
        >
          <button
            className="context-menu-item"
            disabled={!desktopEnabled}
            onClick={() => void handleShowInFolder(contextMenu.node.path)}
          >
            <FolderSearch size={13} />
            <span>{tx('탐색기에서 열기', 'Reveal in Explorer')}</span>
          </button>
          <button
            className="context-menu-item"
            disabled={!desktopEnabled}
            onClick={() => void handleOpenDefaultApp(contextMenu.node.path)}
          >
            <ExternalLink size={13} />
            <span>{tx('기본 앱으로 열기', 'Open with Default App')}</span>
          </button>
          <div className="context-menu-sep" />
          <button
            className="context-menu-item"
            onClick={() => {
              const n = contextMenu.node;
              setContextMenu(null);
              void handleRename(n.path, n.kind === 'markdown' ? n.stem : n.name);
            }}
          >
            <Pencil size={13} />
            <span>{tx('이름 변경', 'Rename')}</span>
          </button>
          {contextMenu.node.kind === 'markdown' && (
            <button
              className="context-menu-item"
              onClick={() => {
                const p = contextMenu.node.path;
                setContextMenu(null);
                void handleArchive(p);
              }}
            >
              <Archive size={13} />
              <span>{tx('past/ 스냅샷 아카이브', 'Archive Snapshot to past/')}</span>
            </button>
          )}
          <div className="context-menu-sep" />
          <button
            className="context-menu-item danger"
            onClick={() => {
              const p = contextMenu.node.path;
              setContextMenu(null);
              void deleteVaultEntry(p);
            }}
          >
            <Trash2 size={13} />
            <span>{tx('삭제 (휴지통 이동)', 'Move to Trash')}</span>
          </button>
        </div>
      )}
    </div>
  );
}
