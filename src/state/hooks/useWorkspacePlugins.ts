import { useCallback, useState } from 'react';
import { api } from '../../api/client';
import type { PluginManifestSummary } from '../../types/vault';

export function useWorkspacePlugins() {
  const [plugins, setPlugins] = useState<PluginManifestSummary[]>([]);
  const [enabledPlugins, setEnabledPlugins] = useState<Record<string, boolean>>({});

  const applyPluginsList = useCallback((list: PluginManifestSummary[]) => {
    setPlugins(list);
    const map: Record<string, boolean> = {};
    for (const p of list) {
      map[p.id] = Boolean(p.valid && p.enabled);
    }
    setEnabledPlugins(map);
  }, []);

  const refreshPlugins = useCallback(async () => {
    try {
      const res = await api.plugins();
      applyPluginsList(res.plugins || []);
    } catch {
      // keep existing visibility if plugins endpoint is unavailable
    }
  }, [applyPluginsList]);

  const isPluginEnabled = useCallback(
    (id: string) => enabledPlugins[id] ?? false,
    [enabledPlugins]
  );

  const hasUiContribution = useCallback(
    (slotKey: string) =>
      plugins.some((p) => {
        if (!p.valid || !(enabledPlugins[p.id] ?? p.enabled)) return false;
        const ui = (p.contributes as { ui?: unknown } | undefined)?.ui;
        return Array.isArray(ui) && ui.includes(slotKey);
      }),
    [plugins, enabledPlugins]
  );

  const hasInboxContribution = useCallback(
    (inboxKey: string) =>
      plugins.some((p) => {
        if (!p.valid || !(enabledPlugins[p.id] ?? p.enabled)) return false;
        const inbox = (p.contributes as { inbox?: unknown } | undefined)?.inbox;
        if (Array.isArray(inbox) && inbox.includes(inboxKey)) return true;
        return p.inbox_config?.subdir === inboxKey;
      }),
    [plugins, enabledPlugins]
  );

  const setPluginEnabledLocal = useCallback((id: string, enabled: boolean) => {
    setEnabledPlugins((prev) => ({ ...prev, [id]: enabled }));
    setPlugins((prev) => prev.map((p) => (p.id === id ? { ...p, enabled } : p)));
  }, []);

  return {
    plugins,
    applyPluginsList,
    refreshPlugins,
    enabledPlugins,
    isPluginEnabled,
    hasUiContribution,
    hasInboxContribution,
    setPluginEnabledLocal,
  };
}
