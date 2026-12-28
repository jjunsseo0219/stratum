import {
  app,
  BrowserWindow,
  dialog,
  ipcMain,
  IpcMainEvent,
  IpcMainInvokeEvent,
  net as electronNet,
  nativeImage,
  NativeImage,
  protocol,
  session,
  shell,
} from 'electron';
import { ChildProcess, spawn, spawnSync } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const IS_PACKAGED = app.isPackaged;
const PROJECT_ROOT = IS_PACKAGED ? process.resourcesPath : path.resolve(__dirname, '..');

function loadDotEnv(envPath: string): void {
  if (process.env.STRATUM_DISABLE_DOTENV?.trim() === '1') {
    return;
  }
  try {
    if (!fs.existsSync(envPath) || !fs.statSync(envPath).isFile()) {
      return;
    }
    const text = fs.readFileSync(envPath, 'utf-8');
    for (const rawLine of text.split(/\r?\n/)) {
      let line = rawLine.trim();
      if (!line || line.startsWith('#')) continue;
      if (line.startsWith('export ')) {
        line = line.slice(7).trim();
      }
      const eqIdx = line.indexOf('=');
      if (eqIdx === -1) continue;
      const key = line.slice(0, eqIdx).trim();
      if (!key) continue;
      let val = line.slice(eqIdx + 1).trim();
      if (
        val.length >= 2 &&
        val[0] === val[val.length - 1] &&
        (val[0] === '"' || val[0] === "'")
      ) {
        val = val.slice(1, -1);
      } else {
        for (let i = 1; i < val.length; i += 1) {
          if (val[i] === '#' && /\s/.test(val[i - 1])) {
            val = val.slice(0, i).trimEnd();
            break;
          }
        }
      }
      if (!(key in process.env)) {
        process.env[key] = val;
      }
    }
  } catch {
    // Best-effort loader; ignore unreadable .env
  }
}

loadDotEnv(path.join(PROJECT_ROOT, '.env'));

const IS_DEV = process.env.STRATUM_DEV === '1';
interface PythonCommand {
  command: string;
  prefixArgs: string[];
}

