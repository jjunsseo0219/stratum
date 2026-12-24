import { useRef, useState } from 'react';
import { RotateCcw, ZoomIn, ZoomOut } from 'lucide-react';
import { getRawFileUrl } from '../../api/client';

export function ImageViewerPane({ path }: { path: string }) {
  const [scale, setScale] = useState(1);
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  const dragRef = useRef<{ startX: number; startY: number; ox: number; oy: number } | null>(null);
  const url = getRawFileUrl(path);
  const fileName = path.split('/').pop() || path;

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
    </div>
  );
}
