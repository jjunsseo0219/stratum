import { useEffect, useRef, useState } from 'react';
import { AlertTriangle, Bot, Copy, FolderOpen, MessageSquare, Palette, Play, Puzzle, RefreshCw, Settings, Trash2, Upload, X } from 'lucide-react';
import { api } from '../../api/client';
import { isDesktopApp, listRecentVaults, openVaultFolder, pickVaultFolder, switchVault } from '../../api/desktop';
import { useI18n } from '../../i18n';
import { useWorkspace } from '../../state/workspaceStore';
import type { AutomationConfig, AutomationStatusResponse, ChatHealth, ChatProvider, PaletteId, PluginInspectResponse, PluginManifestSummary, RecentVaultEntry, SearchConfigResponse, SearchProvider } from '../../types/vault';

const PERM_LABELS: Record<string, { ko: string; en: string }> = {
  'vault:read': { ko: '노트 읽기', en: 'Read notes' },
  'vault:write': { ko: '노트 수정', en: 'Edit notes' },
  'inbox:process': { ko: '외부 파일 처리', en: 'Process inbox files' },
  network: { ko: '네트워크', en: 'Network' },
  'ui:panel': { ko: '화면 패널', en: 'UI panel' },
  'ui:command': { ko: '명령어 등록', en: 'Register commands' },
  'shell:open': { ko: '기본 앱 열기', en: 'Open default app' },
};

const SENSITIVE_PERMS = new Set(['vault:write', 'inbox:process', 'network', 'shell:open']);

const PALETTE_OPTIONS: { id: PaletteId; label: string; labelEn: string; desc: string; descEn: string; swatch: string; sub: string }[] = [
  { id: 'terra-amber', label: '테라 앰버', labelEn: 'Terra Amber', desc: '기본 · 지층/사암', descEn: 'Default · Sandstone', swatch: '#e09145', sub: '#c26a27' },
  { id: 'slate-violet', label: '슬레이트 바이올렛', labelEn: 'Slate Violet', desc: '클래식 퍼플', descEn: 'Classic purple', swatch: '#8b5cf6', sub: '#a78bfa' },
  { id: 'sage-pine', label: '세이지 파인', labelEn: 'Sage Pine', desc: '차분한 그린', descEn: 'Calm green', swatch: '#4ca87b', sub: '#72c89e' },
  { id: 'nord-cyan', label: '노르드 시안', labelEn: 'Nord Cyan', desc: '쿨 블루/시안', descEn: 'Cool blue/cyan', swatch: '#4ea8cc', sub: '#7fd1f2' },
];

type SettingsTab = 'general' | 'appearance' | 'automation' | 'plugins';