function probePython(command: string, prefixArgs: string[]): boolean {
  try {
    const res = spawnSync(
      command,
      [...prefixArgs, '-c', 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'],
      { stdio: 'ignore', windowsHide: true, timeout: 5000 },
    );
    return !res.error && res.status === 0;
  } catch {
    return false;
  }
}

function resolvePythonCommand(): PythonCommand {
  const envPy = process.env.STRATUM_PYTHON?.trim();
  if (envPy) {
    return { command: envPy, prefixArgs: [] };
  }
  const bundledCandidates =
    process.platform === 'win32'
      ? [
          path.join(PROJECT_ROOT, 'bundled-python', 'python.exe'),
          path.join(PROJECT_ROOT, 'bundled-python', 'python', 'python.exe'),
        ]
      : [
          path.join(PROJECT_ROOT, 'bundled-python', 'bin', 'python3'),
          path.join(PROJECT_ROOT, 'bundled-python', 'python', 'bin', 'python3'),
        ];
  for (const bundledExe of bundledCandidates) {
    if (fs.existsSync(bundledExe)) {
      return { command: bundledExe, prefixArgs: [] };
    }
  }
  const winVenv = path.join(PROJECT_ROOT, '.venv', 'Scripts', 'python.exe');
  if (fs.existsSync(winVenv)) {
    return { command: winVenv, prefixArgs: [] };
  }
  const posixVenv = path.join(PROJECT_ROOT, '.venv', 'bin', 'python');
  if (fs.existsSync(posixVenv)) {
    return { command: posixVenv, prefixArgs: [] };
  }
  const candidates: PythonCommand[] =
    process.platform === 'win32'
      ? [
          { command: 'py', prefixArgs: ['-3'] },
          { command: 'python', prefixArgs: [] },
          { command: 'python3', prefixArgs: [] },
        ]
      : [
          { command: 'python3', prefixArgs: [] },
          { command: 'python', prefixArgs: [] },
        ];
  for (const candidate of candidates) {
    if (probePython(candidate.command, candidate.prefixArgs)) {
      return candidate;
    }
  }
  return {
    command: process.platform === 'win32' ? 'python' : 'python3',
    prefixArgs: [],
  };
}
let vaultRoot = resolveInitialVaultRoot();
const DIST_ROOT = IS_PACKAGED
  ? (fs.existsSync(path.join(process.resourcesPath, 'app.asar.unpacked', 'dist'))
      ? path.join(process.resourcesPath, 'app.asar.unpacked', 'dist')
      : path.join(app.getAppPath(), 'dist'))
  : path.join(PROJECT_ROOT, 'dist');
const BASE_SKIP_DIRS = ['.git', '.obsidian', '.raw', '.archive', '.sub', 'node_modules', '__pycache__'];
const SKIP_DIRS = new Set([
  ...BASE_SKIP_DIRS,
  ...(process.env.STRATUM_IGNORE_DIRS || '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean),
]);
const SENSITIVE_KEYWORDS = [
  '2fa',
  '비밀번호',
  'password',
  'secret',
  'credential',
  '백업_코드',
  'apikey',
  'api_key',
  'api-key',
  'access_token',
  'private_key',
  'id_rsa',
  'id_ed25519',
  'keystore',
];
const SENSITIVE_EXTS = ['.env', '.pem', '.key', '.p12', '.pfx'];
const SAFE_OPEN_EXTENSIONS = new Set([
  '.md',
  '.txt',
  '.pdf',
  '.png',
  '.jpg',
  '.jpeg',
  '.webp',
  '.gif',
  '.hwpx',
  '.hwp',
  '.docx',
  '.pptx',
  '.xlsx',
  '.csv',
]);
const SAFE_INBOX_PICKER_EXTS = new Set([
  'pdf',
  'png',
  'jpg',
  'jpeg',
  'webp',
  'hwpx',
  'hwp',
  'docx',
  'pptx',
  'xlsx',
  'csv',
  'txt',
  'md',
]);
const SUBDIR_SAFE_RE = /^[a-z0-9][a-z0-9_-]{0,48}$/;
const MAX_PICKED_FILE_BYTES = 50 * 1024 * 1024;

// Register privileged app:// scheme BEFORE app.whenReady()
protocol.registerSchemesAsPrivileged([
  {
    scheme: 'app',
    privileges: {
      standard: true,
      secure: true,
      supportFetchAPI: true,
      corsEnabled: true,
    },
  },
]);

// 16x16 Stratum Terra Amber fallback PNG so Windows webContents.startDrag never fails with an empty icon.
const FALLBACK_DRAG_ICON_DATA_URL =
  'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAYAAAAf8/9hAAAC9ElEQVR4nE1TS28bVRg93713MnX9jN04RW3SSFiiEEokQEVigaAglUdAYsGOHaz6o1qJXZdIICQoAolFQU2FBDQvEMQJDq1jx494Ys/cx4e+yaazu/rOOffOOecjAApA+OTG2qXeSfq+d6EeABCD8NTHBBag1mrQLJS+ufvTxoFwSYY3Xn3+vVGS3kmtXwQYRJSz1dkYHBgiyswijThS3Vop/uz7B9tfkdy82xluTlNXAbPTSlFkCJoI1jnRQxQZeGZYx/AhMECmEEeTpYXzq+Zxb/ZhZkMlhOBiow0hwKYO0AqtpSZAhL8PnsC6AG0MlCakLrjM+dJgYj8y1mf1wIEVEU0zj4v1Il5/aQVvv3YV11ev5AIP/mjj3i9buP97G08GCQQrHOt93bAiTyBKrcWt9Wv49OO38MzFpviKaZLkHtx840XcfHMNnf3/cPvud7hzbxtxPEfM7E3wnsABSikUsx5OHv0Ie7iIYnMZ52oLucD+zg4O/9pFv9OG659Aaw3m3FYyAshtAePbnVMszie4NNyF2vsTlfkG9jt9HB91US4VkJgyfhvMwDwFs5ZHQoVwFo/1jPVnDZ6rMqL4PDgqoNPtI7DDSusKqo0GSn6KtUqaJyJhyBuMvMAHaQ3ji4dDdI8naDUi1KpFVGsldBOLjV/3MBon6M+An490Hm3IRQJMCMxyyDzjWo1wuUAYTyx642PQvwMcjaYozhksVgu4UAK60wztYcBcJCUjNsysRURKtnk0A2fAUjVCvRiBNKFRLmB06rCxN8HByOJxqgFE8gvsvdcGhAEzE3HgR0PC9jCgPjfDSilFq6ZxOM7wzzhgaBVOhQgFwUpxZC/o3eutyzud8WYys2VFcNIcz4ALATGJTYAjLeXJt47FcoYpnjPJSvPCar4tL19dXh9MZrfTzC/IVMAyOKNLxLlveVqyaHGke/VK/PnDrYMv86UT7DuvvLDcG518YNnXz1YPZ1fmRclVWM4RqcH8QvnrH+5vtYX7P9+nj78IS+cNAAAAAElFTkSuQmCC';

const BACKEND_LOG_MAX_BYTES = 5 * 1024 * 1024;
const BACKEND_LOG_MAX_FILES = 3;
const MAX_CRASH_RESTARTS = 3;
const CRASH_RESET_HEALTHY_MS = 30_000;

interface BackendLifecycleStatus {
  state: 'ready' | 'restarting' | 'crashed';
  attempt: number;
  maxAttempts: number;
  code?: number | null;
  signal?: string | null;
  logPath: string;
  message?: string;
}

let mainWindow: BrowserWindow | null = null;
let backendProc: ChildProcess | null = null;
let backendBaseUrl = 'http://127.0.0.1:18765';
let backendToken = '';
let agentToken = '';
let cachedDragIcon: NativeImage | null = null;
let isQuitting = false;
let isSwitchingVault = false;
let isManualRestarting = false;
let crashRestartCount = 0;
let crashResetTimer: NodeJS.Timeout | null = null;
let crashRetryTimer: NodeJS.Timeout | null = null;
let activatingWindow = false;
let lastBackendStatus: BackendLifecycleStatus = {
  state: 'ready',
  attempt: 0,
  maxAttempts: MAX_CRASH_RESTARTS,
  logPath: '',
};

function getAppDataDir(): string {
  const envDir = process.env.STRATUM_APP_DATA_DIR?.trim();
  if (envDir) {
    return path.resolve(envDir);
  }
  const base =
    process.platform === 'win32'
      ? process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local')
      : process.env.XDG_DATA_HOME || path.join(os.homedir(), '.local', 'share');
  return path.resolve(path.join(base, 'stratum'));
}

interface RecentVaultEntry {
  path: string;
  name: string;
  lastOpenedAt: string;
}

interface AppConfig {
  vaultRoot?: string;
  recentVaults?: RecentVaultEntry[];
  locale?: 'ko' | 'en';
}

const MAX_RECENT_VAULTS = 10;

function detectSystemLocale(): 'ko' | 'en' {
  try {
    const loc = Intl.DateTimeFormat().resolvedOptions().locale.toLowerCase();
    return loc.startsWith('ko') ? 'ko' : 'en';
  } catch {
    return 'en';
  }
}

let currentLocale: 'ko' | 'en' = (() => {
  const saved = loadAppConfig().locale;
  if (saved === 'ko' || saved === 'en') return saved;
  return detectSystemLocale();
})();

function t(ko: string, en: string): string {
  return currentLocale === 'en' ? en : ko;
}

function getVaultId(targetRoot: string = vaultRoot): string {
  let norm = path.resolve(targetRoot).replace(/\\/g, '/');
  if (process.platform === 'win32') {
    norm = norm.toLowerCase();
  }
  norm = norm.replace(/\/+$/, '') || '/';
  return crypto.createHash('sha256').update(norm, 'utf-8').digest('hex').slice(0, 12);
}

function getVaultDataDir(targetRoot: string = vaultRoot): string {
  return path.resolve(path.join(getAppDataDir(), 'vaults', getVaultId(targetRoot)));
}

function getInboxRoot(): string {
  const envInbox = process.env.STRATUM_INBOX_DIR?.trim();
  if (envInbox) return path.resolve(envInbox);
  return path.resolve(path.join(getVaultDataDir(), 'inbox'));
}

function normalizeVaultCompareKey(p: string): string {
  const resolved = path.resolve(p);
  return process.platform === 'win32' ? resolved.toLowerCase() : resolved;
}

function recordRecentVault(targetRoot: string): RecentVaultEntry[] {
  const resolved = path.resolve(targetRoot);
  const key = normalizeVaultCompareKey(resolved);
  const cfg = loadAppConfig();
  const prev = Array.isArray(cfg.recentVaults) ? cfg.recentVaults : [];
  const filtered = prev.filter((item) => item && typeof item.path === 'string' && normalizeVaultCompareKey(item.path) !== key);
  const entry: RecentVaultEntry = {
    path: resolved,
    name: path.basename(resolved) || resolved,
    lastOpenedAt: new Date().toISOString(),
  };
  const next = [entry, ...filtered].slice(0, MAX_RECENT_VAULTS);
  saveAppConfig({ ...cfg, vaultRoot: resolved, recentVaults: next });
  return next;
}

function getAppConfigPath(): string {
  return path.join(getAppDataDir(), 'app-config.json');
}

function loadAppConfig(): AppConfig {
  try {
    const raw = fs.readFileSync(getAppConfigPath(), 'utf-8');
    const parsed = JSON.parse(raw) as unknown;
    return parsed && typeof parsed === 'object' ? (parsed as AppConfig) : {};
  } catch {
    return {};
  }
}

function saveAppConfig(cfg: AppConfig): void {
  try {
    const dir = getAppDataDir();
    fs.mkdirSync(dir, { recursive: true });
    const target = getAppConfigPath();
    const tmp = `${target}.tmp_stratum`;
    fs.writeFileSync(tmp, JSON.stringify(cfg, null, 2), 'utf-8');
    fs.renameSync(tmp, target);
  } catch (err) {
    console.error('Failed to save app-config.json:', err);
  }
}

function resolveInitialVaultRoot(): string {
  if (process.env.STRATUM_VAULT && process.env.STRATUM_VAULT.trim()) {
    return path.resolve(process.env.STRATUM_VAULT.trim());
  }
  const saved = loadAppConfig().vaultRoot;
  if (typeof saved === 'string' && saved.trim()) {
    const resolved = path.resolve(saved.trim());
    try {
      if (fs.statSync(resolved).isDirectory()) return resolved;
    } catch {
      // fall through to default
    }
  }
  return path.resolve(path.join(app.getPath('home'), 'stratum-vault'));
}

function getRuntimeFilePath(): string {
  return path.join(getAppDataDir(), 'runtime.json');
}

function writeRuntimeFile(backendPid: number | undefined): void {
  try {
    const dir = getAppDataDir();
    fs.mkdirSync(dir, { recursive: true });
    // Security: write ONLY the restricted agentToken to runtime.json; never expose UI master backendToken.
    const payload = {
      app: 'stratum',
      pid: process.pid,
      backend_pid: backendPid ?? null,
      base_url: backendBaseUrl,
      token: agentToken,
      token_scope: 'agent',
      vault_root: vaultRoot,
      started_at: new Date().toISOString(),
    };
    const target = getRuntimeFilePath();
    const tmp = `${target}.tmp_stratum`;
    fs.writeFileSync(tmp, JSON.stringify(payload, null, 2), { encoding: 'utf-8', mode: 0o600 });
    fs.renameSync(tmp, target);
    try {
      fs.chmodSync(target, 0o600);
    } catch {
      // chmod is best-effort on Windows
    }
  } catch (err) {
    console.error('Failed to write runtime.json:', err);
  }
}

function removeRuntimeFile(): void {
  try {
    const target = getRuntimeFilePath();
    if (fs.existsSync(target)) {
      fs.unlinkSync(target);
    }
  } catch {
    // ignore cleanup failure
  }
}

function isSensitiveRelPath(relPath: string): boolean {
  const segs = relPath.replace(/\\/g, '/').split('/');
  for (const seg of segs) {
    const low = seg.trim().toLowerCase();
    if (!low) continue;
    if (SENSITIVE_KEYWORDS.some((kw) => low.includes(kw))) return true;
    if (low === '.env' || low.startsWith('.env.') || SENSITIVE_EXTS.some((ext) => low.endsWith(ext))) {
      return true;
    }
  }
  return false;
}

function hasHiddenOrRestrictedSegment(relPath: string, allowSkipDirs = false): boolean {
  const segs = relPath.replace(/\\/g, '/').split('/');
  for (const seg of segs) {
    if (!seg || seg === '.') continue;
    if (seg.startsWith('.')) return true;
    if (!allowSkipDirs && SKIP_DIRS.has(seg)) return true;
  }
  return false;
}

function isWithinRealRoot(realRoot: string, realTarget: string): string | null {
  const rel = path.relative(realRoot, realTarget);
  if (!rel || rel.startsWith('..') || path.isAbsolute(rel)) return null;
  return rel.replace(/\\/g, '/');
}

function resolveSafeVaultFile(relPath: string): string | null {
  if (!relPath || typeof relPath !== 'string' || relPath.includes('\0')) return null;
  const cleaned = relPath.replace(/\\/g, '/').replace(/^\/+/, '').trim();
  if (!cleaned || hasHiddenOrRestrictedSegment(cleaned)) return null;
  try {
    const realRoot = fs.realpathSync(vaultRoot);
    const resolved = path.resolve(realRoot, cleaned);
    const realTarget = fs.realpathSync(resolved);
    const rel = isWithinRealRoot(realRoot, realTarget);
    if (!rel || hasHiddenOrRestrictedSegment(rel) || isSensitiveRelPath(rel)) return null;
    const st = fs.statSync(realTarget);
    return st.isFile() ? realTarget : null;
  } catch {
    return null;
  }
}

function resolveSafeVaultOrInboxFile(inputPath: string): string | null {
  const vaultMatch = resolveSafeVaultFile(inputPath);
  if (vaultMatch) return vaultMatch;
  if (!inputPath || typeof inputPath !== 'string' || inputPath.includes('\0')) return null;
  if (!path.isAbsolute(inputPath)) return null;
  try {
    const realInbox = fs.realpathSync(getInboxRoot());
    const realTarget = fs.realpathSync(path.resolve(inputPath));
    const rel = isWithinRealRoot(realInbox, realTarget);
    if (!rel || hasHiddenOrRestrictedSegment(rel, true) || isSensitiveRelPath(rel)) return null;
    const st = fs.statSync(realTarget);
    return st.isFile() ? realTarget : null;
  } catch {
    return null;
  }
}

function isTrustedIpcSender(ev: IpcMainInvokeEvent | IpcMainEvent): boolean {
  if (!mainWindow || mainWindow.isDestroyed()) return false;
  return ev.senderFrame === mainWindow.webContents.mainFrame;
}

function isSafeExternalHttpUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return false;
    const backendOrigin = new URL(backendBaseUrl).origin;
    if (parsed.origin === backendOrigin) return false;
    return true;
  } catch {
    return false;
  }
}

