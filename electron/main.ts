import { app, BrowserWindow, dialog, ipcMain, nativeImage, NativeImage, shell } from 'electron';
import { ChildProcess, spawn } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import net from 'node:net';
import path from 'node:path';

const PROJECT_ROOT = path.resolve(__dirname, '..');
const IS_DEV = process.env.STRATUM_DEV === '1';
const PYTHON_EXE =
  process.env.STRATUM_PYTHON ||
  (fs.existsSync(path.join(PROJECT_ROOT, '.venv', 'Scripts', 'python.exe'))
    ? path.join(PROJECT_ROOT, '.venv', 'Scripts', 'python.exe')
    : fs.existsSync(path.join(PROJECT_ROOT, '.venv', 'bin', 'python'))
      ? path.join(PROJECT_ROOT, '.venv', 'bin', 'python')
      : process.platform === 'win32'
        ? 'python'
        : 'python3');
const VAULT_ROOT = path.resolve(process.env.STRATUM_VAULT || path.join(app.getPath('home'), 'stratum-vault'));
const INBOX_ROOT = path.resolve(process.env.STRATUM_INBOX_DIR || path.join(getAppDataDir(), 'inbox'));
const SENSITIVE_KEYWORDS = ['2fa', '비밀번호', 'password', 'secret', 'credential', '백업_코드'];

// 16x16 Stratum Terra Amber fallback PNG so Windows webContents.startDrag never fails with an empty icon.
const FALLBACK_DRAG_ICON_DATA_URL =
  'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAYAAAAf8/9hAAAC9ElEQVR4nE1TS28bVRg93713MnX9jN04RW3SSFiiEEokQEVigaAglUdAYsGOHaz6o1qJXZdIICQoAolFQU2FBDQvEMQJDq1jx494Ys/cx4e+yaazu/rOOffOOecjAApA+OTG2qXeSfq+d6EeABCD8NTHBBag1mrQLJS+ufvTxoFwSYY3Xn3+vVGS3kmtXwQYRJSz1dkYHBgiyswijThS3Vop/uz7B9tfkdy82xluTlNXAbPTSlFkCJoI1jnRQxQZeGZYx/AhMECmEEeTpYXzq+Zxb/ZhZkMlhOBiow0hwKYO0AqtpSZAhL8PnsC6AG0MlCakLrjM+dJgYj8y1mf1wIEVEU0zj4v1Il5/aQVvv3YV11ev5AIP/mjj3i9buP97G08GCQQrHOt93bAiTyBKrcWt9Wv49OO38MzFpviKaZLkHtx840XcfHMNnf3/cPvud7hzbxtxPEfM7E3wnsABSikUsx5OHv0Ie7iIYnMZ52oLucD+zg4O/9pFv9OG659Aaw3m3FYyAshtAePbnVMszie4NNyF2vsTlfkG9jt9HB91US4VkJgyfhvMwDwFs5ZHQoVwFo/1jPVnDZ6rMqL4PDgqoNPtI7DDSusKqo0GSn6KtUqaJyJhyBuMvMAHaQ3ji4dDdI8naDUi1KpFVGsldBOLjV/3MBon6M+An490Hm3IRQJMCMxyyDzjWo1wuUAYTyx642PQvwMcjaYozhksVgu4UAK60wztYcBcJCUjNsysRURKtnk0A2fAUjVCvRiBNKFRLmB06rCxN8HByOJxqgFE8gvsvdcGhAEzE3HgR0PC9jCgPjfDSilFq6ZxOM7wzzhgaBVOhQgFwUpxZC/o3eutyzud8WYys2VFcNIcz4ALATGJTYAjLeXJt47FcoYpnjPJSvPCar4tL19dXh9MZrfTzC/IVMAyOKNLxLlveVqyaHGke/VK/PnDrYMv86UT7DuvvLDcG518YNnXz1YPZ1fmRclVWM4RqcH8QvnrH+5vtYX7P9+nj78IS+cNAAAAAElFTkSuQmCC';

let mainWindow: BrowserWindow | null = null;
let backendProc: ChildProcess | null = null;
let backendBaseUrl = 'http://127.0.0.1:18765';
let backendToken = '';
let cachedDragIcon: NativeImage | null = null;
let isQuitting = false;

function getAppDataDir(): string {
  if (process.env.STRATUM_APP_DATA_DIR) {
    return path.resolve(process.env.STRATUM_APP_DATA_DIR);
  }
  const base = process.env.LOCALAPPDATA || app.getPath('userData');
  return path.resolve(path.join(base, 'stratum'));
}

function getRuntimeFilePath(): string {
  return path.join(getAppDataDir(), 'runtime.json');
}

