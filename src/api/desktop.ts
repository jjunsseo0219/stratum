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

export async function pickInboxFile(
  pluginId: 'exam-analyzer' | 'office-converter'
): Promise<{ ok: boolean; canceled?: boolean; inboxPath?: string; filename?: string; error?: string }> {
  if (!isDesktopApp() || !window.stratum?.pickInboxFile) {
    return { ok: false, error: '데스크톱 앱에서만 파일 선택 다이얼로그를 지원합니다.' };
  }
  return window.stratum.pickInboxFile(pluginId);
}

export async function pickVaultFolder(): Promise<{
  ok: boolean;
  canceled?: boolean;
  vaultRoot?: string;
  error?: string;
}> {
  if (!isDesktopApp() || !window.stratum?.pickVaultFolder) {
    return { ok: false, error: '데스크톱 앱에서만 볼트 폴더 선택을 지원합니다.' };
  }
  return window.stratum.pickVaultFolder();
}

export async function openVaultFolder(): Promise<DesktopActionResult> {
  if (!isDesktopApp() || !window.stratum?.openVaultFolder) {
    return { ok: false, error: '데스크톱 앱에서만 볼트 폴더 열기를 지원합니다.' };
  }
  return window.stratum.openVaultFolder();
}

export async function trashFile(relPath: string): Promise<DesktopActionResult> {
  if (!isDesktopApp() || !window.stratum?.trashFile) {
    return { ok: false, error: '데스크톱 앱에서만 휴지통 이동을 지원합니다.' };
  }
  return window.stratum.trashFile(relPath);
}

export function getPlatform(): string {
  if (isDesktopApp() && window.stratum?.platform) return window.stratum.platform;
  return 'web';
}