function isAllowedAppNavigation(url: string): boolean {
  if (IS_DEV) return url.startsWith('http://127.0.0.1:5173');
  return url.startsWith('app://stratum/');
}

function getWindowIconPath(): string | undefined {
  const candidates =
    process.platform === 'win32'
      ? [path.join(PROJECT_ROOT, 'assets', 'icon.ico'), path.join(PROJECT_ROOT, 'assets', 'icon.png')]
      : [path.join(PROJECT_ROOT, 'assets', 'icon.png'), path.join(PROJECT_ROOT, 'assets', 'icon.ico')];
  return candidates.find((p) => fs.existsSync(p));
}

function getDragIcon(): NativeImage {
  if (cachedDragIcon && !cachedDragIcon.isEmpty()) return cachedDragIcon;
  const iconPath = getWindowIconPath();
  try {
    if (iconPath) {
      const img = nativeImage.createFromPath(iconPath);
      if (!img.isEmpty()) {
        cachedDragIcon = img.resize({ width: 32, height: 32 });
        return cachedDragIcon;
      }
    }
  } catch {
    // fall through to embedded PNG
  }
  cachedDragIcon = nativeImage.createFromDataURL(FALLBACK_DRAG_ICON_DATA_URL);
  return cachedDragIcon;
}

interface WindowState {
  width: number;
  height: number;
  x?: number;
  y?: number;
  maximized?: boolean;
}

