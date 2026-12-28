import { contextBridge, ipcRenderer } from 'electron';

contextBridge.exposeInMainWorld('stratum', {
  getBackendConfig: (): Promise<{ baseUrl: string; token: string; vaultRoot: string }> =>
    ipcRenderer.invoke('stratum:get-backend-config'),
  openExternal: (url: string): Promise<void> => ipcRenderer.invoke('stratum:open-external', url),
  showInFolder: (relPath: string): Promise<{ ok: boolean; error?: string }> =>
    ipcRenderer.invoke('stratum:show-in-folder', relPath),
  openWithDefaultApp: (relPath: string): Promise<{ ok: boolean; error?: string }> =>
    ipcRenderer.invoke('stratum:open-with-default-app', relPath),
  startFileDrag: (relPath: string): void => {
    ipcRenderer.send('stratum:start-file-drag', relPath);
  },
  pickInboxFile: (
    options: { pluginId: string; subdir?: string; extensions?: string[]; title?: string } | string
  ): Promise<{ ok: boolean; canceled?: boolean; inboxPath?: string; filename?: string; error?: string }> =>
    ipcRenderer.invoke('stratum:pick-inbox-file', options),
  pickVaultFolder: (): Promise<{ ok: boolean; canceled?: boolean; vaultRoot?: string; error?: string }> =>
    ipcRenderer.invoke('stratum:pick-vault-folder'),
  listRecentVaults: (): Promise<{
    ok: boolean;
    current: string;
    vaults: { path: string; name: string; lastOpenedAt: string; exists: boolean }[];
  }> => ipcRenderer.invoke('stratum:list-recent-vaults'),
  switchVault: (targetPath: string): Promise<{ ok: boolean; vaultRoot?: string; error?: string }> =>
    ipcRenderer.invoke('stratum:switch-vault', targetPath),
  setLocale: (locale: 'ko' | 'en'): Promise<{ ok: boolean; locale?: 'ko' | 'en' }> =>
    ipcRenderer.invoke('stratum:set-locale', locale),
  getBackendStatus: (): Promise<{
    state: 'ready' | 'restarting' | 'crashed';
    attempt: number;
    maxAttempts: number;
    code?: number | null;
    signal?: string | null;
    logPath: string;
    message?: string;
  } | null> => ipcRenderer.invoke('stratum:get-backend-status'),
  restartBackend: (): Promise<{ ok: boolean; error?: string }> =>
    ipcRenderer.invoke('stratum:restart-backend'),
  openBackendLogs: (): Promise<{ ok: boolean; logPath?: string; error?: string }> =>
    ipcRenderer.invoke('stratum:open-backend-logs'),
  onBackendStatus: (
    cb: (status: {
      state: 'ready' | 'restarting' | 'crashed';
      attempt: number;
      maxAttempts: number;
      code?: number | null;
      signal?: string | null;
      logPath: string;
      message?: string;
    }) => void
  ): (() => void) => {
    const listener = (
      _ev: Electron.IpcRendererEvent,
      status: {
        state: 'ready' | 'restarting' | 'crashed';
        attempt: number;
        maxAttempts: number;
        code?: number | null;
        signal?: string | null;
        logPath: string;
        message?: string;
      }
    ) => cb(status);
    ipcRenderer.on('stratum:backend-status', listener);
    return () => ipcRenderer.removeListener('stratum:backend-status', listener);
  },
  openVaultFolder: (): Promise<{ ok: boolean; error?: string }> =>
    ipcRenderer.invoke('stratum:open-vault-folder'),
  trashFile: (relPath: string): Promise<{ ok: boolean; error?: string }> =>
    ipcRenderer.invoke('stratum:trash-file', relPath),
  platform: process.platform,
});
