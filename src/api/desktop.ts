import type { DesktopActionResult } from '../types/vault';

/**
 * Single renderer boundary for Electron desktop-only capabilities.
 * React components must import from this module instead of touching window.stratum directly.
 */
export function isDesktopApp(): boolean {
  return typeof window !== 'undefined' && Boolean(window.stratum);
}

export async function getBackendConfig(): Promise<{ baseUrl: string; token: string; vaultRoot?: string } | null> {
  if (!isDesktopApp() || !window.stratum?.getBackendConfig) return null;
  try {
    return await window.stratum.getBackendConfig();
  } catch {
    return null;
  }
}

export async function openExternal(url: string): Promise<void> {
  if (isDesktopApp() && window.stratum?.openExternal) {
    await window.stratum.openExternal(url);
    return;
  }
  window.open(url, '_blank', 'noopener');
}

export async function showInFolder(relPath: string): Promise<DesktopActionResult> {
  if (!isDesktopApp() || !window.stratum?.showInFolder) {
    return { ok: false, error: '데스크톱 앱에서만 탐색기 열기를 지원합니다.' };
  }
  return window.stratum.showInFolder(relPath);
}

export async function openWithDefaultApp(relPath: string): Promise<DesktopActionResult> {
  if (!isDesktopApp() || !window.stratum?.openWithDefaultApp) {
    return { ok: false, error: '데스크톱 앱에서만 기본 앱 열기를 지원합니다.' };
  }
  return window.stratum.openWithDefaultApp(relPath);
}

export function startFileDrag(relPath: string): boolean {
  if (!isDesktopApp() || !window.stratum?.startFileDrag) return false;
  window.stratum.startFileDrag(relPath);
  return true;
}

export function getPlatform(): string {
  if (isDesktopApp() && window.stratum?.platform) return window.stratum.platform;
  return 'web';
}