function getWindowStatePath(): string {
  return path.join(getAppDataDir(), 'window-state.json');
}

function loadWindowState(): WindowState {
  try {
    const raw = fs.readFileSync(getWindowStatePath(), 'utf-8');
    const parsed = JSON.parse(raw) as Partial<WindowState>;
    return {
      width: Math.max(960, Number(parsed.width) || 1440),
      height: Math.max(640, Number(parsed.height) || 900),
      x: typeof parsed.x === 'number' ? parsed.x : undefined,
      y: typeof parsed.y === 'number' ? parsed.y : undefined,
      maximized: Boolean(parsed.maximized),
    };
  } catch {
    return { width: 1440, height: 900 };
  }
}

function saveWindowState(win: BrowserWindow): void {
  try {
    const bounds = win.getBounds();
    const state: WindowState = {
      width: bounds.width,
      height: bounds.height,
      x: bounds.x,
      y: bounds.y,
      maximized: win.isMaximized(),
    };
    fs.mkdirSync(path.dirname(getWindowStatePath()), { recursive: true });
    fs.writeFileSync(getWindowStatePath(), JSON.stringify(state), 'utf-8');
  } catch {
    // ignore
  }
}

function findFreePort(preferred: number): Promise<number> {
  return new Promise((resolve) => {
    const tester = net.createServer();
    tester.once('error', () => {
      const any = net.createServer();
      any.listen(0, '127.0.0.1', () => {
        const addr = any.address();
        const p = typeof addr === 'object' && addr ? addr.port : preferred + 1;
        any.close(() => resolve(p));
      });
    });
    tester.listen(preferred, '127.0.0.1', () => {
      tester.close(() => resolve(preferred));
    });
  });
}

function computeFileSha256(filePath: string): Promise<string> {
  return new Promise((resolve, reject) => {
    const hash = crypto.createHash('sha256');
    const stream = fs.createReadStream(filePath);
    stream.on('data', (chunk) => hash.update(chunk));
    stream.on('error', reject);
    stream.on('end', () => resolve(hash.digest('hex')));
  });
}

function getBackendLogDir(): string {
  return path.join(getAppDataDir(), 'logs');
}

function getBackendLogPath(): string {
  return path.join(getBackendLogDir(), 'backend.log');
}

function rotateBackendLogIfNeeded(incomingBytes: number): void {
  const logPath = getBackendLogPath();
  if (!fs.existsSync(logPath)) return;
  const st = fs.statSync(logPath);
  if (st.size + incomingBytes <= BACKEND_LOG_MAX_BYTES) return;
  for (let i = BACKEND_LOG_MAX_FILES - 1; i >= 1; i -= 1) {
    const src = i === 1 ? logPath : `${logPath}.${i - 1}`;
    const dst = `${logPath}.${i}`;
    if (fs.existsSync(dst)) {
      try {
        fs.unlinkSync(dst);
      } catch {
        // ignore rotation unlink failure
      }
    }
    if (fs.existsSync(src)) {
      try {
        fs.renameSync(src, dst);
      } catch {
        // ignore rotation rename failure
      }
    }
  }
}

function appendBackendLog(stream: 'stdout' | 'stderr' | 'system', chunk: Buffer | string): void {
  try {
    const text = typeof chunk === 'string' ? chunk : chunk.toString('utf-8');
    if (!text) return;
    const logDir = getBackendLogDir();
    fs.mkdirSync(logDir, { recursive: true });
    const ts = new Date().toISOString();
    const lines = text.split(/\r?\n/);
    const formatted =
      lines
        .filter((line, idx) => idx < lines.length - 1 || line.length > 0)
        .map((line) => `[${ts}] [${stream}] ${line}\n`)
        .join('') || `[${ts}] [${stream}] ${text}\n`;
    rotateBackendLogIfNeeded(Buffer.byteLength(formatted, 'utf-8'));
    fs.appendFileSync(getBackendLogPath(), formatted, 'utf-8');
  } catch {
    // Logging must never crash the main process.
  }
}

function emitBackendStatus(status: BackendLifecycleStatus): void {
  lastBackendStatus = status;
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('stratum:backend-status', status);
  }
}

function clearCrashTimers(): void {
  if (crashResetTimer) {
    clearTimeout(crashResetTimer);
    crashResetTimer = null;
  }
  if (crashRetryTimer) {
    clearTimeout(crashRetryTimer);
    crashRetryTimer = null;
  }
}

