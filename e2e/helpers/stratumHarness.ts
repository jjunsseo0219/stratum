import { ChildProcess, spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');

export interface BackendInstance {
  url: string;
  port: number;
  vaultDir: string;
  appDataDir: string;
  stop: () => Promise<void>;
}

export interface PreviewServerInstance {
  url: string;
  port: number;
  stop: () => Promise<void>;
}

export async function getFreePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const addr = server.address();
      const port = typeof addr === 'object' && addr ? addr.port : 0;
      server.close(() => {
        if (port > 0) resolve(port);
        else reject(new Error('Failed to allocate a free localhost port'));
      });
    });
  });
}

export function createTempDir(prefix: string): string {
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

export async function removeDirSafe(dir: string): Promise<void> {
  try {
    await fs.promises.rm(dir, { recursive: true, force: true });
  } catch {
    // Best-effort cleanup on Windows where watchers may release handles slightly late.
  }
}

export async function killProcessTree(proc: ChildProcess | null): Promise<void> {
  if (!proc || proc.exitCode !== null) return;
  const pid = proc.pid;
  if (!pid) return;
  await new Promise<void>((resolve) => {
    let settled = false;
    const finish = () => {
      if (!settled) {
        settled = true;
        resolve();
      }
    };
    proc.once('exit', finish);
    if (process.platform === 'win32') {
      const killer = spawn('taskkill', ['/PID', String(pid), '/T', '/F'], {
        stdio: 'ignore',
        windowsHide: true,
      });
      killer.once('exit', () => setTimeout(finish, 150));
      killer.once('error', finish);
    } else {
      try {
        process.kill(-pid, 'SIGTERM');
      } catch {
        try {
          proc.kill('SIGTERM');
        } catch {
          finish();
        }
      }
      setTimeout(() => {
        try {
          process.kill(-pid, 'SIGKILL');
        } catch {
          // already exited
        }
        finish();
      }, 2000);
    }
    setTimeout(finish, 4000);
  });
}

async function waitForHttpOk(url: string, timeoutMs = 30_000): Promise<void> {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await fetch(url);
      if (res.ok) return;
    } catch {
      // retry until ready
    }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Timed out waiting for ${url}`);
}

function resolveBackendPythonLaunch(): { command: string; args: string[] } {
  const venvWin = path.join(REPO_ROOT, '.venv', 'Scripts', 'python.exe');
  const venvPosix = path.join(REPO_ROOT, '.venv', 'bin', 'python');
  if (fs.existsSync(venvWin)) {
    return { command: venvWin, args: [] };
  }
  if (fs.existsSync(venvPosix)) {
    return { command: venvPosix, args: [] };
  }
  const uvProbe = spawnSync('uv', ['--version'], { stdio: 'ignore', windowsHide: true });
  if (!uvProbe.error && uvProbe.status === 0) {
    return {
      command: 'uv',
      args: ['run', '--no-project', '--python', '3.11', '--with-requirements', 'requirements.txt', 'python'],
    };
  }
  return { command: process.execPath, args: [path.join(REPO_ROOT, 'scripts', 'run-python.mjs')] };
}

export async function startBackendInstance(opts: {
  vaultDir: string;
  appDataDir: string;
  allowedOrigin: string;
  lang?: 'ko' | 'en';
}): Promise<BackendInstance> {
  const port = await getFreePort();
  const url = `http://127.0.0.1:${port}`;
  const py = resolveBackendPythonLaunch();
  const proc = spawn(
    py.command,
    [...py.args, '-m', 'uvicorn', 'server.main:app', '--host', '127.0.0.1', '--port', String(port)],
    {
      cwd: REPO_ROOT,
      env: {
        ...process.env,
        STRATUM_DISABLE_DOTENV: '1',
        STRATUM_DISABLE_LEGACY_MIGRATION: '1',
        STRATUM_ALLOW_NO_AUTH: '1',
        STRATUM_TOKEN: '',
        STRATUM_AGENT_TOKEN: '',
        STRATUM_ALLOWED_ORIGINS: opts.allowedOrigin,
        STRATUM_VAULT: opts.vaultDir,
        STRATUM_APP_DATA_DIR: opts.appDataDir,
        STRATUM_LANG: opts.lang ?? 'en',
        STRATUM_WATCHER_MODE: 'polling',
        PYTHONUTF8: '1',
        PYTHONIOENCODING: 'utf-8',
      },
      stdio: ['ignore', 'pipe', 'pipe'],
      windowsHide: true,
      detached: process.platform !== 'win32',
    }
  );

  let stderrTail = '';
  proc.stderr?.on('data', (chunk) => {
    stderrTail = (stderrTail + chunk.toString('utf-8')).slice(-2000);
  });

  try {
    await waitForHttpOk(`${url}/api/health`, 35_000);
  } catch (err) {
    await killProcessTree(proc);
    throw new Error(`Backend failed to start: ${String(err)}\n${stderrTail}`);
  }

  return {
    url,
    port,
    vaultDir: opts.vaultDir,
    appDataDir: opts.appDataDir,
    stop: async () => {
      await killProcessTree(proc);
    },
  };
}

export async function startPreviewServer(): Promise<PreviewServerInstance> {
  const port = await getFreePort();
  const url = `http://127.0.0.1:${port}`;
  const viteBin = path.join(REPO_ROOT, 'node_modules', 'vite', 'bin', 'vite.js');
  const proc = spawn(
    process.execPath,
    [viteBin, 'preview', '--host', '127.0.0.1', '--port', String(port), '--strictPort'],
    {
      cwd: REPO_ROOT,
      stdio: ['ignore', 'pipe', 'pipe'],
      windowsHide: true,
      detached: process.platform !== 'win32',
    }
  );

  let stderrTail = '';
  proc.stderr?.on('data', (chunk) => {
    stderrTail = (stderrTail + chunk.toString('utf-8')).slice(-2000);
  });

  try {
    await waitForHttpOk(url, 20_000);
  } catch (err) {
    await killProcessTree(proc);
    throw new Error(`Vite preview failed to start: ${String(err)}\n${stderrTail}`);
  }

  return {
    url,
    port,
    stop: async () => {
      await killProcessTree(proc);
    },
  };
}
