import path from 'node:path';
import { describe, expect, it, vi } from 'vitest';
import { resolvePythonCommand } from './run-python.mjs';

describe('resolvePythonCommand', () => {
  it('prefers STRATUM_PYTHON over .venv and probing', () => {
    const existsSync = vi.fn(() => true);
    const probe = vi.fn(() => true);
    const res = resolvePythonCommand({
      env: { STRATUM_PYTHON: '  /custom/python3.12  ' },
      platform: 'win32',
      projectRoot: '/repo',
      existsSync,
      probe,
    });
    expect(res).toEqual({ command: '/custom/python3.12', prefixArgs: [] });
    expect(existsSync).not.toHaveBeenCalled();
    expect(probe).not.toHaveBeenCalled();
  });

  it('prefers Windows .venv/Scripts/python.exe when present', () => {
    const winVenv = path.join('/repo', '.venv', 'Scripts', 'python.exe');
    const probe = vi.fn(() => true);
    const res = resolvePythonCommand({
      env: {},
      platform: 'win32',
      projectRoot: '/repo',
      existsSync: (p) => p === winVenv,
      probe,
    });
    expect(res).toEqual({ command: winVenv, prefixArgs: [] });
    expect(probe).not.toHaveBeenCalled();
  });

  it('prefers POSIX .venv/bin/python when present', () => {
    const posixVenv = path.join('/repo', '.venv', 'bin', 'python');
    const probe = vi.fn(() => true);
    const res = resolvePythonCommand({
      env: {},
      platform: 'linux',
      projectRoot: '/repo',
      existsSync: (p) => p === posixVenv,
      probe,
    });
    expect(res).toEqual({ command: posixVenv, prefixArgs: [] });
    expect(probe).not.toHaveBeenCalled();
  });

  it('probes py -3 before python on win32 without .venv', () => {
    const calls = [];
    const res = resolvePythonCommand({
      env: {},
      platform: 'win32',
      projectRoot: '/repo',
      existsSync: () => false,
      probe: (cmd, prefixArgs) => {
        calls.push([cmd, prefixArgs]);
        return cmd === 'py';
      },
    });
    expect(res).toEqual({ command: 'py', prefixArgs: ['-3'] });
    expect(calls).toEqual([['py', ['-3']]]);
  });

  it('falls back to python on win32 when py -3 fails', () => {
    const calls = [];
    const res = resolvePythonCommand({
      env: {},
      platform: 'win32',
      projectRoot: '/repo',
      existsSync: () => false,
      probe: (cmd, prefixArgs) => {
        calls.push([cmd, prefixArgs]);
        return cmd === 'python';
      },
    });
    expect(res).toEqual({ command: 'python', prefixArgs: [] });
    expect(calls).toEqual([
      ['py', ['-3']],
      ['python', []],
    ]);
  });

  it('returns null on win32 when all probes fail (e.g. Store stub)', () => {
    const calls = [];
    const res = resolvePythonCommand({
      env: {},
      platform: 'win32',
      projectRoot: '/repo',
      existsSync: () => false,
      probe: (cmd, prefixArgs) => {
        calls.push([cmd, prefixArgs]);
        return false;
      },
    });
    expect(res).toBeNull();
    expect(calls).toEqual([
      ['py', ['-3']],
      ['python', []],
      ['python3', []],
    ]);
  });

  it('probes python3 before python on darwin/linux without .venv', () => {
    for (const platform of ['darwin', 'linux']) {
      const calls = [];
      const res = resolvePythonCommand({
        env: {},
        platform,
        projectRoot: '/repo',
        existsSync: () => false,
        probe: (cmd, prefixArgs) => {
          calls.push([cmd, prefixArgs]);
          return cmd === 'python3';
        },
      });
      expect(res).toEqual({ command: 'python3', prefixArgs: [] });
      expect(calls).toEqual([['python3', []]]);
    }
  });
});