function scheduleBackendCrashRecovery(code: number | null, signal: NodeJS.Signals | null): void {
  clearCrashTimers();
  const logPath = getBackendLogPath();
  if (crashRestartCount >= MAX_CRASH_RESTARTS) {
    const msg = t(
      '백엔드가 반복적으로 종료되었습니다. 진단 로그를 확인하거나 수동으로 재시작하세요.',
      'The local backend exited repeatedly. Check diagnostic logs or restart manually.',
    );
    appendBackendLog('system', `Crash recovery exhausted after ${crashRestartCount} attempts (code=${code}, signal=${signal})`);
    emitBackendStatus({
      state: 'crashed',
      attempt: crashRestartCount,
      maxAttempts: MAX_CRASH_RESTARTS,
      code,
      signal,
      logPath,
      message: msg,
    });
    return;
  }

  crashRestartCount += 1;
  const attempt = crashRestartCount;
  const delayMs = 1000 * Math.pow(2, attempt - 1);
  appendBackendLog('system', `Scheduling crash recovery attempt ${attempt}/${MAX_CRASH_RESTARTS} in ${delayMs}ms (code=${code}, signal=${signal})`);
  emitBackendStatus({
    state: 'restarting',
    attempt,
    maxAttempts: MAX_CRASH_RESTARTS,
    code,
    signal,
    logPath,
  });

  crashRetryTimer = setTimeout(() => {
    crashRetryTimer = null;
    if (isQuitting || isSwitchingVault || isManualRestarting) return;
    void startBackend()
      .then(() => {
        emitBackendStatus({
          state: 'ready',
          attempt,
          maxAttempts: MAX_CRASH_RESTARTS,
          logPath,
        });
      })
      .catch((err) => {
        appendBackendLog('system', `Crash recovery attempt ${attempt} failed: ${String(err)}`);
        scheduleBackendCrashRecovery(-1, null);
      });
  }, delayMs);
}

let backendReadyPromise: Promise<void> | null = null;

async function waitForBackend(url: string, timeoutMs = 20000): Promise<boolean> {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await fetch(`${url}/api/health`);
      if (res.ok) return true;
    } catch {
      // retry
    }
    const elapsed = Date.now() - start;
    await new Promise((r) => setTimeout(r, elapsed < 2000 ? 60 : 150));
  }
  return false;
}

async function spawnBackend(): Promise<{ ready: Promise<void> }> {
  removeRuntimeFile();
  const port = await findFreePort(18765);
  backendBaseUrl = `http://127.0.0.1:${port}`;
  backendToken = crypto.randomBytes(24).toString('hex');
  agentToken = crypto.randomBytes(24).toString('hex');

  const pythonCmd = resolvePythonCommand();
  const args = [
    ...pythonCmd.prefixArgs,
    '-m',
    'uvicorn',
    'server.main:app',
    '--host',
    '127.0.0.1',
    '--port',
    String(port),
  ];
  const proc = spawn(pythonCmd.command, args, {
    cwd: PROJECT_ROOT,
    env: {
      ...process.env,
      STRATUM_ALLOW_NO_AUTH: '0',
      STRATUM_TOKEN: backendToken,
      STRATUM_AGENT_TOKEN: agentToken,
      STRATUM_VAULT: vaultRoot,
      STRATUM_APP_DATA_DIR: getAppDataDir(),
      STRATUM_PACKAGED: IS_PACKAGED ? '1' : '0',
      STRATUM_PROJECT_ROOT: PROJECT_ROOT,
      STRATUM_PYTHON_EXE: pythonCmd.command,
      PYTHONUTF8: '1',
      PYTHONIOENCODING: 'utf-8',
    },
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
    detached: process.platform !== 'win32',
  });
  backendProc = proc;

  proc.stdout?.on('data', (d) => {
    process.stdout.write(`[backend] ${d}`);
    appendBackendLog('stdout', d);
  });
  proc.stderr?.on('data', (d) => {
    process.stderr.write(`[backend] ${d}`);
    appendBackendLog('stderr', d);
  });
  proc.on('exit', (code, signal) => {
    appendBackendLog('system', `Backend exited (pid=${proc.pid ?? 'unknown'}, code=${code}, signal=${signal})`);
    if (backendProc === proc) backendProc = null;
    if (!isQuitting && !isSwitchingVault && !isManualRestarting && (code !== 0 || Boolean(signal))) {
      console.error(`Backend exited unexpectedly with code ${code} signal ${signal}`);
      scheduleBackendCrashRecovery(code, signal);
    }
  });

  const url = backendBaseUrl;
  const ready = (async () => {
    const ok = await waitForBackend(url, 25000);
    if (!ok) {
      throw new Error(t(`Python 로컬 브릿지 서버(${url}) 응답 시간 초과`, `Python local bridge server (${url}) timed out`));
    }
    if (proc.pid) {
      writeRuntimeFile(proc.pid);
    }
    appendBackendLog('system', `Backend ready at ${url} (pid=${proc.pid ?? 'unknown'})`);
    if (crashResetTimer) clearTimeout(crashResetTimer);
    crashResetTimer = setTimeout(() => {
      crashRestartCount = 0;
      crashResetTimer = null;
    }, CRASH_RESET_HEALTHY_MS);
    if (lastBackendStatus.state !== 'ready') {
      emitBackendStatus({
        state: 'ready',
        attempt: crashRestartCount,
        maxAttempts: MAX_CRASH_RESTARTS,
        logPath: getBackendLogPath(),
      });
    }
  })();
  return { ready };
}

async function startBackend(): Promise<void> {
  const { ready } = await spawnBackend();
  backendReadyPromise = ready;
  await ready;
}

function registerAppProtocol(): void {
  let cachedRealDist: string | null = null;
  protocol.handle('app', (request) => {
    try {
      const parsed = new URL(request.url);
      if (parsed.hostname !== 'stratum') {
        return new Response('Forbidden', { status: 403 });
      }
      if (!cachedRealDist) {
        cachedRealDist = fs.realpathSync(DIST_ROOT);
      }
      const realDist = cachedRealDist;
      let relPath = decodeURIComponent(parsed.pathname || '/').replace(/^\/+/, '');
      if (!relPath) relPath = 'index.html';
      const candidate = path.resolve(realDist, relPath);
      const realTarget = fs.realpathSync(candidate);
      if (!isWithinRealRoot(realDist, realTarget)) {
        return new Response('Forbidden', { status: 403 });
      }
      return electronNet.fetch(pathToFileURL(realTarget).toString());
    } catch {
      return new Response('Not Found', { status: 404 });
    }
  });
}

