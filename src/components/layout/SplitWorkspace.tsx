import { useRef, useState } from 'react';
import { Columns2, FileText, History, Image as ImageIcon, Kanban, Network, Rows2, X } from 'lucide-react';
import { useWorkspace } from '../../state/workspaceStore';
import type { PaneNode, WorkspaceTab } from '../../types/vault';
import { ChroniclePane } from '../chronicle/ChroniclePane';
import { ImageViewerPane } from '../editor/ImageViewerPane';
import { MarkdownPane } from '../editor/MarkdownPane';
import { PdfViewerPane } from '../editor/PdfViewerPane';
import { UnifiedGraph3D } from '../graph/UnifiedGraph3D';
import { HandoffKanbanPane } from '../kanban/HandoffKanbanPane';

const TAB_DRAG_MIME = 'application/x-stratum-tab';
let activeTabDrag: { paneId: string; tabId: string } | null = null;

function TabIcon({ tab }: { tab: WorkspaceTab }) {
  if (tab.kind === 'graph3d') return <Network size={13} style={{ color: 'var(--color-lavender)' }} />;
  if (tab.kind === 'kanban') return <Kanban size={13} style={{ color: 'var(--color-lavender)' }} />;
  if (tab.kind === 'chronicle') return <History size={13} style={{ color: 'var(--color-lavender)' }} />;
  if (tab.kind === 'pdf') return <span className="tree-kind-badge">PDF</span>;
  if (tab.kind === 'image') return <ImageIcon size={13} style={{ color: 'rgb(var(--color-cyan-rgb))' }} />;
  return <FileText size={13} />;
}

