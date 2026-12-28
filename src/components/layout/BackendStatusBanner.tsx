import { AlertTriangle, CheckCircle2, FileText, RefreshCw } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { reinitApiClient } from '../../api/client';
import {
  getBackendStatus,
  isDesktopApp,
  onBackendStatus,
  openBackendLogs,
  restartBackend,
} from '../../api/desktop';
import { useI18n } from '../../i18n';
import type { BackendLifecycleStatus } from '../../types/vault';

export function BackendStatusBanner() {
  const { tx } = useI18n();
  const [status, setStatus] = useState<BackendLifecycleStatus | null>(null);
  const [showRecovered, setShowRecovered] = useState(false);
  const [restartingManual, setRestartingManual] = useState(false);
  const hadOutageRef = useRef(false);
  const dismissTimerRef = useRef<number | null>(null);

  useEffect(() => {
    if (!isDesktopApp()) return;
    let mounted = true;

    const handleStatus = (next: BackendLifecycleStatus) => {
      if (!mounted) return;
      if (dismissTimerRef.current !== null) {
        window.clearTimeout(dismissTimerRef.current);
        dismissTimerRef.current = null;
      }
      if (next.state === 'restarting' || next.state === 'crashed') {
        hadOutageRef.current = true;
        setShowRecovered(false);
        setStatus(next);
        return;
      }
      setStatus(next);
      if (hadOutageRef.current) {
        hadOutageRef.current = false;
        void reinitApiClient();
        setShowRecovered(true);
        dismissTimerRef.current = window.setTimeout(() => {
          dismissTimerRef.current = null;
          setShowRecovered(false);
        }, 3000);
      }
    };

    void getBackendStatus().then((initial) => {
      if (initial && initial.state !== 'ready') {
        handleStatus(initial);
      }
    });
    const unsubscribe = onBackendStatus(handleStatus);
    return () => {
      mounted = false;
      unsubscribe();
      if (dismissTimerRef.current !== null) {
        window.clearTimeout(dismissTimerRef.current);
      }
    };
  }, []);

  if (!status) return null;
  if (status.state === 'ready' && !showRecovered) return null;

  const isCrashed = status.state === 'crashed';
  const isRestarting = status.state === 'restarting';

  const handleRestart = async () => {
    setRestartingManual(true);
    try {
      await restartBackend();
    } finally {
      setRestartingManual(false);
    }
  };

  return (
    <div
      className={`backend-status-banner ${isCrashed ? 'crashed' : isRestarting ? 'restarting' : 'recovered'}`}
      role="status"
      aria-live="polite"
    >
      <div className="backend-status-banner-text">
        {isCrashed ? (
          <AlertTriangle size={14} />
        ) : isRestarting ? (
          <RefreshCw size={14} className="spin" />
        ) : (
          <CheckCircle2 size={14} />
        )}
        <span>
          {isCrashed
            ? status.message ||
              tx(
                '로컬 백엔드가 반복적으로 종료되었습니다. 로그를 확인하거나 재시작하세요.',
                'The local backend exited repeatedly. Check diagnostic logs or restart.'
              )
            : isRestarting
              ? tx(
                  `로컬 백엔드 복구 중… (${status.attempt}/${status.maxAttempts})`,
                  `Restarting local backend… (${status.attempt}/${status.maxAttempts})`
                )
              : tx('로컬 백엔드 연결이 복구되었습니다.', 'Local backend connection restored.')}
        </span>
      </div>
      {(isCrashed || isRestarting) && (
        <div className="backend-status-banner-actions">
          <button
            type="button"
            className="backend-status-btn"
            onClick={() => void openBackendLogs()}
          >
            <FileText size={12} />
            {tx('진단 로그 열기', 'Open Logs')}
          </button>
          {isCrashed && (
            <button
              type="button"
              className="backend-status-btn primary"
              disabled={restartingManual}
              onClick={() => void handleRestart()}
            >
              <RefreshCw size={12} />
              {tx('백엔드 재시작', 'Restart Backend')}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
