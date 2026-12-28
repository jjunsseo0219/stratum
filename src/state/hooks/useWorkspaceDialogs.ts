import { useCallback, useRef, useState } from 'react';
import type { TimelineEvent } from '../../types/vault';
import { uid } from './paneTree';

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

export function useWorkspaceDialogs() {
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

  const setHoverPreview = useCallback(
    (p: HoverPreviewState | null) => {
      cancelCloseHoverPreview();
      setHoverPreviewState(p);
    },
    [cancelCloseHoverPreview]
  );

  const scheduleCloseHoverPreview = useCallback(
    (delayMs = 220) => {
      cancelCloseHoverPreview();
      hoverCloseTimerRef.current = window.setTimeout(() => {
        hoverCloseTimerRef.current = null;
        setHoverPreviewState(null);
      }, delayMs);
    },
    [cancelCloseHoverPreview]
  );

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

  return {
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
  };
}
