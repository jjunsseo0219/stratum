import type {
  AutomationConfig,
  AutomationEvent,
  AutomationStatusResponse,
  ChatCitation,
  ChatContextScope,
  ChatHealth,
  ChatMessage,
  ChatProvider,
  ChatSessionSummary,
  ChronicleResponse,
  ChronicleRetrospectiveResponse,
  EditProposalDetail,
  EditProposalSummary,
  GitStatusResponse,
  Graph3DData,
  HandoffCard,
  HandoffCardsResponse,
  InboxItem,
  InboxListResponse,
  LintReport,
  LocalGraphData,
  NoteDetail,
  ObsidianConfig,
  OfficeHealth,
  OpenNoteRequestEvent,
  PluginInspectResponse,
  PluginManifestSummary,
  PluginsListResponse,
  PropertyCountItem,
  ProposalStatus,
  RecoverySnapshotFull,
  RecoverySnapshotMeta,
  RelatedNoteItem,
  SearchConfigResponse,
  SearchProvider,
  SearchReindexResponse,
  SearchResponse,
  SynapseItem,
  SyncStatus,
  TagCountItem,
  TimelineDiffResponse,
  TimelineEvent,
  TimelineSource,
  VaultTreeResponse,
  WikilinkSuggestion,
} from '../types/vault';
import { getBackendConfig } from './desktop';

let baseUrl = 'http://127.0.0.1:18765';
let authToken = '';
let rawTicket = '';
let ticketRefreshTimer: number | null = null;
let initialized = false;
let initPromise: Promise<void> | null = null;

async function refreshRawTicket(): Promise<void> {
  if (!authToken) return;
  try {
    const res = await fetch(`${baseUrl}/api/auth/ticket`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Stratum-Token': authToken,
      },
      body: JSON.stringify({ scope: 'raw' }),
    });
    if (res.ok) {
      const data = (await res.json()) as { ticket?: string };
      if (data.ticket) rawTicket = data.ticket;
    }
  } catch {
    // ignore; will retry on next interval
  }
}

export async function initApiClient(): Promise<void> {
  if (initialized) return;
  if (initPromise) return initPromise;
  initPromise = (async () => {
    try {
      const cfg = await getBackendConfig();
      if (cfg) {
        if (cfg.baseUrl) baseUrl = cfg.baseUrl.replace(/\/+$/, '');
        if (cfg.token) authToken = cfg.token;
      } else {
        const params = new URLSearchParams(window.location.search);
        const paramUrl = params.get('api');
        if (paramUrl) baseUrl = paramUrl.replace(/\/+$/, '');
      }
      initialized = true;
      if (authToken) {
        await refreshRawTicket();
        if (ticketRefreshTimer === null && typeof window !== 'undefined') {
          ticketRefreshTimer = window.setInterval(() => {
            void refreshRawTicket();
          }, 10 * 60 * 1000);
        }
      }
    } catch (err) {
      initPromise = null;
      throw err;
    }
  })();
  return initPromise;
}

export async function reinitApiClient(): Promise<void> {
  if (ticketRefreshTimer !== null && typeof window !== 'undefined') {
    window.clearInterval(ticketRefreshTimer);
    ticketRefreshTimer = null;
  }
  initialized = false;
  initPromise = null;
  rawTicket = '';
  await initApiClient();
}

export function getApiBaseUrl(): string {
  return baseUrl;
}

export function getRawFileUrl(relPath: string): string {
  const qs = new URLSearchParams({ path: relPath });
  if (rawTicket) qs.set('ticket', rawTicket);
  return `${baseUrl}/api/files/raw?${qs.toString()}`;
}

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

function getActiveLocaleHeader(): 'ko' | 'en' {
  try {
    if (typeof window !== 'undefined') {
      const saved = window.localStorage?.getItem('stratum:lang');
      if (saved === 'ko' || saved === 'en') return saved;
      const nav = (window.navigator?.language || '').toLowerCase();
      return nav.startsWith('ko') ? 'ko' : 'en';
    }
  } catch {
    // ignore storage errors
  }
  return 'en';
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  await initApiClient();
  const isFormData = typeof FormData !== 'undefined' && init?.body instanceof FormData;
  const headers: Record<string, string> = {
    'Accept-Language': getActiveLocaleHeader(),
    ...(init?.body && !isFormData ? { 'Content-Type': 'application/json' } : {}),
    ...(authToken ? { 'X-Stratum-Token': authToken } : {}),
    ...((init?.headers as Record<string, string>) || {}),
  };
  const res = await fetch(`${baseUrl}${path}`, { ...init, headers });
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const err = await res.json();
      if (err?.error) msg = String(err.error);
    } catch {
      // ignore parse failure
    }
    throw new ApiError(msg, res.status);
  }
  return res.json() as Promise<T>;
}

