export type PaletteId = 'terra-amber' | 'slate-violet' | 'sage-pine' | 'nord-cyan';

export interface ObsidianGraphConfig {
  showTags: boolean;
  showAttachments: boolean;
  hideUnresolved: boolean;
  showOrphans: boolean;
  centerStrength: number;
  repelStrength: number;
  linkStrength: number;
  linkDistance: number;
}

export interface ObsidianConfig {
  vault_root: string;
  vault_name: string;
  use_real_rag: boolean;
  theme: 'dark' | 'light';
  showInlineTitle: boolean;
  readableLineLength: boolean;
  strictLineBreaks: boolean;
  foldHeading: boolean;
  foldIndent: boolean;
  alwaysUpdateLinks: boolean;
  hideSubFolders: boolean;
  categories: string[];
  categoryColors: Record<string, string>;
  graph: ObsidianGraphConfig;
}

export type FileKind = 'markdown' | 'pdf' | 'image';

export interface VaultFileNode {
  type: 'file';
  kind: FileKind;
  ext: string;
  name: string;
  stem: string;
  path: string;
  category: string;
  size: number;
  mtime: number;
  mtime_str: string;
  is_meta: boolean;
}

export interface VaultFolderNode {
  type: 'folder';
  name: string;
  path: string;
  children: VaultTreeNode[];
  count: number;
}

export type VaultTreeNode = VaultFileNode | VaultFolderNode;

export interface VaultTreeResponse {
  vault_name: string;
  vault_root: string;
  total_markdown: number;
  total_files: number;
  category_counts: Record<string, number>;
  tree: VaultTreeNode[];
  files: VaultFileNode[];
}

export interface HeadingItem {
  level: number;
  text: string;
  line: number;
}

export interface OutgoingLink {
  target: string;
  heading: string;
  alias: string;
  raw: string;
  embed: boolean;
  is_asset: boolean;
  line: number;
  context: string;
  resolved_path: string | null;
  resolved_title: string | null;
}

export interface BacklinkItem {
  source_path: string;
  source_title: string;
  category: string;
  line: number;
  context: string;
  alias: string;
  heading: string;
}

export interface NoteDetail {
  path: string;
  name: string;
  stem: string;
  title: string;
  category: string;
  color: string;
  tags: string[];
  summary: string;
  frontmatter: Record<string, unknown>;
  has_frontmatter: boolean;
  content: string;
  body: string;
  headings: HeadingItem[];
  outgoing: OutgoingLink[];
  backlinks: BacklinkItem[];
  word_count: number;
  char_count: number;
  mtime: number;
  mtime_str: string;
  schema_issues: string[];
}

export interface SearchHit {
  path: string;
  title: string;
  category: string;
  tags: string[];
  summary: string;
  similarity: number;
  rrf_score: number;
  graph_boosted: boolean;
  matched_section: string;
  matched_chunk: string;
  related_notes?: { title: string; direction: string }[];
  date?: string;
  line?: number;
  score?: number;
}

export interface SearchResponse {
  mode: 'hybrid' | 'text';
  engine?: string;
  query: string;
  results: SearchHit[];
  bridge_paths: { hops: number; nodes: string[] }[];
  fallback_reason?: string;
}

export type SearchProvider = 'fts5' | 'ollama' | 'openai-compatible';

export interface SearchIndexStats {
  indexed_notes: number;
  embedded_notes: number;
  fts5_enabled: boolean;
  trigram_enabled?: boolean;
  lsa_sections?: number;
  alias_count?: number;
}

export interface SearchConfigResponse {
  provider: SearchProvider;
  base_url?: string;
  model: string;
  has_api_key: boolean;
  stats: SearchIndexStats;
}

export interface SearchReindexResponse {
  ok: boolean;
  updated: number;
  removed: number;
  embedded: number;
  embed_errors: number;
  stats: SearchIndexStats;
}

export interface RelatedNoteItem {
  path: string;
  title: string;
  stem: string;
  category: string;
  color: string;
  similarity: number;
  already_linked: boolean;
  summary: string;
}

export interface WikilinkSuggestion {
  path: string;
  stem: string;
  title: string;
  category: string;
  color: string;
  reason: string;
  score: number;
  insert_text: string;
}

