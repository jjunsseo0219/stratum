import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  getBackendConfig,
  getPlatform,
  isDesktopApp,
  openExternal,
  openWithDefaultApp,
  showInFolder,
  startFileDrag,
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
    await openExternal('https://example.com');
    expect(mockBridge.openExternal).toHaveBeenCalledWith('https://example.com');
  });
});