function installCspHeaders(): void {
  session.defaultSession.webRequest.onHeadersReceived((details, callback) => {
    const url = details.url || '';
    const isAppUrl = url.startsWith('app://stratum/') || url.startsWith('http://127.0.0.1:5173');
    // Only inject the app CSP on frontend document/asset responses so backend /api/files/raw
    // headers (such as stricter SVG sandbox CSP) are never overwritten.
    if (!isAppUrl) {
      callback({ responseHeaders: details.responseHeaders });
      return;
    }
    const csp = IS_DEV
      ? `default-src 'self' http://127.0.0.1:5173; script-src 'self' 'unsafe-inline' http://127.0.0.1:5173; worker-src 'self' http://127.0.0.1:5173 blob:; style-src 'self' 'unsafe-inline' http://127.0.0.1:5173; img-src 'self' ${backendBaseUrl} http://127.0.0.1:5173 data: blob:; font-src 'self' http://127.0.0.1:5173 data:; connect-src 'self' ${backendBaseUrl} http://127.0.0.1:5173 ws://127.0.0.1:5173; frame-src 'self' ${backendBaseUrl} blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'`
      : `default-src 'self'; script-src 'self'; worker-src 'self' blob:; style-src 'self' 'unsafe-inline'; img-src 'self' ${backendBaseUrl} data: blob:; font-src 'self' data:; connect-src 'self' ${backendBaseUrl}; frame-src 'self' ${backendBaseUrl} blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'`;
    callback({
      responseHeaders: {
        ...details.responseHeaders,
        'Content-Security-Policy': [csp],
        'X-Content-Type-Options': ['nosniff'],
      },
    });
  });
}

function stopBackend(): void {
  clearCrashTimers();
  removeRuntimeFile();
  if (!backendProc || backendProc.killed) return;
  const pid = backendProc.pid;
  backendProc = null;
  if (!pid) return;
  if (process.platform === 'win32') {
    try {
      spawn('taskkill', ['/PID', String(pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' });
    } catch {
      // ignore
    }
  } else {
    try {
      process.kill(-pid, 'SIGTERM');
    } catch {
      try {
        process.kill(pid, 'SIGTERM');
      } catch {
        // ignore
      }
    }
  }
}

async function createWindow(): Promise<void> {
  const st = loadWindowState();
  mainWindow = new BrowserWindow({
    width: st.width,
    height: st.height,
    x: st.x,
    y: st.y,
    minWidth: 960,
    minHeight: 620,
    backgroundColor: '#1C1C1C',
    title: 'Stratum',
    icon: getWindowIconPath(),
    autoHideMenuBar: true,
    show: false,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      plugins: true, // Required for built-in Chromium PDF viewer in iframes
    },
  });

  if (st.maximized) mainWindow.maximize();

  mainWindow.once('ready-to-show', () => {
    mainWindow?.show();
  });

  mainWindow.on('close', () => {
    if (mainWindow) saveWindowState(mainWindow);
  });

  mainWindow.on('closed', () => {
    mainWindow = null;
  });

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (isSafeExternalHttpUrl(url)) {
      void shell.openExternal(url);
    }
    return { action: 'deny' };
  });

  mainWindow.webContents.on('will-navigate', (event, navUrl) => {
    if (!isAllowedAppNavigation(navUrl)) {
      event.preventDefault();
      if (isSafeExternalHttpUrl(navUrl)) {
        void shell.openExternal(navUrl);
      }
    }
  });

  mainWindow.webContents.on('will-attach-webview', (event) => {
    event.preventDefault();
  });

  if (IS_DEV) {
    await mainWindow.loadURL('http://127.0.0.1:5173');
  } else {
    await mainWindow.loadURL('app://stratum/index.html');
  }
}

ipcMain.handle('stratum:get-backend-config', async (ev) => {
  if (!isTrustedIpcSender(ev)) return null;
  if (backendReadyPromise) {
    await backendReadyPromise;
  }
  return {
    baseUrl: backendBaseUrl,
    token: backendToken,
    vaultRoot,
  };
});

async function switchVaultTo(
  nextRootRaw: string,
): Promise<{ ok: boolean; vaultRoot?: string; error?: string }> {
  const nextRoot = path.resolve(nextRootRaw);
  isSwitchingVault = true;
  try {
    fs.mkdirSync(nextRoot, { recursive: true });
    if (!fs.statSync(nextRoot).isDirectory()) {
      return { ok: false, error: t('유효한 폴더가 아닙니다.', 'Selected path is not a valid folder.') };
    }
    const prevRoot = vaultRoot;
    vaultRoot = nextRoot;
    recordRecentVault(nextRoot);
    crashRestartCount = 0;
    stopBackend();
    try {
      await startBackend();
    } catch (err) {
      vaultRoot = prevRoot;
      saveAppConfig({ ...loadAppConfig(), vaultRoot: prevRoot });
      await startBackend().catch(() => {});
      return { ok: false, error: t(`볼트 전환 실패: ${String(err)}`, `Failed to switch vault: ${String(err)}`) };
    }
    setTimeout(() => {
      if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.webContents.reload();
      }
    }, 150);
    return { ok: true, vaultRoot: nextRoot };
  } catch (err) {
    return { ok: false, error: t(`볼트 폴더 변경 실패: ${String(err)}`, `Failed to change vault folder: ${String(err)}`) };
  } finally {
    isSwitchingVault = false;
  }
}

ipcMain.handle('stratum:pick-vault-folder', async (ev) => {
  if (!isTrustedIpcSender(ev)) return { ok: false, error: t('허용되지 않은 호출 출처입니다.', 'Untrusted IPC sender.') };
  if (!mainWindow || mainWindow.isDestroyed()) return { ok: false, error: t('창을 찾을 수 없습니다.', 'Main window not found.') };
  const res = await dialog.showOpenDialog(mainWindow, {
    title: t('볼트(문서 폴더) 선택', 'Select Vault Folder'),
    defaultPath: fs.existsSync(vaultRoot) ? vaultRoot : app.getPath('home'),
    properties: ['openDirectory', 'createDirectory'],
  });
  if (res.canceled || res.filePaths.length === 0) {
    return { ok: false, canceled: true };
  }
  return switchVaultTo(res.filePaths[0]);
});