export interface LintReport {
  total_checked: number;
  broken_links: {
    source_path: string;
    source_title: string;
    target: string;
    line: number;
    context: string;
  }[];
  orphans: { path: string; title: string; category: string }[];
  schema_issues: { path: string; title: string; category: string; missing: string[] }[];
  summary: { broken_count: number; orphan_count: number; schema_count: number };
}

export interface TagCountItem {
  tag: string;
  count: number;
}

export interface PropertyCountItem {
  key: string;
  count: number;
  samples: string[];
}

export interface GraphDoc {
  doc_id: string;
  stem: string;
  title: string;
  category: string;
  color: string;
  tags: string[];
  summary: string;
  degree: number;
  is_orphan: boolean;
  is_meta?: boolean;
  status: string;
  initial_x: number;
  initial_z: number;
  cat_cx: number;
  cat_cz: number;
  latest_date: string;
  latest_y: number;
  version_count: number;
  preview: string;
}

export interface GraphVersionNode {
  id: string;
  doc_id: string;
  date: string;
  y: number;
  commit_hash: string;
  commit_msg: string;
  version_idx: number;
  version_total: number;
  is_latest: boolean;
  status: string;
}

export interface Graph3DData {
  generated_at: string;
  total_docs: number;
  total_versions: number;
  total_doc_links: number;
  total_tags: number;
  total_unresolved: number;
  unique_dates: string[];
  categories: Record<string, string>;
  ticks: { month: string; y: number }[];
  cat_centers: { category: string; x: number; z: number; color: string; count: number }[];
  docs: GraphDoc[];
  version_nodes: GraphVersionNode[];
  thread_edges: { source: string; target: string; doc_id: string }[];
  doc_links: {
    source_doc: string;
    target_doc: string;
    weight?: number;
    semantic_score?: number;
    structural_density?: number;
    co_access_count?: number;
  }[];
  unresolved_nodes: { id: string; label: string }[];
  unresolved_links: { source_doc: string; target_unresolved: string }[];
  tag_nodes: { id: string; label: string; tag: string; count: number }[];
  tag_links: { source_doc: string; target_tag: string }[];
}

export interface LocalGraphData {
  center: string;
  nodes: { id: string; title: string; stem: string; category: string; color: string; hop: number }[];
  edges: { source: string; target: string; hop: number; weight?: number }[];
}

export interface SynapseItem {
  src: string;
  src_title: string;
  src_category: string;
  dst: string;
  dst_title: string;
  dst_category: string;
  weight: number;
  semantic_score: number;
  structural_density: number;
  co_access_count: number;
  last_activated: number;
  is_explicit: boolean;
}

export interface RecoverySnapshotMeta {
  id: string;
  path: string;
  timestamp: number;
  timestamp_str: string;
  size: number;
}

export interface RecoverySnapshotFull extends RecoverySnapshotMeta {
  content: string;
}

export type TimelineSource = 'git' | 'past' | 'recovery' | 'proposal';

export interface TimelineEvent {
  id: string;
  source: TimelineSource;
  ref: string;
  label: string;
  date: string;
  timestamp: number;
  added?: number;
  removed?: number;
  size?: number;
  proposal_status?: ProposalStatus;
  decided_by?: 'user' | 'auto' | '';
  user_modified?: boolean;
  proposal_source?: string;
  reason?: string;
  resolution_note?: string;
  user_edit_stats?: { added: number; removed: number };
}

export interface TimelineDiffLine {
  type: 'ctx' | 'add' | 'del' | 'hunk';
  text: string;
  old_line: number | null;
  new_line: number | null;
}

export interface ProposalAuditDiff {
  id: string;
  status: ProposalStatus;
  source: string;
  reason: string;
  decided_by: 'user' | 'auto' | '';
  decided_at: string;
  resolution_note: string;
  user_modified: boolean;
  base_content: string;
  proposed_content: string;
  final_content: string;
  ai_diff_lines: TimelineDiffLine[];
  ai_stats: { added: number; removed: number };
  user_edit_diff_lines: TimelineDiffLine[];
  user_edit_stats: { added: number; removed: number };
  net_diff_lines: TimelineDiffLine[];
  net_stats: { added: number; removed: number };
}