export const api = {
  health: () => req<{ status: string; app?: string }>('/api/health'),
  status: () =>
    req<{
      status: string;
      app?: string;
      vault_root?: string;
      vault_exists: boolean;
      pending_proposals?: number;
      queued_inbox?: number;
      review_exams?: number;
      review_handoffs?: number;
      automation?: { enabled: boolean; worker_running: boolean; last_run_at: string };
      sync: SyncStatus;
    }>('/api/status'),
  issueTicket: (scope: 'events' | 'raw') =>
    req<{ ok: boolean; scope: string; ticket: string; expires_in: number }>('/api/auth/ticket', {
      method: 'POST',
      body: JSON.stringify({ scope }),
    }),
  mcpSnippet: () =>
    req<{
      lang: string;
      command: string;
      script: string;
      vault_root: string;
      json: string;
      claude_cli: string;
      ai_prompt: string;
    }>('/api/mcp/snippet'),
  config: () => req<ObsidianConfig>('/api/config'),
  tree: (includePast = false) => req<VaultTreeResponse>(`/api/vault/tree?include_past=${includePast ? '1' : '0'}`),
  readNote: (path: string, opts?: { preview?: boolean }) =>
    req<NoteDetail>(`/api/notes/read?path=${encodeURIComponent(path)}${opts?.preview ? '&preview=1' : ''}`),
  saveNote: (path: string, content: string, recordRecovery = true) =>
    req<{ ok: boolean; path: string; mtime: number; mtime_str: string; size: number }>('/api/notes/save', {
      method: 'POST',
      body: JSON.stringify({ path, content, record_recovery: recordRecovery }),
    }),
  createNote: (path: string, content = '') =>
    req<{ ok: boolean; path: string }>('/api/notes/create', {
      method: 'POST',
      body: JSON.stringify({ path, content }),
    }),
  createFolder: (path: string) =>
    req<{ ok: boolean; path: string }>('/api/folders/create', {
      method: 'POST',
      body: JSON.stringify({ path }),
    }),
  renameEntry: (oldPath: string, newPath: string, updateLinks = true) =>
    req<{ ok: boolean; old_path: string; new_path: string; updated_links_files: string[] }>('/api/entries/rename', {
      method: 'POST',
      body: JSON.stringify({ old_path: oldPath, new_path: newPath, update_links: updateLinks }),
    }),
  deleteEntry: (path: string) =>
    req<{ ok: boolean; deleted_path: string; trash_name: string }>('/api/entries/delete', {
      method: 'POST',
      body: JSON.stringify({ path }),
    }),
  archiveNote: (path: string, reason = '', mode: 'snapshot' | 'move' = 'snapshot') =>
    req<{ ok: boolean; archive_path: string; mode: string }>('/api/notes/archive', {
      method: 'POST',
      body: JSON.stringify({ path, reason, mode }),
    }),
  search: (query: string, mode: 'hybrid' | 'text', category = '', useGraph = true, includePast = false) => {
    const qs = new URLSearchParams({
      q: query,
      mode,
      category,
      top_k: '20',
      use_graph: useGraph ? '1' : '0',
      include_past: includePast ? '1' : '0',
    });
    return req<SearchResponse>(`/api/search?${qs.toString()}`);
  },
  searchConfig: () => req<SearchConfigResponse>('/api/search/config'),
  updateSearchConfig: (patch: {
    provider?: SearchProvider;
    base_url?: string;
    model?: string;
    api_key?: string;
    clear_api_key?: boolean;
  }) =>
    req<{ ok: boolean } & SearchConfigResponse>('/api/search/config', {
      method: 'POST',
      body: JSON.stringify(patch),
    }),
  reindexSearch: (embed = false) =>
    req<SearchReindexResponse>('/api/search/reindex', {
      method: 'POST',
      body: JSON.stringify({ embed }),
    }),
  relatedNotes: (path: string, topK = 8) =>
    req<{ source: string; items: RelatedNoteItem[] }>(`/api/notes/related?path=${encodeURIComponent(path)}&top_k=${topK}`),
  suggestLinks: (path: string, text: string, topK = 6) =>
    req<{ suggestions: WikilinkSuggestion[] }>('/api/notes/suggest-links', {
      method: 'POST',
      body: JSON.stringify({ path, text, top_k: topK }),
    }),
  lint: () => req<LintReport>('/api/lint'),
  tags: () => req<{ tags: TagCountItem[] }>('/api/tags'),
  properties: () => req<{ properties: PropertyCountItem[] }>('/api/properties'),
  graph3d: (rebuild = false) => req<Graph3DData>(`/api/graph/3d?rebuild=${rebuild ? '1' : '0'}`),
  localGraph: (path: string, depth = 2) =>
    req<LocalGraphData>(`/api/graph/local?path=${encodeURIComponent(path)}&depth=${depth}`),
  graphSynapses: (limit = 20, includeLatent = false) =>
    req<{ synapses: SynapseItem[] }>(
      `/api/graph/synapses?limit=${limit}&include_latent=${includeLatent ? '1' : '0'}`
    ),
  decaySynapses: () =>
    req<{ ok: boolean; updated: number; pruned: number; synced: number; total: number }>(
      '/api/graph/synapses/decay',
      { method: 'POST' }
    ),
  recoveryList: (path: string) =>
    req<{ snapshots: RecoverySnapshotMeta[] }>(`/api/recovery/list?path=${encodeURIComponent(path)}`),
  recoveryRead: (id: string) => req<RecoverySnapshotFull>(`/api/recovery/read?id=${encodeURIComponent(id)}`),
  recoveryRestore: (path: string, id: string) =>
    req<{ ok: boolean; path: string }>('/api/recovery/restore', {
      method: 'POST',
      body: JSON.stringify({ path, id }),
    }),
  noteTimeline: (path: string) =>
    req<{ path: string; total: number; events: TimelineEvent[] }>(
      `/api/notes/timeline?path=${encodeURIComponent(path)}`
    ),
  noteTimelineDiff: (path: string, source: TimelineSource, ref: string) =>
    req<TimelineDiffResponse>(
      `/api/notes/timeline/diff?path=${encodeURIComponent(path)}&source=${encodeURIComponent(source)}&ref=${encodeURIComponent(ref)}`
    ),
  gitStatus: () => req<GitStatusResponse>('/api/git/status'),
  gitCommit: (message: string) =>
    req<{ ok: boolean; message?: string; output?: string; error?: string }>('/api/git/commit', {
      method: 'POST',
      body: JSON.stringify({ message }),
    }),
  plugins: () => req<PluginsListResponse>('/api/plugins'),
  togglePlugin: (pluginId: string, enabled: boolean) =>
    req<{ ok: boolean; plugin: PluginManifestSummary }>(`/api/plugins/${encodeURIComponent(pluginId)}/toggle`, {
      method: 'POST',
      body: JSON.stringify({ enabled }),
    }),
  inspectPluginZip: (file: File) => {
    const form = new FormData();
    form.append('file', file);
    return req<PluginInspectResponse>('/api/plugins/inspect', {
      method: 'POST',
      body: form,
    });
  },
  installPluginZip: (file: File) => {
    const form = new FormData();
    form.append('file', file);
    return req<{ ok: boolean; plugin: PluginManifestSummary }>('/api/plugins/install', {
      method: 'POST',
      body: form,
    });
  },
  uninstallPlugin: (pluginId: string) =>
    req<{ ok: boolean; id: string }>(`/api/plugins/${encodeURIComponent(pluginId)}`, {
      method: 'DELETE',
    }),
  proposals: (status: ProposalStatus | 'all' = 'pending') =>
    req<{ proposals: EditProposalSummary[]; pending_count: number }>(
      `/api/proposals?status=${encodeURIComponent(status)}`
    ),
  readProposal: (proposalId: string) =>
    req<EditProposalDetail>(`/api/proposals/${encodeURIComponent(proposalId)}`),
  createProposal: (path: string, content: string, reason = '', source = 'ui', requireReview = false) =>
    req<{ ok: boolean; auto_approved?: boolean; proposal: EditProposalSummary }>('/api/proposals', {
      method: 'POST',
      body: JSON.stringify({ path, content, reason, source, require_review: requireReview }),
    }),
  acceptProposal: (
    proposalId: string,
    opts:
      | boolean
      | { force?: boolean; note?: string; final_content?: string; decided_by?: 'user' | 'auto' } = false
  ) => {
    const body = typeof opts === 'boolean' ? { force: opts } : opts;
    return req<{ ok: boolean; proposal: EditProposalSummary }>(`/api/proposals/${encodeURIComponent(proposalId)}/accept`, {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },
  rejectProposal: (proposalId: string, note = '') =>
    req<{ ok: boolean; proposal: EditProposalSummary }>(`/api/proposals/${encodeURIComponent(proposalId)}/reject`, {
      method: 'POST',
      body: JSON.stringify({ note }),
    }),
  batchProposals: (action: 'accept' | 'reject', ids: string[], note = '') =>
    req<{
      ok: boolean;
      action: 'accept' | 'reject';
      succeeded: string[];
      conflicts: string[];
      errors: { id: string; error: string }[];
    }>('/api/proposals/batch', {
      method: 'POST',
      body: JSON.stringify({ action, ids, note }),
    }),
  requestOpenNote: (path: string, line?: number, split?: 'row' | 'column') =>
    req<{ ok: boolean; path: string; line?: number | null; split?: 'row' | 'column' | null }>('/api/ui/open-note', {
      method: 'POST',
      body: JSON.stringify({ path, line, split }),
    }),
  inboxItems: (status: 'all' | 'queued' | 'review_needed' | 'approved' | 'converted' | 'processed' = 'all', pluginId = '') => {
    const qs = new URLSearchParams({ status });
    if (pluginId) qs.set('plugin_id', pluginId);
    return req<InboxListResponse>(`/api/inbox/items?${qs.toString()}`);
  },
  inboxSubmit: (filePath: string, pluginId = 'general', copyToInbox = true) =>
    req<{ ok: boolean; duplicate: boolean; sha256: string; item: InboxItem; message?: string }>('/api/inbox/submit', {
      method: 'POST',
      body: JSON.stringify({ file_path: filePath, plugin_id: pluginId, copy_to_inbox: copyToInbox }),
    }),
  inboxUpload: (file: File, pluginId = 'general') => {
    const form = new FormData();
    form.append('file', file);
    form.append('plugin_id', pluginId);
    return req<{ ok: boolean; duplicate: boolean; sha256: string; item: InboxItem; message?: string }>(
      '/api/inbox/upload',
      { method: 'POST', body: form }
    );
  },
  chatHealth: () => req<ChatHealth>('/api/chat/health'),
  chatUpdateConfig: (cfg: {
    provider?: ChatProvider;
    base_url?: string;
    api_key?: string;
    clear_api_key?: boolean;
    cli_command?: string;
    extra_args?: string[];
    model?: string;
  }) =>
    req<{ ok: boolean } & ChatHealth>('/api/chat/config', {
      method: 'POST',
      body: JSON.stringify(cfg),
    }),
  chatTest: () =>
    req<{ ok: boolean; provider: string; mode: string; detail: string }>('/api/chat/test', {
      method: 'POST',
    }),
  chatSessions: () => req<{ sessions: ChatSessionSummary[] }>('/api/chat/sessions'),
  chatSessionMessages: (sessionId: string) =>
    req<{ id: string; messages: ChatMessage[] }>(`/api/chat/sessions/${encodeURIComponent(sessionId)}`),
  chatDeleteSession: (sessionId: string) =>
    req<{ ok: boolean; id: string }>(`/api/chat/sessions/${encodeURIComponent(sessionId)}`, {
      method: 'DELETE',
    }),
  chatAbort: (sessionId: string) =>
    req<{ ok: boolean; session_id: string }>('/api/chat/abort', {
      method: 'POST',
      body: JSON.stringify({ session_id: sessionId }),
    }),
  examScan: () =>
    req<{ ok: boolean; scanned: number; added: InboxItem[]; duplicates: InboxItem[]; scan_dir: string }>(
      '/api/exam/scan',
      { method: 'POST' }
    ),
  examAnalyze: (body: { item_id?: string; file_path?: string; dpi?: number; jpeg_quality?: number }) =>
    req<{ ok: boolean; duplicate?: boolean; item: InboxItem; analysis?: Record<string, unknown> | null }>(
      '/api/exam/analyze',
      { method: 'POST', body: JSON.stringify(body) }
    ),
  examApprove: (itemId: string) =>
    req<{ ok: boolean; item: InboxItem; note_path: string }>('/api/exam/approve', {
      method: 'POST',
      body: JSON.stringify({ item_id: itemId }),
    }),
  handoffCards: (filters?: { status?: string; assignee?: string; area?: string }) => {
    const qs = new URLSearchParams();
    if (filters?.status) qs.set('status', filters.status);
    if (filters?.assignee) qs.set('assignee', filters.assignee);
    if (filters?.area) qs.set('area', filters.area);
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return req<HandoffCardsResponse>(`/api/handoff/cards${suffix}`);
  },
  handoffCreate: (payload: Partial<HandoffCard> & { title: string; source?: string }) =>
    req<{ ok: boolean; card: HandoffCard }>('/api/handoff/cards', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  handoffUpdate: (cardId: string, payload: Partial<HandoffCard> & { append_note?: string }) =>
    req<{ ok: boolean; card: HandoffCard }>(`/api/handoff/cards/${encodeURIComponent(cardId)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  handoffDelete: (cardId: string) =>
    req<{ ok: boolean; id: string }>(`/api/handoff/cards/${encodeURIComponent(cardId)}`, {
      method: 'DELETE',
    }),
  officeHealth: () => req<OfficeHealth>('/api/office/health'),
  officeScan: () =>
    req<{ ok: boolean; scanned: number; added: InboxItem[]; duplicates: InboxItem[]; scan_dir: string }>(
      '/api/office/scan',
      { method: 'POST' }
    ),
  officeConvert: (body: { item_id?: string; file_path?: string; category?: string; render_pdf?: boolean }) =>
    req<{ ok: boolean; duplicate?: boolean; item: InboxItem; conversion?: Record<string, unknown> | null }>(
      '/api/office/convert',
      { method: 'POST', body: JSON.stringify(body) }
    ),
  automationStatus: (limit = 25) => req<AutomationStatusResponse>(`/api/automation/status?limit=${limit}`),
  automationUpdateConfig: (patch: Partial<AutomationConfig>) =>
    req<AutomationStatusResponse>('/api/automation/config', {
      method: 'POST',
      body: JSON.stringify(patch),
    }),
  automationRunNow: (forceImmediate = true) =>
    req<{ ok: boolean; cycle: Record<string, unknown>; status: AutomationStatusResponse }>('/api/automation/run-now', {
      method: 'POST',
      body: JSON.stringify({ force_immediate: forceImmediate }),
    }),
  chronicle: (params?: {
    period?: string;
    start_date?: string;
    end_date?: string;
    category?: string;
    include_lint?: boolean;
    limit?: number;
  }) => {
    const qs = new URLSearchParams();
    if (params?.period) qs.set('period', params.period);
    if (params?.start_date) qs.set('start_date', params.start_date);
    if (params?.end_date) qs.set('end_date', params.end_date);
    if (params?.category) qs.set('category', params.category);
    if (params?.include_lint) qs.set('include_lint', '1');
    if (params?.limit) qs.set('limit', String(params.limit));
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return req<ChronicleResponse>(`/api/chronicle${suffix}`);
  },
  chronicleRetrospective: (body: {
    period?: string;
    start_date?: string;
    end_date?: string;
    category?: string;
    include_lint?: boolean;
    save_to_vault?: boolean;
    target_path?: string;
  }) =>
    req<ChronicleRetrospectiveResponse>('/api/chronicle/retrospective', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
};

export interface ChatStreamHandlers {
  onMeta?: (payload: {
    session_id: string;
    backend_id: string;
    provider?: ChatProvider;
    mode: 'cli' | 'ollama' | 'openai-compatible' | 'anthropic' | 'rag-fallback' | 'disabled';
    citation_count: number;
    user_message: ChatMessage;
  }) => void;
  onCitation?: (citation: ChatCitation) => void;
  onToken?: (delta: string) => void;
  onError?: (error: string) => void;
  onDone?: (payload: { session_id: string; message: ChatMessage; aborted: boolean }) => void;
}

export async function streamChat(
  payload: { session_id?: string; prompt: string; scope?: ChatContextScope; lang?: 'ko' | 'en' },
  handlers: ChatStreamHandlers,
  signal?: AbortSignal
): Promise<void> {
  await initApiClient();
  const activeLang = payload.lang || getActiveLocaleHeader();
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    Accept: 'text/event-stream',
    'Accept-Language': activeLang,
    ...(authToken ? { 'X-Stratum-Token': authToken } : {}),
  };
  const res = await fetch(`${baseUrl}/api/chat/stream`, {
    method: 'POST',
    headers,
    body: JSON.stringify({ ...payload, lang: activeLang }),
    signal,
  });
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const err = await res.json();
      if (err?.error) msg = String(err.error);
    } catch {
      // ignore
    }
    throw new ApiError(msg, res.status);
  }
  if (!res.body) throw new Error('Streaming response body unavailable');

  const reader = res.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';

  const dispatchBlock = (block: string) => {
    let eventName = 'message';
    const dataLines: string[] = [];
    for (const rawLine of block.split(/\r?\n/)) {
      if (rawLine.startsWith('event:')) {
        eventName = rawLine.slice(6).trim();
      } else if (rawLine.startsWith('data:')) {
        dataLines.push(rawLine.slice(5).trimStart());
      }
    }
    if (dataLines.length === 0) return;
    const rawData = dataLines.join('\n');
    try {
      const parsed = JSON.parse(rawData);
      if (eventName === 'meta') handlers.onMeta?.(parsed);
      else if (eventName === 'citation') handlers.onCitation?.(parsed as ChatCitation);
      else if (eventName === 'token') handlers.onToken?.(String(parsed.delta || ''));
      else if (eventName === 'error') handlers.onError?.(String(parsed.error || (activeLang === 'ko' ? '알 수 없는 오류' : 'Unknown error')));
      else if (eventName === 'done') handlers.onDone?.(parsed);
    } catch {
      // ignore malformed SSE chunk
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split(/\r?\n\r?\n/);
    buffer = parts.pop() || '';
    for (const part of parts) {
      if (part.trim()) dispatchBlock(part);
    }
  }
  if (buffer.trim()) dispatchBlock(buffer);
}

export interface ServerEventHandlers {
  onVaultChanged?: (payload: { added: string[]; removed: string[]; modified: string[] }) => void;
  onOpenNoteRequested?: (payload: OpenNoteRequestEvent) => void;
  onProposalCreated?: (payload: EditProposalSummary) => void;
  onProposalUpdated?: (payload: EditProposalSummary) => void;
  onInboxSubmitted?: (payload: InboxItem) => void;
  onExamAnalyzed?: (payload: InboxItem) => void;
  onExamUpdated?: (payload: InboxItem) => void;
  onHandoffChanged?: (payload: { action: string; card?: HandoffCard; id?: string }) => void;
  onOfficeConverted?: (payload: InboxItem) => void;
  onAutomationEvent?: (payload: AutomationEvent) => void;
}

export function subscribeServerEvents(handlers: ServerEventHandlers): () => void {
  let closed = false;
  let es: EventSource | null = null;
  let retryTimer: number | null = null;

  const connect = async () => {
    await initApiClient();
    if (closed) return;
    let qs = '';
    if (authToken) {
      try {
        const res = await api.issueTicket('events');
        if (res.ticket) qs = `?ticket=${encodeURIComponent(res.ticket)}`;
      } catch {
        if (!closed) {
          retryTimer = window.setTimeout(connect, 3000);
        }
        return;
      }
    }
    if (closed) return;
    es = new EventSource(`${baseUrl}/api/events${qs}`);
    const bind = <T,>(eventName: string, fn?: (data: T) => void) => {
      if (!fn) return;
      es?.addEventListener(eventName, (ev) => {
        try {
          fn(JSON.parse((ev as MessageEvent).data) as T);
        } catch {
          // ignore malformed event
        }
      });
    };
    bind('vault_changed', handlers.onVaultChanged);
    bind('open_note_requested', handlers.onOpenNoteRequested);
    bind('proposal_created', handlers.onProposalCreated);
    bind('proposal_updated', handlers.onProposalUpdated);
    bind('inbox_submitted', handlers.onInboxSubmitted);
    bind('exam_analyzed', handlers.onExamAnalyzed);
    bind('exam_updated', handlers.onExamUpdated);
    bind('handoff_changed', handlers.onHandoffChanged);
    bind('office_converted', handlers.onOfficeConverted);
    bind('automation_event', handlers.onAutomationEvent);
    es.onerror = () => {
      es?.close();
      es = null;
      if (!closed) {
        retryTimer = window.setTimeout(connect, 3000);
      }
    };
  };

  void connect();
  return () => {
    closed = true;
    if (retryTimer !== null) window.clearTimeout(retryTimer);
    es?.close();
  };
}

export function subscribeVaultEvents(
  onChange: (payload: { added: string[]; removed: string[]; modified: string[] }) => void
): () => void {
  return subscribeServerEvents({ onVaultChanged: onChange });
}
