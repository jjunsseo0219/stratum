import path from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  PBS_PYTHON_VERSION,
  PBS_RELEASE_TAG,
  getBundledPythonPath,
  getDownloadAssetSpec,
  parseArgs,
  resolveTargetKey,
} from './prepare-python-bundle.mjs';

describe('prepare-python-bundle helpers', () => {
  it('resolves supported OS/arch keys and rejects unsupported ones', () => {
    expect(resolveTargetKey('win32', 'x64')).toBe('win32-x64');
    expect(resolveTargetKey('darwin', 'arm64')).toBe('darwin-arm64');
    expect(resolveTargetKey('darwin', 'x64')).toBe('darwin-x64');
    expect(resolveTargetKey('linux', 'x64')).toBe('linux-x64');
    expect(() => resolveTargetKey('freebsd', 'x64')).toThrow(/Unsupported python bundle target/);
  });

  it('builds pinned python-build-standalone download specs for all targets', () => {
    for (const target of ['win32-x64', 'darwin-arm64', 'darwin-x64', 'linux-x64']) {
      const spec = getDownloadAssetSpec(target);
      expect(spec.releaseTag).toBe(PBS_RELEASE_TAG);
      expect(spec.pythonVersion).toBe(PBS_PYTHON_VERSION);
      expect(spec.url).toContain(`releases/download/${PBS_RELEASE_TAG}/`);
      expect(spec.filename).toContain(PBS_PYTHON_VERSION);
    }
    expect(getDownloadAssetSpec('win32-x64').pythonRelPath).toBe(path.join('python', 'python.exe'));
    expect(getDownloadAssetSpec('linux-x64').pythonRelPath).toBe(path.join('python', 'bin', 'python3'));
  });

  it('computes bundled python executable path and parses CLI flags', () => {
    expect(getBundledPythonPath('bundled-python', 'win32-x64')).toBe(
      path.resolve('bundled-python', 'python', 'python.exe')
    );
    expect(getBundledPythonPath('bundled-python', 'darwin-arm64')).toBe(
      path.resolve('bundled-python', 'python', 'bin', 'python3')
    );

    const parsed = parseArgs([
      '--target',
      'linux-x64',
      '--out-dir',
      'tmp/py',
      '--requirements',
      'requirements.txt',
      '--archive',
      'local.tar.gz',
      '--dry-run',
    ]);
    expect(parsed).toEqual({
      target: 'linux-x64',
      outDir: 'tmp/py',
      requirements: 'requirements.txt',
      archive: 'local.tar.gz',
      dryRun: true,
    });
    expect(() => parseArgs(['--unknown'])).toThrow(/Unknown or incomplete argument/);
  });
});
