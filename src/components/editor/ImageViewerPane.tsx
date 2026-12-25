import { useEffect, useRef, useState } from 'react';
import { AlertTriangle, ExternalLink, RefreshCw, RotateCcw, ZoomIn, ZoomOut } from 'lucide-react';
import { getRawFileUrl } from '../../api/client';
import { openWithDefaultApp } from '../../api/desktop';
import { useI18n } from '../../i18n';

export function ImageViewerPane({ path }: { path: string }) {
  const { tx } = useI18n();
  const [scale, setScale] = useState(1);
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  const [nonce, setNonce] = useState(0);
  const [loadError, setLoadError] = useState(false);
  const dragRef = useRef<{ startX: number; startY: number; ox: number; oy: number } | null>(null);
  const url = `${getRawFileUrl(path)}&r=${nonce}`;
  const fileName = path.split('/').pop() || path;

  useEffect(() => {
    setLoadError(false);
  }, [path, nonce]);

  return (
    <div style={{ flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0 }}>
      <div className="media-toolbar">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span className="tree-kind-badge img">IMG</span>
          <span style={{ color: 'var(--text-normal)' }}>{fileName}</span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          <button className="icon-btn" title="축소" onClick={() => setScale((s) => Math.max(0.2, +(s - 0.2).toFixed(2)))}>
            <ZoomOut size={14} />
          </button>
          <span style={{ minWidth: 44, textAlign: 'center', fontSize: 12 }}>{Math.round(scale * 100)}%</span>
          <button className="icon-btn" title="확대" onClick={() => setScale((s) => Math.min(5, +(s + 0.2).toFixed(2)))}>
            <ZoomIn size={14} />
          </button>
          <button
            className="icon-btn"
            title="초기화"
            onClick={() => {
              setScale(1);
              setOffset({ x: 0, y: 0 });
            }}
          >
            <RotateCcw size={13} />
          </button>
        </div>
      </div>

      {loadError ? (
        <div className="empty-state">
          <AlertTriangle size={24} style={{ color: 'rgb(var(--color-orange-rgb))' }} />
          <div style={{ fontSize: 13.5, fontWeight: 600, color: 'var(--text-normal)' }}>
            {tx('이미지 파일을 불러올 수 없습니다', 'Unable to load image')}
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            <button className="ui-btn" onClick={() => setNonce((n) => n + 1)}>
              <RefreshCw size={13} />
              {tx('다시 시도', 'Retry')}
            </button>
            <button className="ui-btn primary" onClick={() => void openWithDefaultApp(path)}>
              <ExternalLink size={13} />
              {tx('기본 앱으로 열기', 'Open in Default App')}
            </button>
          </div>
        </div>
      ) : (
        <div
          className="image-stage"
          onWheel={(e) => {
            e.preventDefault();
            setScale((s) => Math.max(0.2, Math.min(5, +(s + (e.deltaY < 0 ? 0.12 : -0.12)).toFixed(2))));
          }}
          onPointerDown={(e) => {
            dragRef.current = { startX: e.clientX, startY: e.clientY, ox: offset.x, oy: offset.y };
          }}
          onPointerMove={(e) => {
            if (!dragRef.current) return;
            setOffset({
              x: dragRef.current.ox + (e.clientX - dragRef.current.startX),
              y: dragRef.current.oy + (e.clientY - dragRef.current.startY),
            });
          }}
          onPointerUp={() => {
            dragRef.current = null;
          }}
          onPointerLeave={() => {
            dragRef.current = null;
          }}
        >
          <img
            src={url}
            alt={fileName}
            draggable={false}
            onError={() => setLoadError(true)}
            style={{
              maxWidth: '92%',
              maxHeight: '92%',
              transform: `translate(${offset.x}px, ${offset.y}px) scale(${scale})`,
              transformOrigin: 'center center',
              transition: dragRef.current ? 'none' : 'transform 0.08s ease-out',
              borderRadius: 6,
              boxShadow: '0 8px 28px rgba(0,0,0,0.4)',
            }}
          />
        </div>
      )}
    </div>
  );
}
