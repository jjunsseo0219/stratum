import { defineConfig } from '@playwright/test';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

function findCachedChromiumExecutable(): string | undefined {
  const roots =
    process.platform === 'win32'
      ? [path.join(process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local'), 'ms-playwright')]
      : process.platform === 'darwin'
        ? [path.join(os.homedir(), 'Library', 'Caches', 'ms-playwright')]
        : [path.join(os.homedir(), '.cache', 'ms-playwright')];

  for (const root of roots) {
    if (!fs.existsSync(root)) continue;
    const dirs = fs
      .readdirSync(root, { withFileTypes: true })
      .filter((d) => d.isDirectory() && d.name.startsWith('chromium-'))
      .map((d) => d.name)
      .sort()
      .reverse();
    for (const dir of dirs) {
      const candidates =
        process.platform === 'win32'
          ? [path.join(root, dir, 'chrome-win64', 'chrome.exe'), path.join(root, dir, 'chrome-win', 'chrome.exe')]
          : process.platform === 'darwin'
            ? [
                path.join(
                  root,
                  dir,
                  'chrome-mac',
                  'Chromium.app',
                  'Contents',
                  'MacOS',
                  'Chromium'
                ),
              ]
            : [path.join(root, dir, 'chrome-linux', 'chrome')];
      for (const exe of candidates) {
        if (fs.existsSync(exe)) return exe;
      }
    }
  }
  return undefined;
}

const cachedExecutable = process.env.PLAYWRIGHT_EXECUTABLE_PATH || findCachedChromiumExecutable();

export default defineConfig({
  testDir: './e2e',
  timeout: 60_000,
  expect: {
    timeout: 15_000,
  },
  workers: 1,
  retries: 0,
  reporter: [['list']],
  use: {
    headless: true,
    viewport: { width: 1440, height: 900 },
    launchOptions: {
      ...(cachedExecutable ? { executablePath: cachedExecutable } : {}),
      args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-webgl', '--ignore-gpu-blocklist'],
    },
  },
});
