import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const PROJECT_ROOT = path.resolve(__dirname, '..');

function resolvePython(): string {
  const envPy = process.env.STRATUM_PYTHON?.trim();
  if (envPy) {
    return envPy;
  }
  const winVenv = path.join(PROJECT_ROOT, '.venv', 'Scripts', 'python.exe');
  if (fs.existsSync(winVenv)) {
    return winVenv;
  }
  const posixVenv = path.join(PROJECT_ROOT, '.venv', 'bin', 'python');
  if (fs.existsSync(posixVenv)) {
    return posixVenv;
  }
  return process.platform === 'win32' ? 'python' : 'python3';
}

const pythonExe = resolvePython();
const args = process.argv.slice(2);
const result = spawnSync(pythonExe, args, {
  stdio: 'inherit',
  cwd: PROJECT_ROOT,
  env: process.env,
});

if (result.error) {
  console.error(
    `Failed to run Python executable "${pythonExe}". Set STRATUM_PYTHON or create a .venv virtual environment.`,
    result.error.message,
  );
  process.exit(1);
}

process.exit(result.status ?? 1);
