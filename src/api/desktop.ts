import type {
  BackendLifecycleStatus,
  DesktopActionResult,
  PickInboxFileOptions,
  RecentVaultEntry,
} from '../types/vault';

function desktopMsg(ko: string, en: string): string {
  try {
    if (typeof window !== 'undefined' && window.localStorage?.getItem('stratum:lang') === 'en') {
      return en;
    }
  } catch {
    // ignore storage errors
  }
  return ko;
}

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
    return {
      ok: false,
      error: desktopMsg('데스크톱 앱에서만 탐색기 열기를 지원합니다.', 'Show in folder is only supported in the desktop app.'),
    };
  }
  return window.stratum.showInFolder(relPath);
}

export async function openWithDefaultApp(relPath: string): Promise<DesktopActionResult> {
  if (!isDesktopApp() || !window.stratum?.openWithDefaultApp) {
    return {
      ok: false,
      error: desktopMsg('데스크톱 앱에서만 기본 앱 열기를 지원합니다.', 'Open with default app is only supported in the desktop app.'),
    };
  }
  return window.stratum.openWithDefaultApp(relPath);
}

export function startFileDrag(relPath: string): boolean {
  if (!isDesktopApp() || !window.stratum?.startFileDrag) return false;
  window.stratum.startFileDrag(relPath);
  return true;
}

export async function pickInboxFile(
  options: PickInboxFileOptions | string
): Promise<{ ok: boolean; canceled?: boolean; inboxPath?: string; filename?: string; error?: string }> {
  if (!isDesktopApp() || !window.stratum?.pickInboxFile) {
    return {
      ok: false,
      error: desktopMsg('데스크톱 앱에서만 파일 선택 다이얼로그를 지원합니다.', 'File picker dialog is only supported in the desktop app.'),
    };
  }
  return window.stratum.pickInboxFile(options);
}

export async function pickVaultFolder(): Promise<{
  ok: boolean;
  canceled?: boolean;
  vaultRoot?: string;
  error?: string;
}> {
  if (!isDesktopApp() || !window.stratum?.pickVaultFolder) {
    return {
      ok: false,
      error: desktopMsg('데스크톱 앱에서만 볼트 폴더 선택을 지원합니다.', 'Vault folder picker is only supported in the desktop app.'),
    };
  }
  return window.stratum.pickVaultFolder();
}

export async function listRecentVaults(): Promise<{
  ok: boolean;
  current: string;
  vaults: RecentVaultEntry[];
}> {
  if (!isDesktopApp() || !window.stratum?.listRecentVaults) {
    return { ok: false, current: '', vaults: [] };
  }
  try {
    return await window.stratum.listRecentVaults();
  } catch {
    return { ok: false, current: '', vaults: [] };
  }
}

export async function switchVault(targetPath: string): Promise<{
  ok: boolean;
  vaultRoot?: string;
  error?: string;
}> {
  if (!isDesktopApp() || !window.stratum?.switchVault) {
    return {
      ok: false,
      error: desktopMsg('데스크톱 앱에서만 볼트 전환을 지원합니다.', 'Vault switching is only supported in the desktop app.'),
    };
  }
  return window.stratum.switchVault(targetPath);
}

export async function setDesktopLocale(locale: 'ko' | 'en'): Promise<void> {
  if (!isDesktopApp() || !window.stratum?.setLocale) return;
  try {
    await window.stratum.setLocale(locale);
  } catch {
    // ignore IPC error
  }
}

export async function openVaultFolder(): Promise<DesktopActionResult> {
  if (!isDesktopApp() || !window.stratum?.openVaultFolder) {
    return {
      ok: false,
      error: desktopMsg('데스크톱 앱에서만 볼트 폴더 열기를 지원합니다.', 'Open vault folder is only supported in the desktop app.'),
    };
  }
  return window.stratum.openVaultFolder();
}

export async function trashFile(relPath: string): Promise<DesktopActionResult> {
  if (!isDesktopApp() || !window.stratum?.trashFile) {
    return {
      ok: false,
      error: desktopMsg('데스크톱 앱에서만 휴지통 이동을 지원합니다.', 'Move to trash is only supported in the desktop app.'),
    };
  }
  return window.stratum.trashFile(relPath);
}

export async function getBackendStatus(): Promise<BackendLifecycleStatus | null> {
  if (!isDesktopApp() || !window.stratum?.getBackendStatus) return null;
  try {
    return await window.stratum.getBackendStatus();
  } catch {
    return null;
  }
}

export async function restartBackend(): Promise<DesktopActionResult> {
  if (!isDesktopApp() || !window.stratum?.restartBackend) {
    return {
      ok: false,
      error: desktopMsg('데스크톱 앱에서만 백엔드 재시작을 지원합니다.', 'Backend restart is only supported in the desktop app.'),
    };
  }
  return window.stratum.restartBackend();
}

export async function openBackendLogs(): Promise<DesktopActionResult & { logPath?: string }> {
  if (!isDesktopApp() || !window.stratum?.openBackendLogs) {
    return {
      ok: false,
      error: desktopMsg('데스크톱 앱에서만 진단 로그 열기를 지원합니다.', 'Opening diagnostic logs is only supported in the desktop app.'),
    };
  }
  return window.stratum.openBackendLogs();
}

export function onBackendStatus(cb: (status: BackendLifecycleStatus) => void): () => void {
  if (!isDesktopApp() || !window.stratum?.onBackendStatus) return () => {};
  return window.stratum.onBackendStatus(cb);
}

export function getPlatform(): string {
  if (isDesktopApp() && window.stratum?.platform) return window.stratum.platform;
  return 'web';
}
