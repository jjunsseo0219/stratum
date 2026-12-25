import { AlertTriangle, ExternalLink, RefreshCw, ZoomIn, ZoomOut } from 'lucide-react';
import { useEffect, useState } from 'react';
import { getRawFileUrl } from '../../api/client';
import { openWithDefaultApp } from '../../api/desktop';
import { useI18n } from '../../i18n';

type PdfFitMode = 'FitH' | 'Fit' | 'zoom';

export function PdfViewerPane({ path }: { path: string }) {
  const { tx } = useI18n();
  const [nonce, setNonce] = useState(0);
  const [fitMode, setFitMode] = useState<PdfFitMode>('FitH');
  const [zoom, setZoom] = useState(100);
  const [loadError, setLoadError] = useState(false);

  useEffect(() => {
    setLoadError(false);
  }, [path, nonce]);

  const hash =
    fitMode === 'zoom'
      ? `#zoom=${zoom}&toolbar=1`
      : `#view=${fitMode}&toolbar=1`;
  const rawUrl = `${getRawFileUrl(path)}&r=${nonce}`;
  const iframeUrl = `${rawUrl}${hash}`;
  const fileName = path.split('/').pop() || path;

  const stepZoom = (delta: number) => {
    setFitMode('zoom');
    setZoom((z) => Math.max(50, Math.min(250, z + delta)));
  };

  return (
    <div style={{ flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0, background: 'var(--bg-abyss)' }}>
      <div className="media-toolbar" style={{ gap: 8 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0, flex: 1 }}>
          <span className="tree-kind-badge">PDF</span>
          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: 'var(--text-normal)' }}>
            {fileName}
          </span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexShrink: 0 }}>
          <button
            className={`chip ${fitMode === 'FitH' ? 'active' : ''}`}
            title="패널 너비에 자동 맞춤"
            onClick={() => setFitMode('FitH')}
          >
            너비 맞춤
          </button>
          <button
            className={`chip ${fitMode === 'Fit' ? 'active' : ''}`}
            title="한 페이지 전체가 보이게 맞춤"
            onClick={() => setFitMode('Fit')}
          >
            페이지 맞춤
          </button>
          <button className="icon-btn" title="축소" onClick={() => stepZoom(-15)}>
            <ZoomOut size={13} />
          </button>
          <button
            className={`chip ${fitMode === 'zoom' ? 'active' : ''}`}
            title="100% 원본 배율"
            onClick={() => {
              setFitMode('zoom');
              setZoom(100);
            }}
            style={{ minWidth: 46, justifyContent: 'center' }}
          >
            {fitMode === 'zoom' ? `${zoom}%` : '자동'}
          </button>
          <button className="icon-btn" title="확대" onClick={() => stepZoom(15)}>
            <ZoomIn size={13} />
          </button>
          <button className="icon-btn" title="PDF 새로고침" onClick={() => setNonce((n) => n + 1)}>
            <RefreshCw size={13} />
          </button>
          <button
            className="icon-btn"
            title="기본 앱으로 열기"
            onClick={() => {
              void openWithDefaultApp(path);
            }}
          >
            <ExternalLink size={13} />
          </button>
        </div>
      </div>
      {loadError ? (
        <div className="empty-state">
          <AlertTriangle size={24} style={{ color: 'rgb(var(--color-orange-rgb))' }} />
          <div style={{ fontSize: 13.5, fontWeight: 600, color: 'var(--text-normal)' }}>
            {tx('PDF 파일을 불러올 수 없습니다', 'Unable to load PDF file')}
          </div>
          <div style={{ fontSize: 12, color: 'var(--text-faint)' }}>
            {tx('파일이 이동·삭제되었거나 손상되었을 수 있습니다.', 'The file may have been moved, deleted, or corrupted.')}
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
        <iframe
          key={`${nonce}-${fitMode}-${fitMode === 'zoom' ? zoom : 'auto'}`}
          title={fileName}
          src={iframeUrl}
          onError={() => setLoadError(true)}
          style={{ flex: 1, width: '100%', height: '100%', border: 'none', background: '#262626', display: 'block' }}
        />
      )}
    </div>
  );
}
