import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  getBackendConfig,
  getBackendStatus,
  getPlatform,
  isDesktopApp,
  listRecentVaults,
  onBackendStatus,
  openBackendLogs,
  openExternal,
  openWithDefaultApp,
  pickInboxFile,
  restartBackend,
  setDesktopLocale,
  showInFolder,
  startFileDrag,
  switchVault,
} from './desktop';

describe('desktop bridge boundary', () => {
  afterEach(() => {
    delete window.stratum;
    vi.restoreAllMocks();
  });

  it('falls back safely in web mode when window.stratum is absent', async () => {
    const openSpy = vi.spyOn(window, 'open').mockImplementation(() => null);
    expect(isDesktopApp()).toBe(false);
    expect(getPlatform()).toBe('web');
    expect(await getBackendConfig()).toBeNull();
    expect(startFileDrag('프로젝트/test.md')).toBe(false);
    expect((await showInFolder('프로젝트/test.md')).ok).toBe(false);
    expect((await openWithDefaultApp('프로젝트/test.md')).ok).toBe(false);
    expect((await pickInboxFile({ pluginId: 'custom-importer', subdir: 'notes', extensions: ['txt'] })).ok).toBe(false);
    expect(await listRecentVaults()).toEqual({ ok: false, current: '', vaults: [] });
    expect((await switchVault('/tmp/vault-b')).ok).toBe(false);
    expect(await getBackendStatus()).toBeNull();
    expect((await restartBackend()).ok).toBe(false);
    expect((await openBackendLogs()).ok).toBe(false);
    const unsub = onBackendStatus(() => {});
    unsub();
    await setDesktopLocale('en');
    await openExternal('https://example.com');
    expect(openSpy).toHaveBeenCalledWith('https://example.com', '_blank', 'noopener');
  });

  it('delegates directly to window.stratum when running in Electron', async () => {
    const mockBridge = {
      getBackendConfig: vi.fn().mockResolvedValue({ baseUrl: 'http://127.0.0.1:19999', token: 'abc' }),
      openExternal: vi.fn().mockResolvedValue(undefined),
      showInFolder: vi.fn().mockResolvedValue({ ok: true }),
      openWithDefaultApp: vi.fn().mockResolvedValue({ ok: true }),
      startFileDrag: vi.fn(),
      pickInboxFile: vi.fn().mockResolvedValue({ ok: true, inboxPath: '/inbox/notes/a.txt', filename: 'a.txt' }),
      listRecentVaults: vi.fn().mockResolvedValue({
        ok: true,
        current: 'C:/vault-a',
        vaults: [{ path: 'C:/vault-a', name: 'vault-a', lastOpenedAt: '2026-12-28T00:00:00Z', exists: true }],
      }),
      switchVault: vi.fn().mockResolvedValue({ ok: true, vaultRoot: 'C:/vault-b' }),
      setLocale: vi.fn().mockResolvedValue({ ok: true, locale: 'en' }),
      getBackendStatus: vi.fn().mockResolvedValue({
        state: 'ready',
        attempt: 0,
        maxAttempts: 3,
        logPath: 'C:/logs/backend.log',
      }),
      restartBackend: vi.fn().mockResolvedValue({ ok: true }),
      openBackendLogs: vi.fn().mockResolvedValue({ ok: true, logPath: 'C:/logs/backend.log' }),
      onBackendStatus: vi.fn().mockReturnValue(vi.fn()),
      platform: 'win32',
    };
    window.stratum = mockBridge;

    expect(isDesktopApp()).toBe(true);
    expect(getPlatform()).toBe('win32');
    expect(await getBackendConfig()).toEqual({ baseUrl: 'http://127.0.0.1:19999', token: 'abc' });
    expect(startFileDrag('내신/exam.pdf')).toBe(true);
    expect(mockBridge.startFileDrag).toHaveBeenCalledWith('내신/exam.pdf');
    expect(await showInFolder('내신/exam.pdf')).toEqual({ ok: true });
    expect(mockBridge.showInFolder).toHaveBeenCalledWith('내신/exam.pdf');
    expect(await openWithDefaultApp('내신/exam.pdf')).toEqual({ ok: true });
    expect(mockBridge.openWithDefaultApp).toHaveBeenCalledWith('내신/exam.pdf');
    expect(
      await pickInboxFile({
        pluginId: 'custom-importer',
        subdir: 'notes',
        extensions: ['txt', 'md'],
        title: 'Select Note',
      })
    ).toEqual({ ok: true, inboxPath: '/inbox/notes/a.txt', filename: 'a.txt' });
    expect(mockBridge.pickInboxFile).toHaveBeenCalledWith({
      pluginId: 'custom-importer',
      subdir: 'notes',
      extensions: ['txt', 'md'],
      title: 'Select Note',
    });
    expect((await listRecentVaults()).current).toBe('C:/vault-a');
    expect(await switchVault('C:/vault-b')).toEqual({ ok: true, vaultRoot: 'C:/vault-b' });
    expect(await getBackendStatus()).toEqual({
      state: 'ready',
      attempt: 0,
      maxAttempts: 3,
      logPath: 'C:/logs/backend.log',
    });
    expect(await restartBackend()).toEqual({ ok: true });
    expect(await openBackendLogs()).toEqual({ ok: true, logPath: 'C:/logs/backend.log' });
    const statusCb = vi.fn();
    const unsubMock = vi.fn();
    mockBridge.onBackendStatus.mockReturnValue(unsubMock);
    const unsub = onBackendStatus(statusCb);
    expect(mockBridge.onBackendStatus).toHaveBeenCalledWith(statusCb);
    unsub();
    expect(unsubMock).toHaveBeenCalledTimes(1);
    await setDesktopLocale('en');
    expect(mockBridge.setLocale).toHaveBeenCalledWith('en');
    await openExternal('https://example.com');
    expect(mockBridge.openExternal).toHaveBeenCalledWith('https://example.com');
  });
});