function PaneRenderer({ node }: { node: PaneNode }) {
  const {
    activePaneId,
    setActivePaneId,
    activateTab,
    closeTab,
    moveTab,
    splitPane,
    resizeSplit,
    openGraph3D,
    createNewNote,
  } = useWorkspace();
  const splitRef = useRef<HTMLDivElement | null>(null);
  const [draggingTabId, setDraggingTabId] = useState<string | null>(null);
  const [dropIndicator, setDropIndicator] = useState<{ index: number; side: 'before' | 'after' } | null>(null);
  const [barDropActive, setBarDropActive] = useState(false);

  if (node.type === 'split') {
    const startDrag = (e: React.PointerEvent) => {
      e.preventDefault();
      const box = splitRef.current?.getBoundingClientRect();
      if (!box) return;
      const move = (ev: PointerEvent) => {
        const nextRatio =
          node.direction === 'row'
            ? (ev.clientX - box.left) / box.width
            : (ev.clientY - box.top) / box.height;
        resizeSplit(node.id, nextRatio);
      };
      const up = () => {
        window.removeEventListener('pointermove', move);
        window.removeEventListener('pointerup', up);
      };
      window.addEventListener('pointermove', move);
      window.addEventListener('pointerup', up);
    };

    return (
      <div ref={splitRef} className={`pane-split ${node.direction}`}>
        <div style={{ flex: node.ratio, display: 'flex', minWidth: 0, minHeight: 0 }}>
          <PaneRenderer node={node.children[0]} />
        </div>
        <div className="pane-split-handle" onPointerDown={startDrag} />
        <div style={{ flex: 1 - node.ratio, display: 'flex', minWidth: 0, minHeight: 0 }}>
          <PaneRenderer node={node.children[1]} />
        </div>
      </div>
    );
  }

  const isFocused = activePaneId === node.id;
  const activeTab = node.tabs.find((t) => t.id === node.activeTabId) || null;

  return (
    <div
      className={`pane-leaf ${isFocused ? 'focused' : ''}`}
      onMouseDown={() => {
        if (!isFocused) setActivePaneId(node.id);
      }}
    >
      <div className="pane-tab-bar">
        <div
          className={`pane-tabs-scroll ${barDropActive ? 'drop-target' : ''}`}
          onDragOver={(e) => {
            if (!activeTabDrag && !Array.from(e.dataTransfer.types).includes(TAB_DRAG_MIME)) return;
            e.preventDefault();
            e.dataTransfer.dropEffect = 'move';
            if (e.target === e.currentTarget) {
              setDropIndicator(null);
              setBarDropActive(true);
            }
          }}
          onDragLeave={(e) => {
            if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
              setDropIndicator(null);
              setBarDropActive(false);
            }
          }}
          onDrop={(e) => {
            const payload =
              activeTabDrag ||
              (() => {
                try {
                  const raw = e.dataTransfer.getData(TAB_DRAG_MIME);
                  return raw ? (JSON.parse(raw) as { paneId: string; tabId: string }) : null;
                } catch {
                  return null;
                }
              })();
            setDropIndicator(null);
            setBarDropActive(false);
            setDraggingTabId(null);
            activeTabDrag = null;
            if (!payload) return;
            e.preventDefault();
            moveTab(payload.paneId, payload.tabId, node.id, node.tabs.length);
          }}
        >
          {node.tabs.map((tab, idx) => {
            const isDropBefore = dropIndicator?.index === idx && dropIndicator.side === 'before';
            const isDropAfter = dropIndicator?.index === idx && dropIndicator.side === 'after';
            return (
              <div
                key={tab.id}
                draggable
                className={`pane-tab ${tab.id === activeTab?.id ? 'active' : ''} ${draggingTabId === tab.id ? 'dragging' : ''} ${isDropBefore ? 'drop-before' : ''} ${isDropAfter ? 'drop-after' : ''}`}
                onClick={() => activateTab(node.id, tab.id)}
                onDragStart={(e) => {
                  const payload = { paneId: node.id, tabId: tab.id };
                  activeTabDrag = payload;
                  setDraggingTabId(tab.id);
                  e.dataTransfer.effectAllowed = 'move';
                  e.dataTransfer.setData(TAB_DRAG_MIME, JSON.stringify(payload));
                }}
                onDragEnd={() => {
                  activeTabDrag = null;
                  setDraggingTabId(null);
                  setDropIndicator(null);
                  setBarDropActive(false);
                }}
                onDragOver={(e) => {
                  if (!activeTabDrag && !Array.from(e.dataTransfer.types).includes(TAB_DRAG_MIME)) return;
                  e.preventDefault();
                  e.stopPropagation();
                  e.dataTransfer.dropEffect = 'move';
                  const rect = e.currentTarget.getBoundingClientRect();
                  const side: 'before' | 'after' = e.clientX < rect.left + rect.width / 2 ? 'before' : 'after';
                  setBarDropActive(false);
                  setDropIndicator({ index: idx, side });
                }}
                onDrop={(e) => {
                  const payload =
                    activeTabDrag ||
                    (() => {
                      try {
                        const raw = e.dataTransfer.getData(TAB_DRAG_MIME);
                        return raw ? (JSON.parse(raw) as { paneId: string; tabId: string }) : null;
                      } catch {
                        return null;
                      }
                    })();
                  const rect = e.currentTarget.getBoundingClientRect();
                  const side: 'before' | 'after' = e.clientX < rect.left + rect.width / 2 ? 'before' : 'after';
                  setDropIndicator(null);
                  setBarDropActive(false);
                  setDraggingTabId(null);
                  activeTabDrag = null;
                  if (!payload) return;
                  e.preventDefault();
                  e.stopPropagation();
                  moveTab(payload.paneId, payload.tabId, node.id, side === 'before' ? idx : idx + 1);
                }}
                title={tab.path || tab.title}
              >
                <TabIcon tab={tab} />
                <span className="pane-tab-title">{tab.title}</span>
                <button
                  className="pane-tab-close"
                  draggable={false}
                  title="탭 닫기 (Ctrl+W)"
                  onClick={(e) => {
                    e.stopPropagation();
                    closeTab(node.id, tab.id);
                  }}
                >
                  <X size={12} />
                </button>
              </div>
            );
          })}
        </div>
        <div className="pane-tab-actions">
          <button
            className="icon-btn"
            title="우측으로 분할 (Ctrl+\)"
            onClick={() => splitPane(node.id, 'row')}
          >
            <Columns2 size={14} />
          </button>
          <button
            className="icon-btn"
            title="아래로 분할"
            onClick={() => splitPane(node.id, 'column')}
          >
            <Rows2 size={14} />
          </button>
        </div>
      </div>

      <div className="pane-content">
        {!activeTab && (
          <div className="empty-state">
            <div style={{ fontSize: 16, fontWeight: 600, color: 'var(--text-normal)' }}>Stratum</div>
            <div style={{ fontSize: 13 }}>노트를 선택하거나 단축키로 빠르게 시작하세요.</div>
            <div style={{ display: 'flex', gap: 8, marginTop: 4 }}>
              <button className="ui-btn primary" onClick={() => void createNewNote()}>새 노트 (Ctrl+N)</button>
              <button className="ui-btn" onClick={() => openGraph3D()}>통합 3D 그래프 (Ctrl+G)</button>
            </div>
          </div>
        )}
        {activeTab?.kind === 'markdown' && activeTab.path && (
          <MarkdownPane
            key={activeTab.id}
            paneId={node.id}
            tabId={activeTab.id}
            path={activeTab.path}
            viewMode={activeTab.viewMode || 'live'}
          />
        )}
        {activeTab?.kind === 'pdf' && activeTab.path && <PdfViewerPane path={activeTab.path} />}
        {activeTab?.kind === 'image' && activeTab.path && <ImageViewerPane path={activeTab.path} />}
        {activeTab?.kind === 'graph3d' && <UnifiedGraph3D />}
        {activeTab?.kind === 'kanban' && <HandoffKanbanPane />}
        {activeTab?.kind === 'chronicle' && <ChroniclePane />}
      </div>
    </div>
  );
}

export function SplitWorkspace() {
  const { rootPane } = useWorkspace();
  return (
    <main className="workspace-area">
      <PaneRenderer node={rootPane} />
    </main>
  );
}