export function SettingsModal() {
  const { locale, setLocale, tx } = useI18n();
  const [activeTab, setActiveTab] = useState<SettingsTab>('general');
  const {
    modal,
    setModal,
    config,
    theme,
    setTheme,
    palette,
    setPalette,
    readableLineLength,
    setReadableLineLength,
    includePast,
    setIncludePast,
    setAutomationEnabled,
    setPluginEnabledLocal,
    refreshPlugins: refreshWorkspacePlugins,
    notify,
  } = useWorkspace();

  const [plugins, setPlugins] = useState<PluginManifestSummary[]>([]);
  const [pluginsDir, setPluginsDir] = useState('');
  const [userPluginsDir, setUserPluginsDir] = useState('');
  const [pluginsLoading, setPluginsLoading] = useState(false);
  const [installingPlugin, setInstallingPlugin] = useState(false);
  const [inspectingPlugin, setInspectingPlugin] = useState(false);
  const [pendingInstall, setPendingInstall] = useState<{ file: File; inspection: PluginInspectResponse } | null>(null);
  const [trustConfirmed, setTrustConfirmed] = useState(false);
  const [uninstallingId, setUninstallingId] = useState<string | null>(null);
  const pluginFileInputRef = useRef<HTMLInputElement | null>(null);
  const [chatHealth, setChatHealth] = useState<ChatHealth | null>(null);
  const [chatProvider, setChatProvider] = useState<ChatProvider>('cli');
  const [chatBaseUrl, setChatBaseUrl] = useState('');
  const [chatApiKey, setChatApiKey] = useState('');
  const [cliCommand, setCliCommand] = useState('');
  const [cliExtraArgs, setCliExtraArgs] = useState('');
  const [cliModel, setCliModel] = useState('');
  const [savingChatCfg, setSavingChatCfg] = useState(false);
  const [recentVaults, setRecentVaults] = useState<RecentVaultEntry[]>([]);
  const [autoStatus, setAutoStatus] = useState<AutomationStatusResponse | null>(null);
  const [autoDraft, setAutoDraft] = useState<AutomationConfig | null>(null);
  const [savingAuto, setSavingAuto] = useState(false);
  const [runningAuto, setRunningAuto] = useState(false);
  const [checkingCli, setCheckingCli] = useState(false);
  const [changingVault, setChangingVault] = useState(false);
  const [mcpInfo, setMcpInfo] = useState<{ json: string; claude_cli: string; ai_prompt: string } | null>(null);
  const [searchCfg, setSearchCfg] = useState<SearchConfigResponse | null>(null);
  const [searchProvider, setSearchProvider] = useState<SearchProvider>('fts5');
  const [searchBaseUrl, setSearchBaseUrl] = useState('http://127.0.0.1:11434');
  const [searchModel, setSearchModel] = useState('bge-m3');
  const [searchApiKey, setSearchApiKey] = useState('');
  const [savingSearchCfg, setSavingSearchCfg] = useState(false);
  const [reindexingSearch, setReindexingSearch] = useState(false);
  const desktopEnabled = isDesktopApp();

  useEffect(() => {
    if (modal !== 'settings') return;
    let active = true;
    setPluginsLoading(true);
    api
      .plugins()
      .then((res) => {
        if (!active) return;
        setPlugins(res.plugins || []);
        setPluginsDir(res.plugins_dir || '');
        setUserPluginsDir(res.user_plugins_dir || '');
      })
      .catch((err) => {
        if (!active) return;
        notify(`${tx('플러그인 목록 로드 실패', 'Failed to load plugins')}: ${String(err)}`, 'error');
      })
      .finally(() => {
        if (active) setPluginsLoading(false);
      });
    if (desktopEnabled) {
      listRecentVaults()
        .then((res) => {
          if (!active) return;
          if (res.ok) setRecentVaults(res.vaults || []);
        })
        .catch(() => {
          if (active) setRecentVaults([]);
        });
    }
    api
      .chatHealth()
      .then((h) => {
        if (!active) return;
        setChatHealth(h);
        setChatProvider((h.provider || 'cli') as ChatProvider);
        setChatBaseUrl(h.base_url || '');
        setChatApiKey('');
        setCliCommand(h.command || '');
        setCliExtraArgs((h.extra_args || []).join(' '));
        setCliModel(h.model || '');
      })
      .catch(() => {
        if (active) setChatHealth(null);
      });
    api
      .automationStatus(10)
      .then((st) => {
        if (!active) return;
        setAutoStatus(st);
        setAutoDraft(st.config);
        setAutomationEnabled(Boolean(st.config.enabled));
      })
      .catch(() => {
        if (active) setAutoStatus(null);
      });
    api
      .mcpSnippet()
      .then((res) => {
        if (!active) return;
        setMcpInfo({ json: res.json, claude_cli: res.claude_cli, ai_prompt: res.ai_prompt });
      })
      .catch(() => {
        if (active) setMcpInfo(null);
      });
    api
      .searchConfig()
      .then((sc) => {
        if (!active) return;
        setSearchCfg(sc);
        setSearchProvider(sc.provider);
        setSearchBaseUrl(sc.base_url || 'http://127.0.0.1:11434');
        setSearchModel(sc.model || 'bge-m3');
        setSearchApiKey('');
      })
      .catch(() => {
        if (active) setSearchCfg(null);
      });
    return () => {
      active = false;
    };
  }, [modal, notify, setAutomationEnabled]);

  const handleSaveAutomation = async () => {
    if (!autoDraft) return;
    setSavingAuto(true);
    try {
      const updated = await api.automationUpdateConfig(autoDraft);
      setAutoStatus(updated);
      setAutoDraft(updated.config);
      setAutomationEnabled(Boolean(updated.config.enabled));
      notify(
        tx(
          `자동화 설정 저장 완료 (${updated.config.enabled ? 'ON' : 'OFF'})`,
          `Automation settings saved (${updated.config.enabled ? 'ON' : 'OFF'})`
        )
      );
    } catch (err) {
      notify(`${tx('자동화 설정 저장 실패', 'Failed to save automation settings')}: ${String(err)}`, 'error');
    } finally {
      setSavingAuto(false);
    }
  };

  const handleRunAutomationNow = async () => {
    setRunningAuto(true);
    try {
      const res = await api.automationRunNow(true);
      setAutoStatus(res.status);
      setAutoDraft(res.status.config);
      const c = res.cycle as Record<string, number>;
      notify(
        tx(
          `자동화 1회 실행 완료 — 시험지 ${c.exams_analyzed ?? 0} · 문서 ${c.office_converted ?? 0} · 자동승인 ${c.proposals_auto_approved ?? 0}`,
          `Automation cycle completed — exams ${c.exams_analyzed ?? 0} · docs ${c.office_converted ?? 0} · auto-approved ${c.proposals_auto_approved ?? 0}`
        )
      );
    } catch (err) {
      notify(`${tx('자동화 실행 실패', 'Automation run failed')}: ${String(err)}`, 'error');
    } finally {
      setRunningAuto(false);
    }
  };

  const handlePickVault = async () => {
    setChangingVault(true);
    try {
      const res = await pickVaultFolder();
      if (res.canceled) return;
      if (!res.ok) {
        notify(res.error || tx('볼트 폴더 변경 실패', 'Failed to change vault folder'), 'error');
        return;
      }
      notify(tx(`볼트 전환 중: ${res.vaultRoot}`, `Switching vault to: ${res.vaultRoot}`));
    } finally {
      setChangingVault(false);
    }
  };

  const handleSwitchRecentVault = async (targetPath: string) => {
    setChangingVault(true);
    try {
      const res = await switchVault(targetPath);
      if (!res.ok) {
        notify(res.error || tx('볼트 전환 실패', 'Failed to switch vault'), 'error');
        return;
      }
      notify(tx(`볼트 전환 중: ${res.vaultRoot}`, `Switching vault to: ${res.vaultRoot}`));
    } finally {
      setChangingVault(false);
    }
  };

  const handleOpenVault = async () => {
    const res = await openVaultFolder();
    if (!res.ok) {
      notify(res.error || tx('폴더 열기 실패', 'Failed to open folder'), 'error');
    }
  };

  const handleRecheckCli = async () => {
    setCheckingCli(true);
    try {
      const res = await api.chatTest();
      const h = await api.chatHealth();
      setChatHealth(h);
      notify(
        res.ok
          ? `${tx('AI 연결 성공', 'AI connected')}: ${res.detail}`
          : `${tx('AI 연결 확인', 'AI check')}: ${res.detail}`,
        res.ok ? undefined : 'error'
      );
    } catch (err) {
      notify(`${tx('연결 확인 실패', 'Connection check failed')}: ${String(err)}`, 'error');
    } finally {
      setCheckingCli(false);
    }
  };

  const fallbackMcpSnippet = JSON.stringify(
    {
      mcpServers: {
        stratum: {
          command: 'python',
          args: ['mcp_server/server.py'],
          env: {
            STRATUM_VAULT: config?.vault_root || '~/stratum-vault',
          },
        },
      },
    },
    null,
    2
  );
  const mcpSnippet = mcpInfo?.json || fallbackMcpSnippet;

  const handleCopyMcp = async () => {
    try {
      await navigator.clipboard.writeText(mcpSnippet);
      notify(tx('MCP 설정 JSON을 클립보드에 복사했습니다.', 'Copied MCP config JSON to clipboard.'));
    } catch {
      notify(tx('클립보드 복사에 실패했습니다. 아래 내용을 직접 복사해 주세요.', 'Clipboard copy failed. Please copy manually.'), 'error');
    }
  };

  const handleCopyClaudeCli = async () => {
    if (!mcpInfo?.claude_cli) return;
    try {
      await navigator.clipboard.writeText(mcpInfo.claude_cli);
      notify(tx('Claude Code MCP 등록 명령어를 복사했습니다.', 'Copied Claude Code MCP command to clipboard.'));
    } catch {
      notify(tx('클립보드 복사에 실패했습니다. 아래 명령어를 직접 복사해 주세요.', 'Clipboard copy failed. Please copy manually.'), 'error');
    }
  };

  const handleCopyAiPrompt = async () => {
    if (!mcpInfo?.ai_prompt) return;
    try {
      await navigator.clipboard.writeText(mcpInfo.ai_prompt);
      notify(tx('AI 자동 세팅 프롬프트를 클립보드에 복사했습니다.', 'Copied AI setup prompt to clipboard.'));
    } catch {
      notify(tx('클립보드 복사에 실패했습니다.', 'Clipboard copy failed.'), 'error');
    }
  };

  const handleSaveChatConfig = async (clearApiKey = false) => {
    setSavingChatCfg(true);
    try {
      const extraArgs = cliExtraArgs
        .split(/\s+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const updated = await api.chatUpdateConfig({
        provider: chatProvider,
        base_url: chatBaseUrl.trim(),
        api_key: !clearApiKey && chatApiKey.trim() ? chatApiKey.trim() : undefined,
        clear_api_key: clearApiKey,
        cli_command: cliCommand.trim(),
        extra_args: extraArgs,
        model: cliModel.trim(),
      });
      setChatHealth(updated);
      setChatProvider((updated.provider || chatProvider) as ChatProvider);
      setChatBaseUrl(updated.base_url || '');
      setChatApiKey('');
      notify(
        tx(
          `AI 채팅 설정 저장 완료 (${updated.mode})`,
          `AI chat settings saved (${updated.mode})`
        )
      );
    } catch (err) {
      notify(`${tx('AI 채팅 설정 저장 실패', 'Failed to save AI chat settings')}: ${String(err)}`, 'error');
    } finally {
      setSavingChatCfg(false);
    }
  };

  const handleSaveSearchConfig = async () => {
    setSavingSearchCfg(true);
    try {
      const patch: {
        provider: SearchProvider;
        base_url: string;
        model: string;
        api_key?: string;
      } = {
        provider: searchProvider,
        base_url: searchBaseUrl.trim(),
        model: searchModel.trim(),
      };
      if (searchApiKey.trim()) {
        patch.api_key = searchApiKey.trim();
      }
      const updated = await api.updateSearchConfig(patch);
      setSearchCfg(updated);
      setSearchApiKey('');
      notify(tx(`검색 설정 저장 완료 (${updated.provider})`, `Search settings saved (${updated.provider})`));
    } catch (err) {
      notify(`${tx('검색 설정 저장 실패', 'Failed to save search settings')}: ${String(err)}`, 'error');
    } finally {
      setSavingSearchCfg(false);
    }
  };

  const handleReindexSearch = async () => {
    setReindexingSearch(true);
    try {
      const shouldEmbed = searchProvider !== 'fts5';
      const res = await api.reindexSearch(shouldEmbed);
      setSearchCfg((prev) =>
        prev ? { ...prev, stats: res.stats } : prev
      );
      notify(
        tx(
          `인덱스 재구축 완료 — 갱신 ${res.updated} · 삭제 ${res.removed}${shouldEmbed ? ` · 임베딩 ${res.embedded}` : ''}`,
          `Index rebuilt — updated ${res.updated}, removed ${res.removed}${shouldEmbed ? `, embedded ${res.embedded}` : ''}`
        )
      );
    } catch (err) {
      notify(`${tx('인덱스 재구축 실패', 'Failed to rebuild index')}: ${String(err)}`, 'error');
    } finally {
      setReindexingSearch(false);
    }
  };

  if (modal !== 'settings') return null;

  const handleTogglePlugin = async (plugin: PluginManifestSummary, nextEnabled: boolean) => {
    try {
      const res = await api.togglePlugin(plugin.id, nextEnabled);
      setPlugins((prev) => prev.map((p) => (p.id === plugin.id ? res.plugin : p)));
      setPluginEnabledLocal(plugin.id, Boolean(res.plugin.valid && res.plugin.enabled));
      await refreshWorkspacePlugins();
      notify(
        tx(
          `${plugin.name} ${nextEnabled ? '활성화' : '비활성화'} 완료`,
          `${plugin.name} ${nextEnabled ? 'enabled' : 'disabled'}`
        )
      );
    } catch (err) {
      notify(`${tx('플러그인 상태 변경 실패', 'Failed to toggle plugin')}: ${String(err)}`, 'error');
    }
  };

  const refreshPlugins = async () => {
    const res = await api.plugins();
    setPlugins(res.plugins || []);
    setPluginsDir(res.plugins_dir || '');
    setUserPluginsDir(res.user_plugins_dir || '');
    await refreshWorkspacePlugins();
  };

  const handleInstallPluginFile = async (file: File | null) => {
    if (!file) return;
    setInspectingPlugin(true);
    try {
      const inspection = await api.inspectPluginZip(file);
      setPendingInstall({ file, inspection });
      setTrustConfirmed(false);
    } catch (err) {
      notify(`${tx('플러그인 검사 실패', 'Plugin inspection failed')}: ${String(err)}`, 'error');
    } finally {
      setInspectingPlugin(false);
      if (pluginFileInputRef.current) {
        pluginFileInputRef.current.value = '';
      }
    }
  };

  const handleConfirmPluginInstall = async () => {
    if (!pendingInstall || !trustConfirmed) return;
    setInstallingPlugin(true);
    try {
      const res = await api.installPluginZip(pendingInstall.file);
      await refreshPlugins();
      setPluginEnabledLocal(res.plugin.id, Boolean(res.plugin.valid && res.plugin.enabled));
      notify(tx(`플러그인 설치 완료: ${res.plugin.name}`, `Plugin installed: ${res.plugin.name}`));
      setPendingInstall(null);
      setTrustConfirmed(false);
    } catch (err) {
      notify(`${tx('플러그인 설치 실패', 'Plugin install failed')}: ${String(err)}`, 'error');
    } finally {
      setInstallingPlugin(false);
    }
  };

  const handleCancelPluginInstall = () => {
    if (installingPlugin) return;
    setPendingInstall(null);
    setTrustConfirmed(false);
  };

  const handleUninstallPlugin = async (plugin: PluginManifestSummary) => {
    setUninstallingId(plugin.id);
    try {
      await api.uninstallPlugin(plugin.id);
      await refreshPlugins();
      setPluginEnabledLocal(plugin.id, false);
      notify(tx(`플러그인 제거 완료: ${plugin.name}`, `Plugin removed: ${plugin.name}`));
    } catch (err) {
      notify(`${tx('플러그인 제거 실패', 'Plugin removal failed')}: ${String(err)}`, 'error');
    } finally {
      setUninstallingId(null);
    }
  };

  const tabItems: { id: SettingsTab; label: string; icon: React.ReactNode }[] = [
    { id: 'general', label: tx('일반', 'General'), icon: <Settings size={14} /> },
    { id: 'appearance', label: tx('외관', 'Appearance'), icon: <Palette size={14} /> },
    { id: 'automation', label: tx('자동화 · AI', 'Automation & AI'), icon: <Bot size={14} /> },
    { id: 'plugins', label: tx('플러그인', 'Plugins'), icon: <Puzzle size={14} /> },
  ];

  return (
    <div className="modal-backdrop center" onClick={() => setModal(null)}>
      <div
        className="modal-card wide"
        style={{ maxWidth: 780, width: 'min(92vw, 780px)', maxHeight: '84vh', display: 'flex', flexDirection: 'column' }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-head">
          <strong style={{ fontSize: 15 }}>{tx('Stratum 설정', 'Stratum Settings')}</strong>
          <button className="icon-btn" onClick={() => setModal(null)}>
            <X size={16} />
          </button>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '176px minmax(0, 1fr)', flex: 1, minHeight: 420, overflow: 'hidden' }}>
          {/* Left Tab Navigation */}
          <nav
            style={{
              borderRight: '1px solid var(--border-subtle)',
              padding: '12px 10px',
              display: 'flex',
              flexDirection: 'column',
              gap: 4,
              background: 'var(--bg-secondary)',
            }}
          >
            {tabItems.map((t) => {
              const active = activeTab === t.id;
              return (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => setActiveTab(t.id)}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 8,
                    padding: '8px 10px',
                    borderRadius: 6,
                    border: '1px solid',
                    borderColor: active ? 'var(--color-accent-border)' : 'transparent',
                    background: active ? 'var(--color-accent-soft)' : 'transparent',
                    color: active ? 'var(--text-bright)' : 'var(--text-muted)',
                    fontSize: 12.5,
                    fontWeight: active ? 600 : 500,
                    cursor: 'pointer',
                    textAlign: 'left',
                  }}
                >
                  {t.icon}
                  <span>{t.label}</span>
                  {t.id === 'plugins' && plugins.length > 0 && (
                    <span className="chip" style={{ marginLeft: 'auto', fontSize: 10, padding: '0 5px' }}>
                      {plugins.filter((p) => p.enabled).length}/{plugins.length}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>

          {/* Right Content Pane */}
          <div className="modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 16, fontSize: 13, overflowY: 'auto', padding: '16px 20px' }}>
            {activeTab === 'general' && (
              <>
                <div className="insp-card" style={{ cursor: 'default', display: 'flex', flexDirection: 'column', gap: 6 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                    <div className="insp-card-title">{tx('연결된 볼트 (문서 폴더)', 'Connected Vault Folder')}</div>
                    {desktopEnabled && (
                      <div style={{ display: 'flex', gap: 6 }}>
                        <button className="ui-btn" disabled={changingVault} onClick={() => void handleOpenVault()}>
                          <FolderOpen size={13} />
                          {tx('폴더 열기', 'Open Folder')}
                        </button>
                        <button className="ui-btn primary" disabled={changingVault} onClick={() => void handlePickVault()}>
                          {changingVault ? tx('전환 중…', 'Switching…') : tx('볼트 폴더 변경…', 'Change Folder…')}
                        </button>
                      </div>
                    )}
                  </div>
                  <div className="insp-card-sub" style={{ wordBreak: 'break-all' }}>{tx('경로', 'Path')}: {config?.vault_root}</div>
                  {!desktopEnabled && (
                    <div style={{ fontSize: 11.5, color: 'var(--text-faint)' }}>
                      {tx('웹 모드에서는 STRATUM_VAULT 환경변수로 문서 폴더를 지정합니다.', 'In web mode, set STRATUM_VAULT to change the vault folder.')}
                    </div>
                  )}
                  <div className="insp-card-sub">
                    {tx('검색 엔진', 'Search Engine')}: {config?.use_real_rag ? tx('로컬 AI 의미 검색 (연결됨)', 'Local AI semantic search (connected)') : tx('내장 Zero-Model 의미 검색 (FTS5 + LSA + Graph)', 'Built-in Zero-Model semantic search (FTS5 + LSA + Graph)')}
                  </div>
                  <div className="insp-card-sub">
                    {tx('옵시디언 호환', 'Obsidian compat')}: {tx('인라인 제목', 'Inline title')} {config?.showInlineTitle ? 'ON' : 'OFF'} · {tx('링크 자동갱신', 'Auto-update links')} {config?.alwaysUpdateLinks ? 'ON' : 'OFF'} · {tx('`_sub` 숨김', 'Hide `_sub`')} {config?.hideSubFolders ? 'ON' : 'OFF'}
                  </div>
                  {desktopEnabled && recentVaults.length > 0 && (
                    <div style={{ borderTop: '1px solid var(--border-subtle)', marginTop: 6, paddingTop: 8, display: 'flex', flexDirection: 'column', gap: 4 }}>
                      <div style={{ fontSize: 11.5, fontWeight: 600, color: 'var(--text-muted)' }}>
                        {tx('최근 볼트', 'Recent Vaults')}
                      </div>
                      {recentVaults.map((rv) => {
                        const isCurrent = (config?.vault_root || '').toLowerCase() === rv.path.toLowerCase();
                        return (
                          <div
                            key={rv.path}
                            style={{
                              display: 'flex',
                              alignItems: 'center',
                              justifyContent: 'space-between',
                              gap: 8,
                              fontSize: 11.5,
                              padding: '3px 0',
                            }}
                          >
                            <div style={{ minWidth: 0, overflow: 'hidden' }}>
                              <div style={{ fontWeight: isCurrent ? 600 : 500, color: isCurrent ? 'var(--text-bright)' : 'var(--text-normal)' }}>
                                {rv.name}
                              </div>
                              <div style={{ fontSize: 10.5, color: 'var(--text-faint)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                                {rv.path}
                              </div>
                            </div>
                            {isCurrent ? (
                              <span className="chip ok" style={{ flexShrink: 0 }}>{tx('현재', 'Current')}</span>
                            ) : (
                              <button
                                type="button"
                                className="ui-btn"
                                style={{ padding: '2px 8px', fontSize: 11, flexShrink: 0 }}
                                disabled={changingVault || !rv.exists}
                                onClick={() => void handleSwitchRecentVault(rv.path)}
                              >
                                {rv.exists ? tx('전환', 'Switch') : tx('없음', 'Missing')}
                              </button>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>

                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <div>
                    <div style={{ fontWeight: 600 }}>{tx('언어 (Language)', 'Language')}</div>
                    <div style={{ fontSize: 12, color: 'var(--text-faint)' }}>{tx('인터페이스 표시 언어 전환', 'Switch interface language')}</div>
                  </div>
                  <div style={{ display: 'flex', gap: 6 }}>
                    <button className={`ui-btn ${locale === 'ko' ? 'primary' : ''}`} onClick={() => setLocale('ko')}>한국어</button>
                    <button className={`ui-btn ${locale === 'en' ? 'primary' : ''}`} onClick={() => setLocale('en')}>English</button>
                  </div>
                </div>

                <div style={{ borderTop: '1px solid var(--border-subtle)', paddingTop: 14, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <div>
                    <div style={{ fontWeight: 600 }}>{tx('읽기 편한 줄 길이 (Readable Line Length)', 'Readable Line Length')}</div>
                    <div style={{ fontSize: 12, color: 'var(--text-faint)' }}>{tx('본문 최대 폭을 720px로 중앙 정렬', 'Center editor content at max 720px width')}</div>
                  </div>
                  <input type="checkbox" checked={readableLineLength} onChange={(e) => setReadableLineLength(e.target.checked)} />
                </div>

                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <div>
                    <div style={{ fontWeight: 600 }}>{tx('past/ 아카이브 폴더 표시', 'Show past/ archive folder')}</div>
                    <div style={{ fontSize: 12, color: 'var(--text-faint)' }}>{tx('과거 개정판 보관 문서를 탐색기와 검색에 포함', 'Include archived revisions in Explorer and Search')}</div>
                  </div>
                  <input type="checkbox" checked={includePast} onChange={(e) => setIncludePast(e.target.checked)} />
                </div>
              </>
            )}

            {activeTab === 'appearance' && (
              <>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <div>
                    <div style={{ fontWeight: 600 }}>{tx('테마', 'Theme')}</div>
                    <div style={{ fontSize: 12, color: 'var(--text-faint)' }}>{tx('다크/라이트 모드 전환', 'Switch between dark and light mode')}</div>
                  </div>
                  <div style={{ display: 'flex', gap: 6 }}>
                    <button className={`ui-btn ${theme === 'dark' ? 'primary' : ''}`} onClick={() => setTheme('dark')}>Dark</button>
                    <button className={`ui-btn ${theme === 'light' ? 'primary' : ''}`} onClick={() => setTheme('light')}>Light</button>
                  </div>
                </div>

                <div style={{ borderTop: '1px solid var(--border-subtle)', paddingTop: 14 }}>
                  <div style={{ fontWeight: 600, marginBottom: 4 }}>{tx('컬러 팔레트', 'Color Palette')}</div>
                  <div style={{ fontSize: 12, color: 'var(--text-faint)', marginBottom: 10 }}>{tx('Stratum 포인트 컬러 4종 (기본: 테라 앰버)', '4 Stratum accent palettes (Default: Terra Amber)')}</div>
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: 8 }}>
                    {PALETTE_OPTIONS.map((opt) => {
                      const active = palette === opt.id;
                      return (
                        <button
                          key={opt.id}
                          type="button"
                          className={`ui-btn ${active ? 'primary' : ''}`}
                          onClick={() => setPalette(opt.id)}
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'flex-start',
                            gap: 10,
                            padding: '10px 12px',
                            textAlign: 'left',
                            background: active ? 'var(--color-accent-soft)' : 'var(--bg-surface)',
                            borderColor: active ? 'var(--color-accent-border)' : 'var(--border-normal)',
                            color: active ? 'var(--text-bright)' : 'var(--text-normal)',
                          }}
                        >
                          <span
                            style={{
                              width: 18,
                              height: 18,
                              borderRadius: 999,
                              background: `linear-gradient(135deg, ${opt.swatch}, ${opt.sub})`,
                              boxShadow: active ? `0 0 0 2px var(--bg-surface), 0 0 0 3.5px ${opt.swatch}` : 'inset 0 0 0 1px rgba(255,255,255,0.2)',
                              flexShrink: 0,
                            }}
                          />
                          <span style={{ display: 'flex', flexDirection: 'column', minWidth: 0 }}>
                            <span style={{ fontSize: 12.5, fontWeight: 600, lineHeight: 1.2 }}>{tx(opt.label, opt.labelEn)}</span>
                            <span style={{ fontSize: 11, color: 'var(--text-faint)', lineHeight: 1.3 }}>{tx(opt.desc, opt.descEn)}</span>
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              </>
            )}

            {activeTab === 'automation' && (
              <>
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8, gap: 8 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 600 }}>
                      <Bot size={14} style={{ color: 'var(--color-lavender)' }} />
                      <span>{tx('무관리 자동화 (Background Worker)', 'Zero-Maintenance Automation (Background Worker)')}</span>
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                      <span className={`chip ${autoDraft?.enabled ? 'ok' : 'warn'}`}>
                        {autoStatus?.worker_running && autoDraft?.enabled
                          ? tx('감시 중', 'Watching')
                          : autoDraft?.enabled
                            ? tx('활성', 'Enabled')
                            : tx('중지됨', 'Stopped')}
                      </span>
                      <button
                        className="ui-btn"
                        style={{ padding: '3px 8px', fontSize: 11.5 }}
                        disabled={runningAuto}
                        onClick={() => void handleRunAutomationNow()}
                      >
                        <Play size={11} />
                        {runningAuto ? tx('실행 중…', 'Running…') : tx('지금 1회 실행', 'Run Once')}
                      </button>
                    </div>
                  </div>
                  {autoDraft ? (
                    <div className="insp-card" style={{ cursor: 'default', display: 'flex', flexDirection: 'column', gap: 10 }}>
                      <label style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 12.5, fontWeight: 600 }}>
                        <span>{tx('자동화 마스터 ON/OFF', 'Automation Master Switch')}</span>
                        <input
                          type="checkbox"
                          checked={autoDraft.enabled}
                          onChange={(e) => setAutoDraft({ ...autoDraft, enabled: e.target.checked })}
                        />
                      </label>
                      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: '6px 12px', fontSize: 12 }}>
                        <label style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                          <span>{tx('inbox/exam 자동 분석', 'Auto-analyze inbox/exam')}</span>
                          <input
                            type="checkbox"
                            checked={autoDraft.auto_process_exam}
                            onChange={(e) => setAutoDraft({ ...autoDraft, auto_process_exam: e.target.checked })}
                          />
                        </label>
                        <label style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                          <span>{tx('inbox/office 자동 변환', 'Auto-convert inbox/office')}</span>
                          <input
                            type="checkbox"
                            checked={autoDraft.auto_process_office}
                            onChange={(e) => setAutoDraft({ ...autoDraft, auto_process_office: e.target.checked })}
                          />
                        </label>
                        <label style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                          <span>{tx('시험지 분석 자동 확정', 'Auto-approve exams')}</span>
                          <input
                            type="checkbox"
                            checked={autoDraft.auto_approve_exams}
                            onChange={(e) => setAutoDraft({ ...autoDraft, auto_approve_exams: e.target.checked })}
                          />
                        </label>
                        <label style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                          <span>{tx('저위험 AI 제안 자동 승인', 'Auto-approve low-risk proposals')}</span>
                          <input
                            type="checkbox"
                            checked={autoDraft.auto_approve_low_risk_proposals}
                            onChange={(e) => setAutoDraft({ ...autoDraft, auto_approve_low_risk_proposals: e.target.checked })}
                          />
                        </label>
                      </div>
                      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(125px, 1fr))', gap: 6, alignItems: 'end' }}>
                        <label style={{ fontSize: 11.5, display: 'flex', flexDirection: 'column', gap: 2 }}>
                          <span>{tx('감시 주기(초)', 'Poll interval (s)')}</span>
                          <input
                            className="ui-input"
                            type="number"
                            min={1}
                            max={300}
                            value={autoDraft.poll_interval_sec}
                            onChange={(e) => setAutoDraft({ ...autoDraft, poll_interval_sec: Number(e.target.value) || 5 })}
                          />
                        </label>
                        <label style={{ fontSize: 11.5, display: 'flex', flexDirection: 'column', gap: 2 }}>
                          <span>{tx('최대 추가 줄', 'Max added lines')}</span>
                          <input
                            className="ui-input"
                            type="number"
                            min={0}
                            max={2000}
                            value={autoDraft.max_auto_approve_added_lines}
                            onChange={(e) => setAutoDraft({ ...autoDraft, max_auto_approve_added_lines: Number(e.target.value) || 0 })}
                          />
                        </label>
                        <label style={{ fontSize: 11.5, display: 'flex', flexDirection: 'column', gap: 2 }}>
                          <span>{tx('최대 삭제 줄', 'Max removed lines')}</span>
                          <input
                            className="ui-input"
                            type="number"
                            min={0}
                            max={500}
                            value={autoDraft.max_auto_approve_removed_lines}
                            onChange={(e) => setAutoDraft({ ...autoDraft, max_auto_approve_removed_lines: Number(e.target.value) || 0 })}
                          />
                        </label>
                        <label style={{ fontSize: 11.5, display: 'flex', flexDirection: 'column', gap: 2 }}>
                          <span>{tx('오피스 카테고리', 'Office category')}</span>
                          <select
                            className="ui-input"
                            value={autoDraft.office_default_category}
                            onChange={(e) => setAutoDraft({ ...autoDraft, office_default_category: e.target.value })}
                          >
                            {(config?.categories?.length ? config.categories : ['converted']).map((c) => (
                              <option key={c} value={c}>{c}/</option>
                            ))}
                          </select>
                        </label>
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                        <span style={{ fontSize: 11, color: 'var(--text-faint)' }}>
                          {tx('최근 실행', 'Last run')}: {autoStatus?.last_run_at ? autoStatus.last_run_at.replace('T', ' ').slice(0, 19) : tx('아직 없음', 'Never')}
                        </span>
                        <button
                          className="ui-btn primary"
                          disabled={savingAuto}
                          onClick={() => void handleSaveAutomation()}
                        >
                          {tx('자동화 설정 저장', 'Save Automation')}
                        </button>
                      </div>
                      {(autoStatus?.recent_events?.length ?? 0) > 0 && (
                        <div style={{ borderTop: '1px solid var(--border-subtle)', paddingTop: 6, display: 'flex', flexDirection: 'column', gap: 3 }}>
                          <div style={{ fontSize: 11, fontWeight: 600, color: 'var(--text-muted)' }}>{tx('최근 자동화 로그', 'Recent Automation Logs')}</div>
                          {autoStatus!.recent_events.slice(0, 5).map((ev, idx) => (
                            <div key={idx} style={{ fontSize: 11, color: ev.kind === 'error' ? '#f87171' : 'var(--text-faint)', display: 'flex', gap: 6, minWidth: 0 }}>
                              <span style={{ flexShrink: 0 }}>{ev.ts.slice(11, 19)}</span>
                              <span style={{ flexShrink: 0, fontWeight: 600 }}>{ev.kind}</span>
                              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                                {ev.target} — {ev.detail}
                              </span>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  ) : (
                    <div className="insp-card" style={{ cursor: 'default', fontSize: 12, color: 'var(--text-faint)' }}>
                      {tx('자동화 상태를 불러오는 중...', 'Loading automation status...')}
                    </div>
                  )}
                </div>

                <div style={{ borderTop: '1px solid var(--border-subtle)', paddingTop: 14 }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8, gap: 8, flexWrap: 'wrap' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 600 }}>
                      <MessageSquare size={14} style={{ color: 'var(--color-lavender)' }} />
                      <span>{tx('AI 채팅 연결', 'AI Chat Connection')}</span>
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                      <span className={`chip ${chatHealth?.mode && chatHealth.mode !== 'rag-fallback' && chatHealth.mode !== 'disabled' ? 'ok' : 'warn'}`}>
                        {chatHealth?.mode === 'ollama'
                          ? 'Ollama'
                          : chatHealth?.mode === 'openai-compatible'
                            ? 'OpenAI API'
                            : chatHealth?.mode === 'anthropic'
                              ? 'Claude API'
                              : chatHealth?.mode === 'cli'
                                ? tx('CLI 연결됨', 'CLI Connected')
                                : tx('기본 요약 모드', 'Summary Fallback')}
                      </span>
                      <button
                        className="ui-btn"
                        style={{ padding: '3px 8px', fontSize: 11.5 }}
                        disabled={checkingCli}
                        onClick={() => void handleRecheckCli()}
                      >
                        <RefreshCw size={11} className={checkingCli ? 'spin' : undefined} />
                        {tx('연결 테스트', 'Test Connection')}
                      </button>
                    </div>
                  </div>
                  <div className="insp-card" style={{ cursor: 'default', display: 'flex', flexDirection: 'column', gap: 8 }}>
                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
                      <label style={{ fontSize: 12, display: 'flex', flexDirection: 'column', gap: 3 }}>
                        <span>{tx('채팅 프로바이더', 'Chat Provider')}</span>
                        <select
                          className="ui-input"
                          value={chatProvider}
                          onChange={(e) => {
                            const next = e.target.value as ChatProvider;
                            setChatProvider(next);
                            if (next === 'ollama' && !chatBaseUrl) setChatBaseUrl('http://127.0.0.1:11434');
                            if (next === 'openai-compatible' && !chatBaseUrl) setChatBaseUrl('https://api.openai.com/v1');
                            if (next === 'anthropic' && !chatBaseUrl) setChatBaseUrl('https://api.anthropic.com');
                          }}
                        >
                          <option value="rag-fallback">{tx('로컬 RAG 요약 (외부 LLM 없음)', 'Local RAG Summary (no LLM)')}</option>
                          <option value="ollama">{tx('Ollama (로컬 HTTP)', 'Ollama (Local HTTP)')}</option>
                          <option value="openai-compatible">{tx('OpenAI 호환 API (BYOK)', 'OpenAI-Compatible API (BYOK)')}</option>
                          <option value="anthropic">Anthropic Claude API</option>
                          <option value="cli">{tx('CLI (gemini / agy / claude / codex)', 'CLI (gemini / agy / claude / codex)')}</option>
                        </select>
                      </label>
                      <label style={{ fontSize: 12, display: 'flex', flexDirection: 'column', gap: 3 }}>
                        <span>{tx('모델명 (선택)', 'Model name (optional)')}</span>
                        <input
                          className="ui-input"
                          disabled={chatProvider === 'rag-fallback'}
                          placeholder={
                            chatProvider === 'ollama'
                              ? 'llama3.1'
                              : chatProvider === 'anthropic'
                                ? 'claude-sonnet-4-20250514'
                                : chatProvider === 'openai-compatible'
                                  ? 'gpt-4o-mini'
                                  : 'gemini-2.5-pro'
                          }
                          value={cliModel}
                          onChange={(e) => setCliModel(e.target.value)}
                        />
                      </label>
                    </div>

                    {(chatProvider === 'ollama' || chatProvider === 'openai-compatible' || chatProvider === 'anthropic') && (
                      <label style={{ fontSize: 12, display: 'flex', flexDirection: 'column', gap: 3 }}>
                        <span>Base URL</span>
                        <input
                          className="ui-input"
                          placeholder={
                            chatProvider === 'ollama'
                              ? 'http://127.0.0.1:11434'
                              : chatProvider === 'anthropic'
                                ? 'https://api.anthropic.com'
                                : 'https://api.openai.com/v1'
                          }
                          value={chatBaseUrl}
                          onChange={(e) => setChatBaseUrl(e.target.value)}
                        />
                      </label>
                    )}

                    {(chatProvider === 'openai-compatible' || chatProvider === 'anthropic') && (
                      <label style={{ fontSize: 12, display: 'flex', flexDirection: 'column', gap: 3 }}>
                        <span>
                          {tx('API 키', 'API Key')}
                          {chatHealth?.has_api_key ? ` · ${tx('저장됨', 'saved')}` : ''}
                        </span>
                        <div style={{ display: 'flex', gap: 6 }}>
                          <input
                            type="password"
                            className="ui-input"
                            style={{ flex: 1 }}
                            placeholder={chatHealth?.has_api_key ? tx('변경 시에만 입력', 'Enter only to replace') : 'sk-...'}
                            value={chatApiKey}
                            onChange={(e) => setChatApiKey(e.target.value)}
                          />
                          {chatHealth?.has_api_key && (
                            <button
                              type="button"
                              className="ui-btn"
                              disabled={savingChatCfg}
                              onClick={() => void handleSaveChatConfig(true)}
                            >
                              {tx('키 삭제', 'Clear Key')}
                            </button>
                          )}
                        </div>
                      </label>
                    )}

                    {chatProvider === 'cli' && (
                      <>
                        <div className="insp-card-sub">
                          {tx('감지된 실행 파일', 'Detected binary')}: {chatHealth?.detected_cli || tx('없음 (gemini, agy, claude, codex 설치 필요)', 'None (install gemini, agy, claude, or codex)')}
                        </div>
                        {chatHealth?.mode !== 'cli' && chatHealth?.install_hint && (
                          <div style={{ fontSize: 11.5, color: 'rgb(var(--color-orange-rgb))', lineHeight: 1.45 }}>
                            {chatHealth.install_hint}
                          </div>
                        )}
                        <details style={{ fontSize: 12 }}>
                          <summary style={{ cursor: 'pointer', color: 'var(--text-muted)', fontWeight: 600, padding: '2px 0' }}>
                            {tx('고급 CLI 옵션 (개발자용)', 'Advanced CLI Options')}
                          </summary>
                          <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginTop: 8 }}>
                            <label style={{ fontSize: 12, display: 'flex', flexDirection: 'column', gap: 3 }}>
                              <span>{tx('CLI 명령 (비우면 자동 감지, 허용: gemini, agy, claude, codex)', 'CLI command (blank for auto-detect, allowed: gemini, agy, claude, codex)')}</span>
                              <input
                                className="ui-input"
                                placeholder={tx('예: gemini, agy, claude, codex', 'e.g. gemini, agy, claude, codex')}
                                value={cliCommand}
                                onChange={(e) => setCliCommand(e.target.value)}
                              />
                            </label>
                            <label style={{ fontSize: 12, display: 'flex', flexDirection: 'column', gap: 3 }}>
                              <span>{tx('추가 인자 (공백 구분, 허용: --sandbox, -s, --output-format stream-json/text, --verbose)', 'Extra args (space-separated, allowed: --sandbox, -s, --output-format stream-json/text, --verbose)')}</span>
                              <input
                                className="ui-input"
                                placeholder={tx('예: --sandbox', 'e.g. --sandbox')}
                                value={cliExtraArgs}
                                onChange={(e) => setCliExtraArgs(e.target.value)}
                              />
                            </label>
                          </div>
                        </details>
                      </>
                    )}

                    <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                      <button
                        className="ui-btn primary"
                        disabled={savingChatCfg}
                        onClick={() => void handleSaveChatConfig(false)}
                      >
                        {tx('저장', 'Save')}
                      </button>
                    </div>
                  </div>
                </div>

                <div style={{ borderTop: '1px solid var(--border-subtle)', paddingTop: 14 }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8, gap: 8 }}>
                    <div style={{ fontWeight: 600 }}>{tx('검색 · 선택형 의미 임베딩', 'Search & Optional Semantic Embeddings')}</div>
                    <button
                      type="button"
                      className="ui-btn"
                      style={{ padding: '3px 8px', fontSize: 11.5 }}
                      disabled={reindexingSearch}
                      onClick={() => void handleReindexSearch()}
                    >
                      <RefreshCw size={11} />
                      {reindexingSearch ? tx('재구축 중...', 'Rebuilding...') : tx('인덱스 재구축', 'Rebuild Index')}
                    </button>
                  </div>
                  <div className="insp-card" style={{ cursor: 'default', display: 'flex', flexDirection: 'column', gap: 8 }}>
                    <div className="insp-card-sub">
                      {tx(
                        `기본은 내장 Zero-Model 4-Signal RRF(FTS5 BM25F + Trigram + Section LSA + Graph PPR)로 외부 모델(0 MB) 없이 동작합니다. 현재 인덱스: 노트 ${searchCfg?.stats.indexed_notes ?? 0}건 · LSA 섹션 ${searchCfg?.stats.lsa_sections ?? 0}건 · 임베딩 ${searchCfg?.stats.embedded_notes ?? 0}건`,
                        `Defaults to built-in Zero-Model 4-Signal RRF (FTS5 BM25F + Trigram + Section LSA + Graph PPR) with 0 MB external models. Indexed: ${searchCfg?.stats.indexed_notes ?? 0} notes · LSA sections ${searchCfg?.stats.lsa_sections ?? 0} · Embedded: ${searchCfg?.stats.embedded_notes ?? 0}`
                      )}
                    </div>
                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
                      <label style={{ fontSize: 12, display: 'flex', flexDirection: 'column', gap: 3 }}>
                        <span>{tx('프로바이더', 'Provider')}</span>
                        <select
                          className="ui-input"
                          value={searchProvider}
                          onChange={(e) => setSearchProvider(e.target.value as SearchProvider)}
                        >
                          <option value="fts5">{tx('기본 (내장 Zero-Model: FTS5 + LSA + Graph)', 'Default (Built-in Zero-Model: FTS5 + LSA + Graph)')}</option>
                          <option value="ollama">{tx('Ollama (로컬 오프라인)', 'Ollama (Local Offline)')}</option>
                          <option value="openai-compatible">{tx('OpenAI 호환 API', 'OpenAI-Compatible API')}</option>
                        </select>
                      </label>
                      <label style={{ fontSize: 12, display: 'flex', flexDirection: 'column', gap: 3 }}>
                        <span>{tx('임베딩 모델', 'Embedding Model')}</span>
                        <input
                          className="ui-input"
                          disabled={searchProvider === 'fts5'}
                          placeholder={searchProvider === 'ollama' ? 'bge-m3' : 'text-embedding-3-small'}
                          value={searchModel}
                          onChange={(e) => setSearchModel(e.target.value)}
                        />
                      </label>
                    </div>
                    {searchProvider !== 'fts5' && (
                      <>
                        <label style={{ fontSize: 12, display: 'flex', flexDirection: 'column', gap: 3 }}>
                          <span>Base URL</span>
                          <input
                            className="ui-input"
                            placeholder={searchProvider === 'ollama' ? 'http://127.0.0.1:11434' : 'https://api.openai.com/v1'}
                            value={searchBaseUrl}
                            onChange={(e) => setSearchBaseUrl(e.target.value)}
                          />
                        </label>
                        {searchProvider === 'openai-compatible' && (
                          <label style={{ fontSize: 12, display: 'flex', flexDirection: 'column', gap: 3 }}>
                            <span>
                              {tx('API 키 (선택)', 'API Key (optional)')}
                              {searchCfg?.has_api_key ? ` · ${tx('저장됨', 'saved')}` : ''}
                            </span>
                            <input
                              type="password"
                              className="ui-input"
                              placeholder={searchCfg?.has_api_key ? tx('변경 시에만 입력', 'Enter only to replace') : 'sk-...'}
                              value={searchApiKey}
                              onChange={(e) => setSearchApiKey(e.target.value)}
                            />
                          </label>
                        )}
                      </>
                    )}
                    <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                      <button
                        type="button"
                        className="ui-btn primary"
                        disabled={savingSearchCfg}
                        onClick={() => void handleSaveSearchConfig()}
                      >
                        {tx('저장', 'Save')}
                      </button>
                    </div>
                  </div>
                </div>

                <div style={{ borderTop: '1px solid var(--border-subtle)', paddingTop: 14 }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8, gap: 8 }}>
                    <div style={{ fontWeight: 600 }}>{tx('외부 AI 도구 연결 (MCP 설정)', 'External AI Integration (MCP Config)')}</div>
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                      {mcpInfo?.ai_prompt && (
                        <button className="ui-btn primary" style={{ padding: '3px 8px', fontSize: 11.5 }} onClick={() => void handleCopyAiPrompt()}>
                          <Copy size={11} />
                          {tx('AI 프롬프트 복사', 'Copy AI Prompt')}
                        </button>
                      )}
                      {mcpInfo?.claude_cli && (
                        <button className="ui-btn" style={{ padding: '3px 8px', fontSize: 11.5 }} onClick={() => void handleCopyClaudeCli()}>
                          <Copy size={11} />
                          {tx('CLI 명령어 복사', 'Copy CLI')}
                        </button>
                      )}
                      <button className="ui-btn" style={{ padding: '3px 8px', fontSize: 11.5 }} onClick={() => void handleCopyMcp()}>
                        <Copy size={11} />
                        {tx('JSON 복사', 'Copy JSON')}
                      </button>
                    </div>
                  </div>
                  <div className="insp-card" style={{ cursor: 'default', display: 'flex', flexDirection: 'column', gap: 6 }}>
                    <div className="insp-card-sub">
                      {mcpInfo
                        ? tx(
                            '현재 PC의 실제 실행 경로가 자동으로 채워져 있습니다. Claude Desktop · Cursor · Antigravity 설정에 그대로 붙여 넣으면 바로 연결됩니다.',
                            'Auto-filled with the exact paths on this machine. Paste directly into Claude Desktop, Cursor, or Antigravity.'
                          )
                        : tx(
                            'Claude Code · Cursor 등 외부 AI 클라이언트에 아래 설정을 붙여 넣으면 현재 볼트를 함께 검색·제안할 수 있습니다. (args 경로는 설치 폴더에 맞게 조정)',
                            'Paste this config into Claude Code, Cursor, or another MCP client to connect your vault.'
                          )}
                    </div>
                    <pre
                      style={{
                        margin: 0,
                        padding: 8,
                        borderRadius: 6,
                        background: 'var(--bg-primary)',
                        border: '1px solid var(--border-subtle)',
                        fontSize: 11,
                        fontFamily: 'var(--font-mono)',
                        overflowX: 'auto',
                        userSelect: 'text',
                      }}
                    >
                      {mcpSnippet}
                    </pre>
                  </div>
                </div>
              </>
            )}

            {activeTab === 'plugins' && (
              <div>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 6 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 600 }}>
                    <Puzzle size={14} style={{ color: 'var(--color-lavender)' }} />
                    <span>{tx('플러그인 (plugins/)', 'Plugins (plugins/)')}</span>
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <input
                      ref={pluginFileInputRef}
                      type="file"
                      accept=".zip"
                      style={{ display: 'none' }}
                      onChange={(e) => void handleInstallPluginFile(e.target.files?.[0] || null)}
                    />
                    <button
                      type="button"
                      className="ui-btn primary"
                      style={{ padding: '4px 10px', fontSize: 12 }}
                      disabled={installingPlugin || inspectingPlugin}
                      onClick={() => pluginFileInputRef.current?.click()}
                    >
                      <Upload size={12} />
                      {inspectingPlugin
                        ? tx('검사 중...', 'Inspecting...')
                        : installingPlugin
                          ? tx('설치 중...', 'Installing...')
                          : tx('플러그인 설치 (.zip)', 'Install Plugin (.zip)')}
                    </button>
                  </div>
                </div>
                {(pluginsDir || userPluginsDir) && (
                  <div style={{ fontSize: 11.5, color: 'var(--text-faint)', marginBottom: 10, display: 'flex', flexDirection: 'column', gap: 2 }}>
                    {pluginsDir && <div>{tx('번들 경로', 'Bundled path')}: {pluginsDir}</div>}
                    {userPluginsDir && <div>{tx('외부 경로', 'User plugins path')}: {userPluginsDir}</div>}
                  </div>
                )}
                {pluginsLoading ? (
                  <div style={{ fontSize: 12, color: 'var(--text-faint)' }}>{tx('플러그인 목록을 불러오는 중...', 'Loading plugins...')}</div>
                ) : plugins.length === 0 ? (
                  <div className="insp-card" style={{ cursor: 'default', fontSize: 12, color: 'var(--text-faint)' }}>
                    {tx(
                      '설치된 플러그인이 없습니다. 상단의 "플러그인 설치 (.zip)" 버튼으로 외부 플러그인을 추가할 수 있습니다.',
                      'No plugins installed. Click "Install Plugin (.zip)" above to add external plugins.'
                    )}
                  </div>
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                    {plugins.map((p) => (
                      <div
                        key={p.id}
                        className="insp-card"
                        style={{
                          cursor: 'default',
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'flex-start',
                          gap: 10,
                        }}
                      >
                        <div style={{ minWidth: 0, flex: 1 }}>
                          <div className="insp-card-title" style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                            <span>{p.name}</span>
                            {p.version && <span className="chip">{p.version}</span>}
                            <span className="chip">
                              {p.source === 'user' ? tx('외부', 'User') : tx('번들', 'Bundled')}
                            </span>
                            {!p.valid && <span className="chip" style={{ color: '#f87171', borderColor: '#7f1d1d' }}>{tx('오류', 'Error')}</span>}
                          </div>
                          {p.description && <div className="insp-card-sub">{p.description}</div>}
                          {p.permissions.length > 0 && (
                            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 6 }}>
                              {p.permissions.map((perm) => (
                                <span key={perm} className="chip" title={perm}>
                                  {PERM_LABELS[perm] ? tx(PERM_LABELS[perm].ko, PERM_LABELS[perm].en) : perm}
                                </span>
                              ))}
                            </div>
                          )}
                          {!p.valid && p.error && (
                            <div style={{ fontSize: 11.5, color: '#f87171', marginTop: 4 }}>{p.error}</div>
                          )}
                        </div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                          {p.removable && (
                            <button
                              type="button"
                              className="ui-btn"
                              style={{ padding: '3px 7px', fontSize: 11.5, color: '#f87171' }}
                              disabled={uninstallingId === p.id}
                              onClick={() => void handleUninstallPlugin(p)}
                              title={tx('외부 플러그인 제거', 'Uninstall external plugin')}
                            >
                              <Trash2 size={12} />
                              {tx('제거', 'Remove')}
                            </button>
                          )}
                          <input
                            type="checkbox"
                            checked={p.enabled}
                            disabled={!p.valid}
                            onChange={(e) => void handleTogglePlugin(p, e.target.checked)}
                            title={p.valid ? tx('플러그인 활성화/비활성화', 'Enable/disable plugin') : p.error}
                          />
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </div>

      {pendingInstall && (
        <div
          className="modal-backdrop center"
          style={{ zIndex: 1100 }}
          onClick={(e) => {
            e.stopPropagation();
            handleCancelPluginInstall();
          }}
        >
          <div
            className="modal-card"
            style={{ maxWidth: 560, width: 'min(92vw, 560px)', display: 'flex', flexDirection: 'column', maxHeight: '82vh' }}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="modal-head">
              <strong style={{ fontSize: 14, display: 'flex', alignItems: 'center', gap: 6 }}>
                <AlertTriangle size={15} style={{ color: 'rgb(var(--color-orange-rgb))' }} />
                {tx('플러그인 설치 전 보안 확인', 'Review Plugin Security Before Installing')}
              </strong>
              <button className="icon-btn" onClick={handleCancelPluginInstall} disabled={installingPlugin}>
                <X size={16} />
              </button>
            </div>
            <div className="modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 12, fontSize: 12.5, overflowY: 'auto' }}>
              <div className="insp-card" style={{ cursor: 'default', display: 'flex', flexDirection: 'column', gap: 4 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                  <strong>{pendingInstall.inspection.plugin.name}</strong>
                  <span className="chip">{pendingInstall.inspection.plugin.id}</span>
                  <span className="chip">v{pendingInstall.inspection.plugin.version}</span>
                  {pendingInstall.inspection.already_installed && (
                    <span className="chip warn">{tx('기존 플러그인 덮어쓰기', 'Update existing plugin')}</span>
                  )}
                </div>
                {pendingInstall.inspection.plugin.description && (
                  <div className="insp-card-sub">{pendingInstall.inspection.plugin.description}</div>
                )}
                <div style={{ fontSize: 11, color: 'var(--text-faint)', marginTop: 2, wordBreak: 'break-all' }}>
                  SHA-256: <code>{pendingInstall.inspection.sha256}</code>
                </div>
                <div style={{ fontSize: 11, color: 'var(--text-faint)' }}>
                  {tx(
                    `파일 ${pendingInstall.inspection.file_count}개 · ${(pendingInstall.inspection.total_bytes / 1024).toFixed(1)} KB`,
                    `${pendingInstall.inspection.file_count} files · ${(pendingInstall.inspection.total_bytes / 1024).toFixed(1)} KB`
                  )}
                </div>
              </div>

              <div>
                <div style={{ fontWeight: 600, marginBottom: 4 }}>{tx('요청 권한', 'Requested Permissions')}</div>
                {pendingInstall.inspection.plugin.permissions.length === 0 ? (
                  <div style={{ fontSize: 12, color: 'var(--text-faint)' }}>{tx('선언된 권한 없음', 'No declared permissions')}</div>
                ) : (
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                    {pendingInstall.inspection.plugin.permissions.map((perm) => (
                      <span
                        key={perm}
                        className={`chip ${SENSITIVE_PERMS.has(perm) ? 'warn' : ''}`}
                        title={perm}
                      >
                        {PERM_LABELS[perm] ? tx(PERM_LABELS[perm].ko, PERM_LABELS[perm].en) : perm}
                      </span>
                    ))}
                  </div>
                )}
              </div>

              <div
                style={{
                  border: '1px solid rgba(var(--color-orange-rgb), 0.45)',
                  background: 'rgba(var(--color-orange-rgb), 0.08)',
                  borderRadius: 6,
                  padding: '10px 12px',
                  fontSize: 12,
                  lineHeight: 1.5,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 6,
                }}
              >
                <div style={{ fontWeight: 600, color: 'rgb(var(--color-orange-rgb))' }}>
                  {tx(
                    '주의: 플러그인 코드는 로컬 백엔드 프로세스에서 직접 실행됩니다.',
                    'Warning: Plugin Python code executes directly inside your local backend process.'
                  )}
                </div>
                <div style={{ color: 'var(--text-normal)' }}>
                  {tx(
                    '서드파티 플러그인은 OS/WASM 샌드박스로 격리되지 않습니다. 신뢰할 수 있는 출처의 .zip 파일만 설치하세요.',
                    'Third-party plugins are not OS/WASM sandboxed. Only install .zip archives from sources you trust.'
                  )}
                </div>
                {(pendingInstall.inspection.plugin.entry.backend || pendingInstall.inspection.plugin.entry.mcp) && (
                  <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                    {pendingInstall.inspection.plugin.entry.backend && (
                      <div>backend entry: <code>{pendingInstall.inspection.plugin.entry.backend}</code></div>
                    )}
                    {pendingInstall.inspection.plugin.entry.mcp && (
                      <div>mcp entry: <code>{pendingInstall.inspection.plugin.entry.mcp}</code></div>
                    )}
                  </div>
                )}
                {pendingInstall.inspection.python_files.length > 0 && (
                  <div style={{ fontSize: 11.5 }}>
                    <div style={{ fontWeight: 600, marginBottom: 2 }}>
                      {tx('포함된 Python 파일', 'Included Python Files')} ({pendingInstall.inspection.python_files.length})
                    </div>
                    <ul style={{ margin: 0, paddingLeft: 16, maxHeight: 110, overflowY: 'auto', fontFamily: 'var(--font-mono)', fontSize: 11 }}>
                      {pendingInstall.inspection.python_files.map((fp) => (
                        <li key={fp}>{fp}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>

              <label style={{ display: 'flex', alignItems: 'flex-start', gap: 8, fontSize: 12, cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={trustConfirmed}
                  onChange={(e) => setTrustConfirmed(e.target.checked)}
                  style={{ marginTop: 2 }}
                />
                <span>
                  {tx(
                    '이 플러그인의 출처를 신뢰하며, 로컬 백엔드 프로세스에서 Python 코드가 실행될 수 있음을 이해했습니다.',
                    'I trust the source of this plugin and understand it can execute Python code inside the local backend process.'
                  )}
                </span>
              </label>

              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, paddingTop: 4 }}>
                <button
                  type="button"
                  className="ui-btn"
                  disabled={installingPlugin}
                  onClick={handleCancelPluginInstall}
                >
                  {tx('취소', 'Cancel')}
                </button>
                <button
                  type="button"
                  className="ui-btn primary"
                  disabled={!trustConfirmed || installingPlugin}
                  onClick={() => void handleConfirmPluginInstall()}
                >
                  {installingPlugin ? tx('설치 중...', 'Installing...') : tx('확인 및 설치', 'Confirm & Install')}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
