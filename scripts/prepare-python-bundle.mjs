#!/usr/bin/env node
/**
 * Prepare a standalone Python 3.12 runtime bundle (`bundled-python/`) using
 * Astral's python-build-standalone releases for offline electron-builder packaging.
 *
 * Usage:
 *   node scripts/prepare-python-bundle.mjs [--target win32-x64|darwin-arm64|darwin-x64|linux-x64]
 *                                          [--out-dir bundled-python]
 *                                          [--requirements requirements.txt]
 *                                          [--archive <local-tar-gz>]
 *                                          [--dry-run]
 */

import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

export const PBS_RELEASE_TAG = '20250212';
export const PBS_PYTHON_VERSION = '3.12.9';

const TARGET_ASSETS = {
  'win32-x64': {
    filename: `cpython-${PBS_PYTHON_VERSION}+${PBS_RELEASE_TAG}-x86_64-pc-windows-msvc-install_only_stripped.tar.gz`,
    pythonRelPath: path.join('python', 'python.exe'),
  },
  'darwin-arm64': {
    filename: `cpython-${PBS_PYTHON_VERSION}+${PBS_RELEASE_TAG}-aarch64-apple-darwin-install_only_stripped.tar.gz`,
    pythonRelPath: path.join('python', 'bin', 'python3'),
  },
  'darwin-x64': {
    filename: `cpython-${PBS_PYTHON_VERSION}+${PBS_RELEASE_TAG}-x86_64-apple-darwin-install_only_stripped.tar.gz`,
    pythonRelPath: path.join('python', 'bin', 'python3'),
  },
  'linux-x64': {
    filename: `cpython-${PBS_PYTHON_VERSION}+${PBS_RELEASE_TAG}-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz`,
    pythonRelPath: path.join('python', 'bin', 'python3'),
  },
};

export function resolveTargetKey(platform = process.platform, arch = process.arch) {
  const key = `${platform}-${arch}`;
  if (!(key in TARGET_ASSETS)) {
    const supported = Object.keys(TARGET_ASSETS).join(', ');
    throw new Error(`Unsupported python bundle target '${key}'. Supported targets: ${supported}`);
  }
  return key;
}

export function getDownloadAssetSpec(targetKey) {
  const entry = TARGET_ASSETS[targetKey];
  if (!entry) {
    const supported = Object.keys(TARGET_ASSETS).join(', ');
    throw new Error(`Unknown python bundle target '${targetKey}'. Supported targets: ${supported}`);
  }
  return {
    targetKey,
    releaseTag: PBS_RELEASE_TAG,
    pythonVersion: PBS_PYTHON_VERSION,
    filename: entry.filename,
    url: `https://github.com/astral-sh/python-build-standalone/releases/download/${PBS_RELEASE_TAG}/${entry.filename}`,
    pythonRelPath: entry.pythonRelPath,
  };
}

export function getBundledPythonPath(outDir, targetKey) {
  const spec = getDownloadAssetSpec(targetKey);
  return path.resolve(outDir, spec.pythonRelPath);
}

export function parseArgs(argv = process.argv.slice(2)) {
  const opts = {
    target: null,
    outDir: 'bundled-python',
    requirements: 'requirements.txt',
    archive: null,
    dryRun: false,
  };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--dry-run') {
      opts.dryRun = true;
    } else if (arg === '--target' && i + 1 < argv.length) {
      opts.target = argv[++i];
    } else if (arg === '--out-dir' && i + 1 < argv.length) {
      opts.outDir = argv[++i];
    } else if (arg === '--requirements' && i + 1 < argv.length) {
      opts.requirements = argv[++i];
    } else if (arg === '--archive' && i + 1 < argv.length) {
      opts.archive = argv[++i];
    } else {
      throw new Error(`Unknown or incomplete argument: ${arg}`);
    }
  }
  return opts;
}

function pruneUnneededDirs(rootDir) {
  const pruneNames = new Set(['__pycache__', 'idlelib', 'tkinter', 'turtledemo']);
  function walk(dir) {
    let entries;
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch {
      return;
    }
    for (const ent of entries) {
      if (!ent.isDirectory()) continue;
      const full = path.join(dir, ent.name);
      if (pruneNames.has(ent.name) || (ent.name === 'test' && dir.endsWith(path.join('lib', `python${PBS_PYTHON_VERSION.slice(0, 4)}`)))) {
        fs.rmSync(full, { recursive: true, force: true });
      } else {
        walk(full);
      }
    }
  }
  walk(rootDir);
}

async function downloadFile(url, dest) {
  const res = await fetch(url);
  if (!res.ok) {
    throw new Error(`Failed to download ${url}: HTTP ${res.status}`);
  }
  const buf = Buffer.from(await res.arrayBuffer());
  fs.writeFileSync(dest, buf);
}

function runChecked(command, args, label) {
  const res = spawnSync(command, args, { stdio: 'inherit' });
  if (res.error) {
    throw new Error(`${label} failed to start: ${res.error.message}`);
  }
  if (res.status !== 0) {
    throw new Error(`${label} exited with code ${res.status}`);
  }
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  const targetKey = opts.target || resolveTargetKey();
  const spec = getDownloadAssetSpec(targetKey);
  const outDir = path.resolve(opts.outDir);
  const requirementsPath = path.resolve(opts.requirements);
  const pythonExe = getBundledPythonPath(outDir, targetKey);

  if (opts.dryRun) {
    console.log(
      JSON.stringify(
        {
          dryRun: true,
          targetKey,
          pythonVersion: spec.pythonVersion,
          releaseTag: spec.releaseTag,
          url: spec.url,
          outDir,
          pythonExe,
          requirements: requirementsPath,
        },
        null,
        2,
      ),
    );
    return;
  }

  if (!fs.existsSync(requirementsPath)) {
    throw new Error(`Requirements file not found: ${requirementsPath}`);
  }

  let tempDir = null;
  let archivePath = opts.archive ? path.resolve(opts.archive) : null;
  try {
    if (!archivePath) {
      tempDir = fs.mkdtempSync(path.join(os.tmpdir(), 'stratum-pbs-'));
      archivePath = path.join(tempDir, spec.filename);
      console.log(`Downloading ${spec.url} ...`);
      await downloadFile(spec.url, archivePath);
    }

    if (fs.existsSync(outDir)) {
      fs.rmSync(outDir, { recursive: true, force: true });
    }
    fs.mkdirSync(outDir, { recursive: true });

    console.log(`Extracting ${archivePath} -> ${outDir} ...`);
    runChecked('tar', ['-xzf', archivePath, '-C', outDir], 'tar extract');

    if (!fs.existsSync(pythonExe)) {
      throw new Error(`Expected bundled Python executable not found: ${pythonExe}`);
    }

    console.log(`Installing dependencies from ${requirementsPath} ...`);
    runChecked(
      pythonExe,
      ['-m', 'pip', 'install', '--no-cache-dir', '-r', requirementsPath],
      'pip install',
    );

    pruneUnneededDirs(outDir);

    console.log('Verifying core Python imports ...');
    runChecked(
      pythonExe,
      ['-c', 'import starlette, uvicorn, httpx, mcp, yaml; print("OK")'],
      'import verification',
    );
    console.log(`Bundled Python ready at ${pythonExe}`);
  } finally {
    if (tempDir && fs.existsSync(tempDir)) {
      fs.rmSync(tempDir, { recursive: true, force: true });
    }
  }
}

const isDirectExecution =
  Boolean(process.argv[1]) && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href;

if (isDirectExecution) {
  main().catch((err) => {
    console.error(err instanceof Error ? err.message : String(err));
    process.exit(1);
  });
}