export interface TimelineDiffResponse {
  path: string;
  source: TimelineSource;
  ref: string;
  snapshot_content: string;
  current_content: string;
  diff_lines: TimelineDiffLine[];
  truncated: boolean;
  stats: { added: number; removed: number };
  proposal_audit?: ProposalAuditDiff;
}

export interface GitStatusResponse {
  is_repo: boolean;
  branch?: string;
  last_commit?: string;
  changes: { status: string; path: string }[];
  change_count?: number;
  error?: string;
}

export interface SyncStatus {
  mode: string;
  rag_loaded: boolean;
  syncing: boolean;
  last_synced_file: string;
  last_synced_at: string;
  pending_count: number;
}

export type EditorViewMode = 'live' | 'reading' | 'source';

export type TabKind = 'markdown' | 'pdf' | 'image' | 'graph3d' | 'kanban' | 'chronicle';

export interface WorkspaceTab {
  id: string;
  kind: TabKind;
  path?: string; // vault relative path for markdown/pdf/image
  title: string;
  viewMode?: EditorViewMode;
  targetLine?: number;
  history: { kind: TabKind; path?: string; title: string }[];
  historyIdx: number;
}

export interface PaneLeaf {
  type: 'leaf';
  id: string;
  tabs: WorkspaceTab[];
  activeTabId: string | null;
}

export interface PaneSplit {
  type: 'split';
  id: string;
  direction: 'row' | 'column';
  children: [PaneNode, PaneNode];
  ratio: number;
}

export type PaneNode = PaneLeaf | PaneSplit;

export type LeftPanelMode = 'explorer' | 'search';
export type RightPanelMode = 'backlinks' | 'outgoing' | 'local-graph' | 'ai' | 'chat' | 'outline' | 'timeline' | 'tags' | 'properties';

export interface PluginManifestSummary {
  id: string;
  name: string;
  version: string;
  description: string;
  permissions: string[];
  contributes: Record<string, unknown>;
  default_enabled: boolean;
  enabled: boolean;
  valid: boolean;
  error: string;
  manifest_path: string;
  source?: 'bundled' | 'user';
  removable?: boolean;
  plugin_dir?: string;
  entry?: { backend?: string; mcp?: string };
  inbox_config?: { subdir: string; allowed_extensions: string[] } | null;
}

export interface PluginsListResponse {
  plugins: PluginManifestSummary[];
  plugins_dir: string;
  user_plugins_dir?: string;
}

export interface PluginInspectResponse {
  ok: boolean;
  sha256: string;
  file_count: number;
  total_bytes: number;
  files: string[];
  python_files: string[];
  has_backend_code: boolean;
  already_installed: boolean;
  plugin: {
    id: string;
    name: string;
    version: string;
    description: string;
    permissions: string[];
    contributes: Record<string, unknown>;
    entry: { backend?: string; mcp?: string };
    inbox_config: { subdir: string; allowed_extensions: string[] } | null;
    default_enabled: boolean;
  };
}

export interface PickInboxFileOptions {
  pluginId: string;
  subdir?: string;
  extensions?: string[];
  title?: string;
}

export type ProposalStatus = 'pending' | 'accepted' | 'rejected';

export interface EditProposalSummary {
  id: string;
  path: string;
  reason: string;
  source: string;
  status: ProposalStatus;
  created_at: string;
  updated_at: string;
  base_sha256: string;
  truncated: boolean;
  stats: { added: number; removed: number };
  resolution_note: string;
  require_review?: boolean;
  risk_level?: 'low' | 'medium' | 'high' | '';
  risk_reasons?: string[];
  auto_approved?: boolean;
  decided_by?: 'user' | 'auto' | '';
  decided_at?: string;
  user_modified?: boolean;
  user_edit_stats?: { added: number; removed: number };
}

export interface EditProposalDetail extends EditProposalSummary {
  base_content: string;
  proposed_content: string;
  final_content?: string;
  diff_lines: TimelineDiffLine[];
  user_edit_diff_lines?: TimelineDiffLine[];
}

export interface OpenNoteRequestEvent {
  path: string;
  line?: number | null;
  split?: 'row' | 'column' | null;
}

