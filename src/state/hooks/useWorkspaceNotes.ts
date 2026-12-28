import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../../api/client';
import type { NoteDetail } from '../../types/vault';
import { hasGraphRelevantChange } from './paneTree';

export interface NoteBufferState {
  detail: NoteDetail;
  draft: string;
  dirty: boolean;
  saving: boolean;
  lastSavedAt?: string;
}

interface UseWorkspaceNotesOptions {
  notify: (text: string, kind?: 'info' | 'error') => void;
  refreshGitStatus: () => Promise<void>;
  refreshHealth: () => Promise<void>;
  onGraphChanged: () => void;
}

export function useWorkspaceNotes({
  notify,
  refreshGitStatus,
  refreshHealth,
  onGraphChanged,
}: UseWorkspaceNotesOptions) {
  const [buffers, setBuffers] = useState<Record<string, NoteBufferState>>({});
  const buffersRef = useRef<Record<string, NoteBufferState>>(buffers);
  buffersRef.current = buffers;
  const saveTimers = useRef<Record<string, number>>({});

  const loadNote = useCallback(
    async (path: string, force = false): Promise<NoteDetail | null> => {
      try {
        const detail = await api.readNote(path);
        setBuffers((prev) => {
          const existing = prev[path];
          if (existing && existing.dirty && !force) return prev;
          return {
            ...prev,
            [path]: {
              detail,
              draft: detail.content,
              dirty: false,
              saving: false,
              lastSavedAt: detail.mtime_str,
            },
          };
        });
        return detail;
      } catch (err) {
        notify(`노트 열기 실패 (${path}): ${String(err)}`, 'error');
        return null;
      }
    },
    [notify]
  );

  const forceSaveNote = useCallback(
    async (path: string) => {
      const timer = saveTimers.current[path];
      if (timer) {
        window.clearTimeout(timer);
        delete saveTimers.current[path];
      }
      let contentToSave = '';
      setBuffers((prev) => {
        const b = prev[path];
        if (!b) return prev;
        contentToSave = b.draft;
        return { ...prev, [path]: { ...b, saving: true } };
      });
      if (!contentToSave && !buffers[path]) return;
      try {
        const res = await api.saveNote(path, contentToSave, true);
        const fresh = await api.readNote(path);
        setBuffers((prev) => {
          const cur = prev[path];
          if (!cur) return prev;
          return {
            ...prev,
            [path]: {
              ...cur,
              detail: fresh,
              dirty: cur.draft !== contentToSave,
              saving: false,
              lastSavedAt: res.mtime_str,
            },
          };
        });
        void refreshGitStatus();
        void refreshHealth();
      } catch (err) {
        setBuffers((prev) => (prev[path] ? { ...prev, [path]: { ...prev[path], saving: false } } : prev));
        notify(`저장 실패: ${String(err)}`, 'error');
      }
    },
    [buffers, notify, refreshGitStatus, refreshHealth]
  );

  const updateNoteDraft = useCallback(
    (path: string, nextContent: string) => {
      setBuffers((prev) => {
        const cur = prev[path];
        if (!cur) return prev;
        return {
          ...prev,
          [path]: { ...cur, draft: nextContent, dirty: nextContent !== cur.detail.content },
        };
      });
      const prevTimer = saveTimers.current[path];
      if (prevTimer) window.clearTimeout(prevTimer);
      saveTimers.current[path] = window.setTimeout(async () => {
        delete saveTimers.current[path];
        const prevDetail = buffersRef.current[path]?.detail;
        const graphChanged = !prevDetail || hasGraphRelevantChange(prevDetail.content, nextContent);
        setBuffers((prev) => (prev[path] ? { ...prev, [path]: { ...prev[path], saving: true } } : prev));
        try {
          const res = await api.saveNote(path, nextContent, true);
          if (graphChanged) {
            const fresh = await api.readNote(path);
            setBuffers((prev) => {
              const cur = prev[path];
              if (!cur) return prev;
              return {
                ...prev,
                [path]: {
                  ...cur,
                  detail: fresh,
                  dirty: cur.draft !== nextContent,
                  saving: false,
                  lastSavedAt: res.mtime_str,
                },
              };
            });
            onGraphChanged();
          } else {
            const fmMatch = nextContent.match(/^---\r?\n[\s\S]*?\r?\n---(?:\r?\n|$)/);
            const nextBody = fmMatch ? nextContent.slice(fmMatch[0].length) : nextContent;
            const wordCount = nextBody.trim() ? nextBody.trim().split(/\s+/).length : 0;
            setBuffers((prev) => {
              const cur = prev[path];
              if (!cur) return prev;
              return {
                ...prev,
                [path]: {
                  ...cur,
                  detail: {
                    ...cur.detail,
                    content: nextContent,
                    body: nextBody,
                    word_count: wordCount,
                    char_count: nextBody.length,
                    mtime: res.mtime,
                    mtime_str: res.mtime_str,
                  },
                  dirty: cur.draft !== nextContent,
                  saving: false,
                  lastSavedAt: res.mtime_str,
                },
              };
            });
          }
        } catch (err) {
          setBuffers((prev) => (prev[path] ? { ...prev, [path]: { ...prev[path], saving: false } } : prev));
          notify(`자동 저장 실패: ${String(err)}`, 'error');
        }
      }, 520);
    },
    [notify, onGraphChanged]
  );

  useEffect(() => {
    const onBeforeUnload = () => {
      for (const [p, buf] of Object.entries(buffers)) {
        if (saveTimers.current[p] || buf.dirty) {
          void forceSaveNote(p);
        }
      }
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [buffers, forceSaveNote]);

  return {
    buffers,
    setBuffers,
    buffersRef,
    saveTimers,
    loadNote,
    updateNoteDraft,
    forceSaveNote,
  };
}