function writeRuntimeFile(backendPid: number | undefined): void {
  try {
    const dir = getAppDataDir();
    fs.mkdirSync(dir, { recursive: true });
    const payload = {
      app: 'stratum',
      pid: process.pid,
      backend_pid: backendPid ?? null,
      base_url: backendBaseUrl,
      token: backendToken,
      vault_root: VAULT_ROOT,
      started_at: new Date().toISOString(),
    };
    const target = getRuntimeFilePath();
    const tmp = `${target}.tmp_stratum`;
    fs.writeFileSync(tmp, JSON.stringify(payload, null, 2), 'utf-8');
    fs.renameSync(tmp, target);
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

function resolveSafeVaultFile(relPath: string): string | null {
  if (!relPath || typeof relPath !== 'string' || relPath.includes('\0')) return null;
  const cleaned = relPath.replace(/\\/g, '/').replace(/^\/+/, '').trim();
  if (!cleaned) return null;
  const resolved = path.resolve(VAULT_ROOT, cleaned);
  const rel = path.relative(VAULT_ROOT, resolved);
  if (!rel || rel.startsWith('..') || path.isAbsolute(rel)) return null;
  const lowName = path.basename(resolved).toLowerCase();
  if (SENSITIVE_KEYWORDS.some((kw) => lowName.includes(kw))) return null;
  try {
    const st = fs.statSync(resolved);
    if (!st.isFile()) return null;
    return resolved;
  } catch {
    return null;
  }
}

function resolveSafeVaultOrInboxFile(inputPath: string): string | null {
  const vaultMatch = resolveSafeVaultFile(inputPath);
  if (vaultMatch) return vaultMatch;
  if (!inputPath || typeof inputPath !== 'string' || inputPath.includes('\0')) return null;
  if (!path.isAbsolute(inputPath)) return null;
  const resolved = path.resolve(inputPath);
  const rel = path.relative(INBOX_ROOT, resolved);
  if (!rel || rel.startsWith('..') || path.isAbsolute(rel)) return null;
  const lowName = path.basename(resolved).toLowerCase();
  if (SENSITIVE_KEYWORDS.some((kw) => lowName.includes(kw))) return null;
  try {
    const st = fs.statSync(resolved);
    return st.isFile() ? resolved : null;
  } catch {
    return null;
  }
}

function getDragIcon(): NativeImage {
  if (cachedDragIcon && !cachedDragIcon.isEmpty()) return cachedDragIcon;
  const iconPath = path.join(PROJECT_ROOT, 'assets', 'icon.ico');
  try {
    if (fs.existsSync(iconPath)) {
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

async function waitForBackend(url: string, timeoutMs = 20000): Promise<boolean> {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await fetch(`${url}/api/health`);
      if (res.ok) return true;
    } catch {
      // retry
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  return false;
}

async function startBackend(): Promise<void> {
  const port = await findFreePort(18765);
  backendBaseUrl = `http://127.0.0.1:${port}`;
  backendToken = crypto.randomBytes(24).toString('hex');

  const args = ['-m', 'uvicorn', 'server.main:app', '--host', '127.0.0.1', '--port', String(port)];
  backendProc = spawn(PYTHON_EXE, args, {
    cwd: PROJECT_ROOT,
    env: {
      ...process.env,
      STRATUM_TOKEN: backendToken,
      STRATUM_VAULT: VAULT_ROOT,
      STRATUM_APP_DATA_DIR: getAppDataDir(),
      PYTHONUTF8: '1',
      PYTHONIOENCODING: 'utf-8',
    },
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
  });

  backendProc.stdout?.on('data', (d) => process.stdout.write(`[backend] ${d}`));
  backendProc.stderr?.on('data', (d) => process.stderr.write(`[backend] ${d}`));
  backendProc.on('exit', (code) => {
    backendProc = null;
    if (!isQuitting && code !== 0) {
      console.error(`Backend exited unexpectedly with code ${code}`);
    }
  });

  const ok = await waitForBackend(backendBaseUrl, 25000);
  if (!ok) {
    throw new Error(`Python 로컬 브릿지 서버(${backendBaseUrl}) 응답 시간 초과`);
  }
  writeRuntimeFile(backendProc.pid);
}

function stopBackend(): void {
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
      process.kill(pid, 'SIGTERM');
    } catch {
      // ignore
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
    icon: path.join(PROJECT_ROOT, 'assets', 'icon.ico'),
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
    if (/^https?:\/\//i.test(url) && !url.startsWith(backendBaseUrl)) {
      void shell.openExternal(url);
      return { action: 'deny' };
    }
    return { action: 'allow' };
  });

  if (IS_DEV) {
    await mainWindow.loadURL('http://127.0.0.1:5173');
  } else {
    await mainWindow.loadFile(path.join(PROJECT_ROOT, 'dist', 'index.html'));
  }
}

ipcMain.handle('stratum:get-backend-config', () => ({
  baseUrl: backendBaseUrl,
  token: backendToken,
  vaultRoot: VAULT_ROOT,
}));

ipcMain.handle('stratum:open-external', async (_ev, url: string) => {
  if (/^https?:\/\//i.test(url)) {
    await shell.openExternal(url);
  }
});

ipcMain.handle('stratum:show-in-folder', (_ev, relOrInboxPath: string) => {
  const absPath = resolveSafeVaultOrInboxFile(relOrInboxPath);
  if (!absPath) return { ok: false, error: '허용되지 않았거나 존재하지 않는 파일입니다.' };
  shell.showItemInFolder(absPath);
  return { ok: true };
});

ipcMain.handle('stratum:open-with-default-app', async (_ev, relOrInboxPath: string) => {
  const absPath = resolveSafeVaultOrInboxFile(relOrInboxPath);
  if (!absPath) return { ok: false, error: '허용되지 않았거나 존재하지 않는 파일입니다.' };
  const errMsg = await shell.openPath(absPath);
  if (errMsg) return { ok: false, error: errMsg };
  return { ok: true };
});

ipcMain.on('stratum:start-file-drag', (ev, relPath: string) => {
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
    await startBackend();
    await createWindow();
  } catch (err) {
    dialog.showErrorBox('Stratum 시작 오류', String(err));
    stopBackend();
    app.quit();
  }

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      void createWindow();
    }
  });
});

app.on('before-quit', () => {
  isQuitting = true;
  stopBackend();
});

app.on('window-all-closed', () => {
  isQuitting = true;
  stopBackend();
  if (process.platform !== 'darwin') app.quit();
});