ipcMain.handle('stratum:list-recent-vaults', (ev) => {
  if (!isTrustedIpcSender(ev)) return { ok: false, current: vaultRoot, vaults: [] };
  const cfg = loadAppConfig();
  const raw = Array.isArray(cfg.recentVaults) ? cfg.recentVaults : [];
  const list = raw
    .filter((item) => item && typeof item.path === 'string' && item.path.trim())
    .map((item) => {
      const resolved = path.resolve(item.path);
      let exists = false;
      try {
        exists = fs.statSync(resolved).isDirectory();
      } catch {
        exists = false;
      }
      return {
        path: resolved,
        name: item.name || path.basename(resolved) || resolved,
        lastOpenedAt: item.lastOpenedAt || '',
        exists,
      };
    });
  const currentKey = normalizeVaultCompareKey(vaultRoot);
  if (!list.some((item) => normalizeVaultCompareKey(item.path) === currentKey)) {
    list.unshift({
      path: path.resolve(vaultRoot),
      name: path.basename(vaultRoot) || vaultRoot,
      lastOpenedAt: new Date().toISOString(),
      exists: fs.existsSync(vaultRoot),
    });
  }
  return { ok: true, current: path.resolve(vaultRoot), vaults: list };
});

ipcMain.handle('stratum:switch-vault', async (ev, targetPath: string) => {
  if (!isTrustedIpcSender(ev)) return { ok: false, error: t('허용되지 않은 호출 출처입니다.', 'Untrusted IPC sender.') };
  if (!targetPath || typeof targetPath !== 'string' || targetPath.includes('\0')) {
    return { ok: false, error: t('유효한 볼트 경로가 아닙니다.', 'Invalid vault path.') };
  }
  const resolved = path.resolve(targetPath.trim());
  try {
    if (!fs.statSync(resolved).isDirectory()) {
      return { ok: false, error: t('유효한 폴더가 아닙니다.', 'Selected path is not a valid folder.') };
    }
  } catch {
    return { ok: false, error: t('볼트 폴더를 찾을 수 없습니다.', 'Vault folder does not exist.') };
  }
  if (normalizeVaultCompareKey(resolved) === normalizeVaultCompareKey(vaultRoot)) {
    return { ok: true, vaultRoot: resolved };
  }
  return switchVaultTo(resolved);
});

ipcMain.handle('stratum:get-backend-status', (ev) => {
  if (!isTrustedIpcSender(ev)) return null;
  return { ...lastBackendStatus, logPath: getBackendLogPath() };
});

ipcMain.handle('stratum:restart-backend', async (ev) => {
  if (!isTrustedIpcSender(ev)) return { ok: false, error: t('허용되지 않은 호출 출처입니다.', 'Untrusted IPC sender.') };
  const logPath = getBackendLogPath();
  isManualRestarting = true;
  crashRestartCount = 0;
  try {
    stopBackend();
    emitBackendStatus({ state: 'restarting', attempt: 0, maxAttempts: MAX_CRASH_RESTARTS, logPath });
    await startBackend();
    emitBackendStatus({ state: 'ready', attempt: 0, maxAttempts: MAX_CRASH_RESTARTS, logPath });
    return { ok: true };
  } catch (err) {
    const msg = String(err);
    appendBackendLog('system', `Manual backend restart failed: ${msg}`);
    emitBackendStatus({ state: 'crashed', attempt: 0, maxAttempts: MAX_CRASH_RESTARTS, logPath, message: msg });
    return { ok: false, error: msg };
  } finally {
    isManualRestarting = false;
  }
});

ipcMain.handle('stratum:open-backend-logs', async (ev) => {
  if (!isTrustedIpcSender(ev)) return { ok: false, error: t('허용되지 않은 호출 출처입니다.', 'Untrusted IPC sender.') };
  try {
    const logDir = getBackendLogDir();
    const logPath = getBackendLogPath();
    fs.mkdirSync(logDir, { recursive: true });
    if (fs.existsSync(logPath)) {
      shell.showItemInFolder(logPath);
    } else {
      const errMsg = await shell.openPath(logDir);
      if (errMsg) return { ok: false, error: errMsg };
    }
    return { ok: true, logPath };
  } catch (err) {
    return { ok: false, error: String(err) };
  }
});

ipcMain.handle('stratum:set-locale', (ev, nextLocale: string) => {
  if (!isTrustedIpcSender(ev)) return { ok: false };
  const norm: 'ko' | 'en' = nextLocale === 'ko' ? 'ko' : 'en';
  currentLocale = norm;
  saveAppConfig({ ...loadAppConfig(), locale: norm });
  return { ok: true, locale: norm };
});

ipcMain.handle('stratum:open-vault-folder', async (ev) => {
  if (!isTrustedIpcSender(ev)) return { ok: false, error: t('허용되지 않은 호출 출처입니다.', 'Untrusted IPC sender.') };
  try {
    fs.mkdirSync(vaultRoot, { recursive: true });
    const errMsg = await shell.openPath(vaultRoot);
    if (errMsg) return { ok: false, error: errMsg };
    return { ok: true };
  } catch (err) {
    return { ok: false, error: String(err) };
  }
});

ipcMain.handle('stratum:trash-file', async (ev, relPath: string) => {
  if (!isTrustedIpcSender(ev)) return { ok: false, error: t('허용되지 않은 호출 출처입니다.', 'Untrusted IPC sender.') };
  const absPath = resolveSafeVaultFile(relPath);
  if (!absPath) return { ok: false, error: t('허용되지 않았거나 존재하지 않는 파일입니다.', 'File not found or not allowed.') };
  try {
    await shell.trashItem(absPath);
    return { ok: true };
  } catch (err) {
    return { ok: false, error: t(`휴지통 이동 실패: ${String(err)}`, `Failed to move file to trash: ${String(err)}`) };
  }
});

ipcMain.handle('stratum:open-external', async (ev, url: string) => {
  if (!isTrustedIpcSender(ev)) return;
  if (typeof url === 'string' && isSafeExternalHttpUrl(url)) {
    await shell.openExternal(url);
  }
});

ipcMain.handle('stratum:show-in-folder', (ev, relOrInboxPath: string) => {
  if (!isTrustedIpcSender(ev)) return { ok: false, error: t('허용되지 않은 호출 출처입니다.', 'Untrusted IPC sender.') };
  const absPath = resolveSafeVaultOrInboxFile(relOrInboxPath);
  if (!absPath) return { ok: false, error: t('허용되지 않았거나 존재하지 않는 파일입니다.', 'File not found or not allowed.') };
  shell.showItemInFolder(absPath);
  return { ok: true };
});

