import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const PROJECT_ROOT = path.resolve(__dirname, '..');

export function probePython(command, prefixArgs = []) {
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

export function resolvePythonCommand(options = {}) {
  const {
    env = process.env,
    platform = process.platform,
    projectRoot = PROJECT_ROOT,
    existsSync = fs.existsSync,
    probe = probePython,
  } = options;

  const envPy = env.STRATUM_PYTHON?.trim();
  if (envPy) {
    return { command: envPy, prefixArgs: [] };
  }

  const winVenv = path.join(projectRoot, '.venv', 'Scripts', 'python.exe');
  if (existsSync(winVenv)) {
    return { command: winVenv, prefixArgs: [] };
  }

  const posixVenv = path.join(projectRoot, '.venv', 'bin', 'python');
  if (existsSync(posixVenv)) {
    return { command: posixVenv, prefixArgs: [] };
  }

  const candidates =
    platform === 'win32'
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
    if (probe(candidate.command, candidate.prefixArgs)) {
      return candidate;
    }
  }

  return null;
}

const isMain = Boolean(process.argv[1]) && path.resolve(process.argv[1]) === __filename;
if (isMain) {
  const resolved = resolvePythonCommand();
  if (!resolved) {
    console.error(
      'Python 3.11+ was not found. Create a .venv via setup.bat / ./setup.sh or set STRATUM_PYTHON to a valid Python 3.11+ executable.',
    );
    process.exit(1);
  }
  const args = [...resolved.prefixArgs, ...process.argv.slice(2)];
  const result = spawnSync(resolved.command, args, {
    stdio: 'inherit',
    cwd: PROJECT_ROOT,
    env: process.env,
  });

  if (result.error) {
    console.error(
      `Failed to run Python executable "${resolved.command}". Set STRATUM_PYTHON or create a .venv virtual environment.`,
      result.error.message,
    );
    process.exit(1);
  }

  process.exit(result.status ?? 1);
}
