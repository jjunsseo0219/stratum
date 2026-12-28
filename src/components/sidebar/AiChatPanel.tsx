import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  FileDiff,
  Plus,
  Send,
  Square,
  Trash2,
  X,
} from 'lucide-react';
import { api, streamChat } from '../../api/client';
import { useI18n } from '../../i18n';
import { useWorkspace } from '../../state/workspaceStore';
import type {
  ChatCitation,
  ChatHealth,
  ChatMessage,
  ChatSessionSummary,
  PaneNode,
} from '../../types/vault';
import { extractAtMentionQuery, parseInlineCitations } from '../../utils/chatCitations';
import { fuzzyScore } from '../../utils/markdown';

const SCOPE_FOLDERS_FALLBACK: string[] = [];

function collectOpenMarkdownPaths(node: PaneNode): string[] {
  if (node.type === 'leaf') {
    return node.tabs
      .filter((t) => t.kind === 'markdown' && t.path)
      .map((t) => t.path as string);
  }
  return [
    ...collectOpenMarkdownPaths(node.children[0]),
    ...collectOpenMarkdownPaths(node.children[1]),
  ];
}

export function AiChatPanel() {
  const { tx } = useI18n();
  const {
    config,
    files,
    rootPane,
    activeNotePath,
    buffers,
    openFile,
    setHoverPreview,
    setModal,
    refreshProposalsCount,
    requestConfirm,
    notify,
  } = useWorkspace();

  const [health, setHealth] = useState<ChatHealth | null>(null);
  const [sessions, setSessions] = useState<ChatSessionSummary[]>([]);
  const [sessionId, setSessionId] = useState<string>('');
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState('');
  const [cursorPos, setCursorPos] = useState(0);
  const [mentionIdx, setMentionIdx] = useState(0);
  const [streaming, setStreaming] = useState(false);
  const [selectedFolders, setSelectedFolders] = useState<string[]>([]);
  const [includeOpenTabs, setIncludeOpenTabs] = useState(true);
  const [explicitPaths, setExplicitPaths] = useState<string[]>([]);

  const abortRef = useRef<AbortController | null>(null);
  const activeSessionRef = useRef<string>('');
  const threadEndRef = useRef<HTMLDivElement | null>(null);

  const mdFiles = useMemo(() => files.filter((f) => f.kind === 'markdown' && !f.is_meta), [files]);

  const loadHealthAndSessions = useCallback(async () => {
    try {
      const [h, s] = await Promise.all([api.chatHealth(), api.chatSessions()]);
      setHealth(h);
      setSessions(s.sessions || []);
    } catch {
      // ignore initial error
    }
  }, []);

  useEffect(() => {
    void loadHealthAndSessions();
  }, [loadHealthAndSessions]);

  useEffect(() => {
    threadEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [messages, streaming]);

  const mentionMatch = useMemo(() => extractAtMentionQuery(input, cursorPos), [input, cursorPos]);

  const mentionCandidates = useMemo(() => {
    if (!mentionMatch) return [];
    const q = mentionMatch.query.trim();
    if (!q) return mdFiles.slice(0, 6);
    return mdFiles
      .map((f) => ({ f, score: Math.max(fuzzyScore(q, f.stem), fuzzyScore(q, f.path) * 0.9) }))
      .filter((x) => x.score > 0)
      .sort((a, b) => b.score - a.score)
      .slice(0, 6)
      .map((x) => x.f);
  }, [mentionMatch, mdFiles]);

  const selectSession = async (nextId: string) => {
    if (streaming) return;
    setSessionId(nextId);
    activeSessionRef.current = nextId;
    if (!nextId) {
      setMessages([]);
      return;
    }
    try {
      const res = await api.chatSessionMessages(nextId);
      setMessages(res.messages || []);
    } catch (err) {
      notify(`${tx('세션 로드 실패', 'Failed to load session')}: ${String(err)}`, 'error');
    }
  };

  const handleDeleteSession = async () => {
    if (!sessionId || streaming) return;
    const ok = await requestConfirm({
      title: tx('채팅 세션 삭제', 'Delete Chat Session'),
      message: tx('현재 대화 기록을 영구 삭제할까요?\n삭제 후에는 되돌릴 수 없습니다.', 'Permanently delete this chat session? This cannot be undone.'),
      confirmLabel: tx('삭제', 'Delete'),
      danger: true,
    });
    if (!ok) return;
    try {
      await api.chatDeleteSession(sessionId);
      setSessionId('');
      activeSessionRef.current = '';
      setMessages([]);
      await loadHealthAndSessions();
      notify(tx('채팅 세션을 삭제했습니다.', 'Chat session deleted.'));
    } catch (err) {
      notify(`${tx('세션 삭제 실패', 'Failed to delete session')}: ${String(err)}`, 'error');
    }
  };

  const toggleFolder = (folder: string) => {
    setSelectedFolders((prev) =>
      prev.includes(folder) ? prev.filter((f) => f !== folder) : [...prev, folder]
    );
  };

  useEffect(() => {
    setMentionIdx(0);
  }, [mentionMatch?.query, Boolean(mentionMatch)]);

  const insertMention = (path: string) => {
    if (!mentionMatch) return;
    setExplicitPaths((prev) => (prev.includes(path) ? prev : [...prev, path]));
    const nextInput = `${input.slice(0, mentionMatch.start)}${input.slice(mentionMatch.end)}`.replace(/^\s+/, '');
    setInput(nextInput);
    setCursorPos(0);
    setMentionIdx(0);
  };

  const handleAbort = () => {
    abortRef.current?.abort();
    abortRef.current = null;
    if (activeSessionRef.current) {
      void api.chatAbort(activeSessionRef.current).catch(() => {});
    }
    setStreaming(false);
  };

  const handleSend = async () => {
    const prompt = input.trim();
    if (!prompt || streaming) return;
    setInput('');
    setStreaming(true);

    const openTabs = includeOpenTabs
      ? Array.from(new Set(collectOpenMarkdownPaths(rootPane)))
      : [];

    const tempUserId = `tmp_u_${Date.now()}`;
    const tempAsstId = `tmp_a_${Date.now()}`;
    const nowIso = new Date().toISOString();

    setMessages((prev) => [
      ...prev,
      { id: tempUserId, role: 'user', content: prompt, created_at: nowIso, citations: [] },
      { id: tempAsstId, role: 'assistant', content: '', created_at: nowIso, citations: [] },
    ]);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await streamChat(
        {
          session_id: sessionId || undefined,
          prompt,
          scope: {
            folders: selectedFolders,
            explicit_paths: explicitPaths,
            open_tab_paths: openTabs,
            top_k: 6,
          },
        },
        {
          onMeta: (meta) => {
            setSessionId(meta.session_id);
            activeSessionRef.current = meta.session_id;
            setMessages((prev) =>
              prev.map((m) => (m.id === tempUserId ? meta.user_message : m))
            );
          },
          onCitation: (cit) => {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAsstId ? { ...m, citations: [...m.citations, cit] } : m
              )
            );
          },
          onToken: (delta) => {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAsstId ? { ...m, content: m.content + delta } : m
              )
            );
          },
          onError: (errText) => {
            const hint = tx('\n설정(Ctrl+,) → 자동화·AI에서 CLI 로그인/연결 상태를 확인하세요.', '\nCheck CLI login/connection in Settings (Ctrl+,) → Automation & AI.');
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAsstId
                  ? { ...m, content: m.content ? `${m.content}\n\n⚠️ ${errText}${hint}` : `⚠️ ${errText}${hint}` }
                  : m
              )
            );
          },
          onDone: (done) => {
            setMessages((prev) =>
              prev.map((m) => (m.id === tempAsstId ? done.message : m))
            );
          },
        },
        controller.signal
      );
      await loadHealthAndSessions();
    } catch (err) {
      if ((err as { name?: string })?.name !== 'AbortError') {
        notify(`${tx('채팅 오류', 'Chat error')}: ${String(err)}`, 'error');
        setMessages((prev) =>
          prev.map((m) =>
            m.id === tempAsstId && !m.content
              ? { ...m, content: `⚠️ ${tx('오류', 'Error')}: ${String(err)}` }
              : m
          )
        );
      }
    } finally {
      abortRef.current = null;
      setStreaming(false);
    }
  };

  const handleProposeToActiveNote = async (content: string) => {
    if (!activeNotePath) {
      notify(tx('열려 있는 마크다운 노트가 없습니다.', 'No active Markdown note is open.'), 'error');
      return;
    }
    const buf = buffers[activeNotePath];
    const baseText = buf?.draft ?? buf?.detail.content ?? '';
    const nextContent = `${baseText.trimEnd()}\n\n${content.trim()}\n`;
    try {
      await api.createProposal(
        activeNotePath,
        nextContent,
        tx('AI 채팅 답변 반영', 'Apply AI chat response'),
        health?.backend_id || 'chat'
      );
      await refreshProposalsCount();
      notify(
        tx(
          `Diff 제안 등록 완료: ${activeNotePath} (Ctrl+Shift+R로 검수)`,
          `Diff proposal created: ${activeNotePath} (review with Ctrl+Shift+R)`
        )
      );
    } catch (err) {
      notify(`${tx('Diff 제안 실패', 'Failed to create proposal')}: ${String(err)}`, 'error');
    }
  };

  const renderAssistantText = (msg: ChatMessage) => {
    const citByIdx = new Map<number, ChatCitation>();
    for (const c of msg.citations || []) citByIdx.set(c.index, c);
    const tokens = parseInlineCitations(msg.content);
    if (tokens.length === 0) {
      return (
        <span className={streaming ? 'pulse-text' : undefined} style={{ color: 'var(--text-faint)' }}>
          {streaming ? tx('답변을 준비하는 중…', 'Thinking…') : ''}
        </span>
      );
    }
    return tokens.map((tok, i) => {
      if (tok.type === 'text') return <span key={i}>{tok.value}</span>;
      const cit = citByIdx.get(tok.index);
      if (!cit) return <span key={i}>[{tok.index}]</span>;
      return (
        <button
          key={i}
          className="citation-chip"
          title={`${cit.title} (${cit.path}${cit.line > 0 ? `:${cit.line}` : ''})`}
          onMouseEnter={(e) => setHoverPreview({ target: cit.path, x: e.clientX, y: e.clientY })}
          onMouseLeave={() => setHoverPreview(null)}
          onClick={() => openFile(cit.path, { targetLine: cit.line > 0 ? cit.line : undefined })}
        >
          [{tok.index}]
        </button>
      );
    });
  };

  return (
    <div className="chat-panel">
      {/* Top session & backend status bar */}
      <div className="chat-topbar">
        <select
          className="ui-input chat-session-select"
          value={sessionId}
          disabled={streaming}
          onChange={(e) => void selectSession(e.target.value)}
        >
          <option value="">{tx('+ 새 대화', '+ New chat')}</option>
          {sessions.map((s) => (
            <option key={s.id} value={s.id}>
              {s.title} ({s.message_count})
            </option>
          ))}
        </select>
        <button
          className="icon-btn"
          title={tx('새 대화', 'New chat')}
          disabled={streaming}
          onClick={() => void selectSession('')}
        >
          <Plus size={13.5} />
        </button>
        {sessionId && (
          <button
            className="icon-btn"
            title={tx('현재 세션 삭제', 'Delete current session')}
            disabled={streaming}
            onClick={() => void handleDeleteSession()}
          >
            <Trash2 size={13} />
          </button>
        )}
        <button
          className={`chip ${health?.mode && health.mode !== 'rag-fallback' && health.mode !== 'disabled' ? 'ok' : 'warn'}`}
          title={health?.install_hint || tx('클릭하여 AI 설정 열기', 'Click to open AI settings')}
          onClick={() => setModal('settings')}
          style={{ flexShrink: 0, cursor: 'pointer' }}
        >
          {health?.mode === 'ollama'
            ? 'Ollama'
            : health?.mode === 'openai-compatible'
              ? 'OpenAI'
              : health?.mode === 'anthropic'
                ? 'Claude'
                : health?.mode === 'cli'
                  ? 'AI CLI'
                  : tx('로컬 RAG', 'Local RAG')}
        </button>
      </div>

      {/* Scope filter bar */}
      <div className="chat-scope-bar">
        <button
          className={`chip ${selectedFolders.length === 0 ? 'accent' : ''}`}
          onClick={() => setSelectedFolders([])}
        >
          {tx('전체', 'All')}
        </button>
        {(config?.categories?.length ? config.categories : SCOPE_FOLDERS_FALLBACK).map((f) => (
          <button
            key={f}
            className={`chip ${selectedFolders.includes(f) ? 'accent' : ''}`}
            onClick={() => toggleFolder(f)}
          >
            {f}
          </button>
        ))}
        <button
          className={`chip ${includeOpenTabs ? 'ok' : ''}`}
          title={tx('현재 열려 있는 마크다운 탭을 우선 참고', 'Prioritize currently open Markdown tabs')}
          onClick={() => setIncludeOpenTabs((v) => !v)}
        >
          {tx('열린 탭', 'Open tabs')}
        </button>
      </div>

      {explicitPaths.length > 0 && (
        <div className="chat-explicit-bar">
          {explicitPaths.map((p) => (
            <span key={p} className="chip accent" style={{ gap: 3 }}>
              @{p.split('/').pop()?.replace(/\.md$/i, '')}
              <X
                size={11}
                style={{ cursor: 'pointer' }}
                onClick={() => setExplicitPaths((prev) => prev.filter((x) => x !== p))}
              />
            </span>
          ))}
        </div>
      )}

      {/* Messages */}
      <div className="chat-thread">
        {messages.length === 0 && (
          <div className="insp-card" style={{ cursor: 'default', fontSize: 12, color: 'var(--text-faint)' }}>
            <div style={{ fontWeight: 600, color: 'var(--text-normal)', marginBottom: 4 }}>
              {tx('Stratum RAG 채팅', 'Stratum RAG Chat')}
            </div>
            <div>
              {tx(
                '볼트 노트를 근거로 질문하거나 `@`로 특정 노트를 지정해 물어보세요.',
                'Ask questions grounded in your vault or use `@` to mention specific notes.'
              )}
            </div>
            {health && (health.mode === 'rag-fallback' || health.mode === 'disabled') && (
              <div style={{ marginTop: 6, color: 'rgb(var(--color-orange-rgb))' }}>
                {tx(
                  '현재 외부 LLM 미연결 상태 (로컬 RAG 요약 폴백). 상단 `로컬 RAG` 칩을 눌러 Ollama / API / CLI를 연결할 수 있습니다.',
                  'No external LLM connected (Local RAG summary fallback). Click the `Local RAG` chip above to connect Ollama, an API, or a CLI.'
                )}
              </div>
            )}
          </div>
        )}

        {messages.map((msg) => (
          <div key={msg.id} className={`chat-msg ${msg.role}`}>
            <div className="chat-msg-body">
              {msg.role === 'assistant' ? renderAssistantText(msg) : msg.content}
            </div>
            {msg.role === 'assistant' && msg.citations.length > 0 && (
              <div className="chat-citations">
                {msg.citations.map((cit) => (
                  <button
                    key={`${msg.id}_cit_${cit.index}`}
                    className="citation-chip"
                    onMouseEnter={(e) => setHoverPreview({ target: cit.path, x: e.clientX, y: e.clientY })}
                    onMouseLeave={() => setHoverPreview(null)}
                    onClick={() => openFile(cit.path, { targetLine: cit.line > 0 ? cit.line : undefined })}
                  >
                    [{cit.index}] {cit.title}
                  </button>
                ))}
              </div>
            )}
            {msg.role === 'assistant' && msg.content && !streaming && activeNotePath && (
              <div style={{ marginTop: 6, display: 'flex', justifyContent: 'flex-end' }}>
                <button
                  className="chip accent"
                  title={tx('현재 열린 노트에 Diff 제안으로 등록', 'Propose as Diff edit on active note')}
                  onClick={() => void handleProposeToActiveNote(msg.content)}
                >
                  <FileDiff size={11} />
                  {tx('현재 노트에 Diff 제안', 'Propose Diff')}
                </button>
              </div>
            )}
          </div>
        ))}
        <div ref={threadEndRef} />
      </div>

      {/* Input box with @mention popover */}
      <div className="chat-input-wrap">
        {mentionMatch && mentionCandidates.length > 0 && (
          <div className="chat-mention-popover">
            {mentionCandidates.map((f, idx) => (
              <button
                key={f.path}
                className={`chat-mention-item ${idx === mentionIdx ? 'selected' : ''}`}
                onMouseEnter={() => setMentionIdx(idx)}
                onClick={() => insertMention(f.path)}
              >
                <span style={{ fontWeight: 600 }}>{f.stem}</span>
                <span style={{ fontSize: 10.5, color: 'var(--text-faint)' }}>{f.category}</span>
              </button>
            ))}
          </div>
        )}
        <textarea
          className="ui-input chat-textarea"
          rows={2}
          placeholder={tx('질문 입력… (@노트명 지정, Enter 전송)', 'Ask anything… (@note to mention, Enter to send)')}
          value={input}
          onChange={(e) => {
            setInput(e.target.value);
            setCursorPos(e.target.selectionStart ?? e.target.value.length);
          }}
          onClick={(e) => setCursorPos((e.target as HTMLTextAreaElement).selectionStart ?? input.length)}
          onKeyUp={(e) => setCursorPos((e.target as HTMLTextAreaElement).selectionStart ?? input.length)}
          onKeyDown={(e) => {
            if (mentionMatch && mentionCandidates.length > 0) {
              if (e.key === 'ArrowDown') {
                e.preventDefault();
                setMentionIdx((i) => Math.min(mentionCandidates.length - 1, i + 1));
                return;
              }
              if (e.key === 'ArrowUp') {
                e.preventDefault();
                setMentionIdx((i) => Math.max(0, i - 1));
                return;
              }
              if (e.key === 'Enter' || e.key === 'Tab') {
                e.preventDefault();
                const picked = mentionCandidates[mentionIdx] || mentionCandidates[0];
                if (picked) insertMention(picked.path);
                return;
              }
              if (e.key === 'Escape') {
                e.preventDefault();
                setCursorPos(0);
                return;
              }
            }
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              void handleSend();
            }
          }}
        />
        {streaming ? (
          <button className="ui-btn" onClick={handleAbort} title={tx('응답 중단', 'Stop response')}>
            <Square size={12} />
            {tx('중단', 'Stop')}
          </button>
        ) : (
          <button
            className="ui-btn primary"
            disabled={!input.trim()}
            onClick={() => void handleSend()}
            title={tx('전송', 'Send')}
          >
            <Send size={12} />
          </button>
        )}
      </div>
    </div>
  );
}