ipcMain.handle('stratum:open-with-default-app', async (ev, relOrInboxPath: string) => {
  if (!isTrustedIpcSender(ev)) return { ok: false, error: t('허용되지 않은 호출 출처입니다.', 'Untrusted IPC sender.') };
  const absPath = resolveSafeVaultOrInboxFile(relOrInboxPath);
  if (!absPath) return { ok: false, error: t('허용되지 않았거나 존재하지 않는 파일입니다.', 'File not found or not allowed.') };
  const ext = path.extname(absPath).toLowerCase();
  if (!SAFE_OPEN_EXTENSIONS.has(ext)) {
    return {
      ok: false,
      error: t(
        `보안상 기본 앱으로 열 수 없는 파일 형식입니다: ${ext || '(확장자 없음)'}`,
        `File type cannot be opened with the default app for security reasons: ${ext || '(no extension)'}`,
      ),
    };
  }
  const errMsg = await shell.openPath(absPath);
  if (errMsg) return { ok: false, error: errMsg };
  return { ok: true };
});

ipcMain.handle('stratum:pick-inbox-file', async (ev, rawReq: unknown) => {
  if (!isTrustedIpcSender(ev)) return { ok: false, error: t('허용되지 않은 호출 출처입니다.', 'Untrusted IPC sender.') };
  if (!mainWindow || mainWindow.isDestroyed()) return { ok: false, error: t('창을 찾을 수 없습니다.', 'Main window not found.') };

  const reqObj =
    rawReq && typeof rawReq === 'object'
      ? (rawReq as { pluginId?: unknown; subdir?: unknown; extensions?: unknown; title?: unknown })
      : { pluginId: typeof rawReq === 'string' ? rawReq : 'general' };

  const rawPluginId = typeof reqObj.pluginId === 'string' ? reqObj.pluginId.trim().toLowerCase() : 'general';
  const rawSubdir = typeof reqObj.subdir === 'string' ? reqObj.subdir.trim().toLowerCase() : rawPluginId;
  const sanitizedSubdir = rawSubdir.replace(/[^a-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '');
  const subdir = SUBDIR_SAFE_RE.test(sanitizedSubdir) ? sanitizedSubdir : 'general';

  const requestedExts = Array.isArray(reqObj.extensions)
    ? reqObj.extensions
        .filter((item): item is string => typeof item === 'string')
        .map((item) => item.trim().toLowerCase().replace(/^\./, ''))
        .filter((item) => SAFE_INBOX_PICKER_EXTS.has(item))
    : [];
  const allowedExts = requestedExts.length > 0 ? Array.from(new Set(requestedExts)) : Array.from(SAFE_INBOX_PICKER_EXTS);
  const dialogTitle =
    typeof reqObj.title === 'string' && reqObj.title.trim()
      ? reqObj.title.trim().slice(0, 80)
      : t('인박스 파일 선택', 'Select Inbox File');

  const res = await dialog.showOpenDialog(mainWindow, {
    title: dialogTitle,
    properties: ['openFile'],
    filters: [{ name: 'Supported Documents', extensions: allowedExts }],
  });
  if (res.canceled || res.filePaths.length === 0) {
    return { ok: false, canceled: true };
  }
  try {
    const srcReal = fs.realpathSync(res.filePaths[0]);
    const st = fs.statSync(srcReal);
    if (!st.isFile()) return { ok: false, error: t('일반 파일만 선택할 수 있습니다.', 'Only regular files can be selected.') };
    if (st.size > MAX_PICKED_FILE_BYTES) return { ok: false, error: t('파일 크기가 50MB를 초과합니다.', 'File size exceeds 50 MB limit.') };
    const ext = path.extname(srcReal).toLowerCase().replace(/^\./, '');
    if (!allowedExts.includes(ext)) return { ok: false, error: t(`지원하지 않는 확장자입니다: .${ext}`, `Unsupported file extension: .${ext}`) };
    const baseName = path.basename(srcReal);
    if (isSensitiveRelPath(baseName)) return { ok: false, error: t('민감 파일은 투입할 수 없습니다.', 'Sensitive files cannot be submitted.') };

    const targetDir = path.join(getInboxRoot(), subdir);
    fs.mkdirSync(targetDir, { recursive: true });
    const realTargetDir = fs.realpathSync(targetDir);
    let dest = path.resolve(realTargetDir, baseName);
    if (fs.existsSync(dest)) {
      const stem = path.basename(baseName, path.extname(baseName));
      const hash = (await computeFileSha256(srcReal)).slice(0, 8);
      dest = path.resolve(realTargetDir, `${stem}_${hash}${path.extname(baseName)}`);
    }
    if (!isWithinRealRoot(realTargetDir, dest)) {
      return { ok: false, error: t('대상 경로가 유효하지 않습니다.', 'Invalid target path.') };
    }
    await fs.promises.copyFile(srcReal, dest);
    return { ok: true, inboxPath: dest, filename: path.basename(dest) };
  } catch (err) {
    return { ok: false, error: t(`파일 스테이징 실패: ${String(err)}`, `Failed to stage file: ${String(err)}`) };
  }
});

ipcMain.on('stratum:start-file-drag', (ev, relPath: string) => {
  if (!isTrustedIpcSender(ev)) return;
  const absPath = resolveSafeVaultFile(relPath);
  if (!absPath) return;
  try {
    ev.sender.startDrag({
      file: absPath,
      icon: getDragIcon(),
    });
  } catch (err) {
    console.error('Native startDrag failed:', err);
  }
});

app.whenReady().then(async () => {
  try {
    recordRecentVault(vaultRoot);
    if (!IS_DEV) {
      registerAppProtocol();
    }
    const { ready } = await spawnBackend();
    backendReadyPromise = ready;
    installCspHeaders();
    await Promise.all([createWindow(), backendReadyPromise]);
  } catch (err) {
    dialog.showErrorBox(t('Stratum 시작 오류', 'Stratum Startup Error'), String(err));
    stopBackend();
    app.quit();
  }

  app.on('activate', async () => {
    if (activatingWindow || BrowserWindow.getAllWindows().length > 0) return;
    activatingWindow = true;
    try {
      if (!backendProc) {
        await startBackend();
      }
      await createWindow();
    } catch (err) {
      dialog.showErrorBox(t('Stratum 시작 오류', 'Stratum Startup Error'), String(err));
    } finally {
      activatingWindow = false;
    }
  });
});

app.on('before-quit', () => {
  isQuitting = true;
  stopBackend();
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    isQuitting = true;
    stopBackend();
    app.quit();
  }
});
