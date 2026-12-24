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
  platform: process.platform,
});