export interface InboxItem {
  id: string;
  sha256: string;
  plugin_id: string;
  subdir: string;
  filename: string;
  original_path: string;
  inbox_path: string;
  size: number;
  status: string;
  created_at: string;
  updated_at: string;
  output_note_path: string;
  compressed_pdf_path: string;
  original_bytes?: number;
  compressed_bytes?: number;
  saved_percent?: number;
  page_count?: number;
  analysis_mode?: string;
  source_format?: string;
  char_count?: number;
  target_category?: string;
  last_error?: string;
  error_count?: number;
}

export interface InboxListResponse {
  items: InboxItem[];
  queued_count: number;
  inbox_dir: string;
}

export interface ChatCitation {
  index: number;
  path: string;
  title: string;
  section: string;
  line: number;
  snippet: string;
  score: number;
}

export interface ChatContextScope {
  folders?: string[];
  tags?: string[];
  explicit_paths?: string[];
  open_tab_paths?: string[];
  include_past?: boolean;
  top_k?: number;
}

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant' | 'system' | 'tool';
  content: string;
  created_at: string;
  citations: ChatCitation[];
  metadata?: Record<string, unknown>;
}

export interface ChatSessionSummary {
  id: string;
  title: string;
  message_count: number;
  updated_at: string;
  mtime: number;
}

export type ChatProvider = 'rag-fallback' | 'ollama' | 'openai-compatible' | 'anthropic' | 'cli';

export interface ChatHealth {
  backend_id: string;
  display_name: string;
  provider?: ChatProvider;
  available: boolean;
  mode: 'cli' | 'ollama' | 'openai-compatible' | 'anthropic' | 'rag-fallback' | 'disabled';
  base_url?: string;
  has_api_key?: boolean;
  detected_cli: string | null;
  command: string;
  extra_args: string[];
  model: string;
  install_hint: string;
  plugin_enabled: boolean;
}

export interface RecentVaultEntry {
  path: string;
  name: string;
  lastOpenedAt: string;
  exists: boolean;
}

export type HandoffAssignee = '에이전트 B' | '에이전트 A' | '사용자' | string;
export type HandoffStatus = '대기' | '에이전트 B 진행 중' | '에이전트 A 진행 중' | '확인 필요' | '완료';
export type HandoffArea = string;
export type HandoffPriority = '높음' | '보통' | '낮음';
export type HandoffBox = 'from-gemini' | 'from-pickle' | 'done';

export interface HandoffCard {
  id: string;
  title: string;
  assignee: HandoffAssignee;
  status: HandoffStatus;
  area: HandoffArea;
  priority: HandoffPriority;
  summary: string;
  link: string;
  due_date: string;
  box: HandoffBox;
  body: string;
  filename: string;
  file_path: string;
  created_at: string;
  updated_at: string;
}

export interface HandoffCardsResponse {
  cards: HandoffCard[];
  review_count: number;
  handoff_dir: string;
  schema: {
    assignees: HandoffAssignee[];
    statuses: HandoffStatus[];
    areas: HandoffArea[];
    priorities: HandoffPriority[];
    boxes: HandoffBox[];
  };
}

export interface OfficeHealth {
  supported_extensions: string[];
  libreoffice_available: boolean;
  libreoffice_path: string | null;
  plugin_enabled: boolean;
  inbox_dir: string;
}

export interface AutomationConfig {
  enabled: boolean;
  poll_interval_sec: number;
  settle_sec: number;
  auto_process_exam: boolean;
  auto_process_office: boolean;
  auto_approve_exams: boolean;
  office_default_category: string;
  office_render_pdf: boolean;
  auto_approve_low_risk_proposals: boolean;
  auto_approve_new_notes: boolean;
  max_auto_approve_added_lines: number;
  max_auto_approve_removed_lines: number;
  protected_folders: string[];
}

export interface AutomationEvent {
  ts: string;
  kind: string;
  target: string;
  detail: string;
  proposal_id?: string;
  risk_level?: string;
  item_id?: string;
}

export interface AutomationStatusResponse {
  ok: boolean;
  config: AutomationConfig;
  worker_running: boolean;
  last_run_at: string;
  last_cycle: Record<string, unknown>;
  stats: Record<string, number>;
  recent_events: AutomationEvent[];
}

export type ChronicleSource = 'changelog' | 'proposal_audit' | 'wiki_log' | 'past' | 'git_timeline';

export interface ChronicleEvent {
  id: string;
  date: string;
  source: ChronicleSource;
  log_kind: string;
  path: string;
  title: string;
  category: string;
  color: string;
  tags: string[];
  label: string;
  summary: string;
  is_decision: boolean;
}

export interface ChronicleMonthlyBucket {
  month: string;
  total_events: number;
  by_category: Record<string, number>;
  top_tags: { tag: string; count: number }[];
}

export interface ChronicleInterestShifts {
  compared: boolean;
  early_label: string;
  late_label: string;
  rising_categories: { category: string; early_pct: number; late_pct: number; delta_pct: number }[];
  cooling_categories: { category: string; early_pct: number; late_pct: number; delta_pct: number }[];
  rising_tags: { tag: string; early_count: number; late_count: number; delta: number }[];
  fading_tags: { tag: string; early_count: number; late_count: number; delta: number }[];
}

export interface ChronicleEvolvedNote {
  path: string;
  title: string;
  category: string;
  revision_count: number;
  latest_date: string;
  latest_reason: string;
}

export interface ChronicleSummary {
  period: string;
  period_label: string;
  start_date: string;
  end_date: string;
  total_events: number;
  decision_count: number;
  changelog_count: number;
  wiki_log_count: number;
  past_snapshot_count: number;
  proposal_audit_count?: number;
  git_event_count: number;
  lint_skipped: number;
  active_notes_count: number;
  category_totals: Record<string, number>;
  top_tags: { tag: string; count: number }[];
}

export interface ChronicleResponse {
  ok: boolean;
  summary: ChronicleSummary;
  monthly_trends: ChronicleMonthlyBucket[];
  interest_shifts: ChronicleInterestShifts;
  top_evolved_notes: ChronicleEvolvedNote[];
  events: ChronicleEvent[];
  truncated: boolean;
}

export interface ChronicleRetrospectiveResponse {
  ok: boolean;
  period_label: string;
  suggested_path: string;
  saved_path: string;
  saved: boolean;
  markdown: string;
  summary: ChronicleSummary;
}

export interface DesktopActionResult {
  ok: boolean;
  error?: string;
}

export interface BackendLifecycleStatus {
  state: 'ready' | 'restarting' | 'crashed';
  attempt: number;
  maxAttempts: number;
  code?: number | null;
  signal?: string | null;
  logPath: string;
  message?: string;
}

declare global {
  interface Window {
    stratum?: {
      getBackendConfig: () => Promise<{ baseUrl: string; token: string; vaultRoot?: string }>;
      openExternal: (url: string) => Promise<void>;
      showInFolder: (relPath: string) => Promise<DesktopActionResult>;
      openWithDefaultApp: (relPath: string) => Promise<DesktopActionResult>;
      startFileDrag: (relPath: string) => void;
      pickInboxFile?: (
        options: PickInboxFileOptions | string
      ) => Promise<{ ok: boolean; canceled?: boolean; inboxPath?: string; filename?: string; error?: string }>;
      pickVaultFolder?: () => Promise<{ ok: boolean; canceled?: boolean; vaultRoot?: string; error?: string }>;
      listRecentVaults?: () => Promise<{ ok: boolean; current: string; vaults: RecentVaultEntry[] }>;
      switchVault?: (targetPath: string) => Promise<{ ok: boolean; vaultRoot?: string; error?: string }>;
      setLocale?: (locale: 'ko' | 'en') => Promise<{ ok: boolean; locale?: 'ko' | 'en' }>;
      getBackendStatus?: () => Promise<BackendLifecycleStatus | null>;
      restartBackend?: () => Promise<DesktopActionResult>;
      openBackendLogs?: () => Promise<DesktopActionResult & { logPath?: string }>;
      onBackendStatus?: (cb: (status: BackendLifecycleStatus) => void) => () => void;
      openVaultFolder?: () => Promise<DesktopActionResult>;
      trashFile?: (relPath: string) => Promise<DesktopActionResult>;
      platform: string;
    };
  }
}
