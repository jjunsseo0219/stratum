import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import {
  createTempDir,
  removeDirSafe,
  startBackendInstance,
  startPreviewServer,
  type BackendInstance,
  type PreviewServerInstance,
} from './helpers/stratumHarness';

test.describe('Stratum E2E smoke suite', () => {
  let preview: PreviewServerInstance;
  let sharedAppDataDir: string;
  let vaultADir: string;
  let vaultBDir: string;
  let backendA: BackendInstance;

  test.beforeAll(async () => {
    preview = await startPreviewServer();
    sharedAppDataDir = createTempDir('stratum-e2e-data-');
    vaultADir = createTempDir('stratum-e2e-vault-a-');
    vaultBDir = createTempDir('stratum-e2e-vault-b-');

    backendA = await startBackendInstance({
      vaultDir: vaultADir,
      appDataDir: sharedAppDataDir,
      allowedOrigin: preview.url,
      lang: 'en',
    });
  });

  test.afterAll(async () => {
    await backendA?.stop();
    await preview?.stop();
    await removeDirSafe(vaultADir);
    await removeDirSafe(vaultBDir);
    await removeDirSafe(sharedAppDataDir);
  });

  test('1. empty vault seeds welcome setup note and opens without page errors', async ({ page }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(String(err)));

    await page.goto(`${preview.url}/?api=${encodeURIComponent(backendA.url)}`);
    await page.waitForSelector('.app-shell');

    const welcomeFile = path.join(vaultADir, '00_Getting_Started (Stratum Setup Guide).md');
    expect(fs.existsSync(welcomeFile)).toBe(true);

    await expect(page.locator('.app-shell')).toContainText('00_Getting_Started');
    expect(pageErrors).toEqual([]);
  });

  test('2. note create, wikilink content, and 3D graph open cleanly', async ({ page }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(String(err)));

    const createBeta = await fetch(`${backendA.url}/api/notes/create`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        path: 'Beta.md',
        content: '---\ntitle: "Beta"\ncategory: "general"\ntags: ["e2e"]\n---\n\n# Beta\nTarget note for E2E.\n',
      }),
    });
    expect(createBeta.ok).toBe(true);

    const createAlpha = await fetch(`${backendA.url}/api/notes/create`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        path: 'Alpha.md',
        content: '---\ntitle: "Alpha"\ncategory: "general"\ntags: ["e2e"]\n---\n\n# Alpha\nLinked to [[Beta]] — zephyralpha9481.\n',
      }),
    });
    expect(createAlpha.ok).toBe(true);

    await page.goto(`${preview.url}/?api=${encodeURIComponent(backendA.url)}`);
    await page.waitForSelector('.app-shell');

    await expect(page.locator('.sidebar-left')).toContainText('Alpha');
    await page.locator('.sidebar-left').getByText('Alpha', { exact: false }).first().click();
    await expect(page.locator('.workspace-area, .pane-content').first()).toContainText('Alpha');

    // Open 3D Graph with Ctrl+G
    await page.keyboard.press('Control+g');
    await expect(page.locator('.graph-3d-wrap, .graph-canvas, canvas').first()).toBeVisible({ timeout: 20_000 });
    expect(pageErrors).toEqual([]);
  });

  test('3. AI edit proposal appears in review center and approval persists edit', async ({ page }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(String(err)));

    const propRes = await fetch(`${backendA.url}/api/proposals`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        path: 'Alpha.md',
        content:
          '---\ntitle: "Alpha"\ncategory: "general"\ntags: ["e2e"]\n---\n\n# Alpha\nLinked to [[Beta]] — zephyralpha9481.\n\nApproved E2E revision.\n',
        reason: 'E2E smoke proposal verification',
        source: 'e2e',
        require_review: true,
      }),
    });
    expect(propRes.status).toBe(201);
    const propJson = (await propRes.json()) as { proposal: { id: string } };
    const proposalId = propJson.proposal.id;

    await page.goto(`${preview.url}/?api=${encodeURIComponent(backendA.url)}`);
    await page.waitForSelector('.app-shell');

    // Open Review Center with Ctrl+Shift+R
    await page.keyboard.press('Control+Shift+R');
    await expect(page.locator('.modal-panel, .modal-card').first()).toBeVisible();
    await expect(page.locator('.modal-panel, .modal-card').first()).toContainText('Alpha.md');

    const acceptBtn = page.getByRole('button', { name: /수락 및 적용|Accept/i }).first();
    await acceptBtn.click();

    await expect
      .poll(async () => {
        const res = await fetch(`${backendA.url}/api/proposals?status=accepted`);
        const data = (await res.json()) as { proposals: Array<{ id: string }> };
        return data.proposals.some((p) => p.id === proposalId);
      })
      .toBe(true);

    const updatedAlpha = fs.readFileSync(path.join(vaultADir, 'Alpha.md'), 'utf-8');
    expect(updatedAlpha).toContain('Approved E2E revision.');
    expect(pageErrors).toEqual([]);
  });

  test('4. multi-vault isolation keeps search index and proposals separate under shared APP_DATA_DIR', async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(String(err)));

    await backendA.stop();
    const backendB = await startBackendInstance({
      vaultDir: vaultBDir,
      appDataDir: sharedAppDataDir,
      allowedOrigin: preview.url,
      lang: 'en',
    });

    try {
      const createB = await fetch(`${backendB.url}/api/notes/create`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          path: 'VaultBNote.md',
          content: '---\ntitle: "VaultBNote"\ncategory: "general"\n---\n\n# VaultBNote\nquartzomega2735\n',
        }),
      });
      expect(createB.ok).toBe(true);

      await page.goto(`${preview.url}/?api=${encodeURIComponent(backendB.url)}`);
      await page.waitForSelector('.app-shell');
      await expect(page.locator('.sidebar-left')).toContainText('VaultBNote');
      await expect(page.locator('.sidebar-left')).not.toContainText('Alpha');

      const searchAInB = await fetch(`${backendB.url}/api/search?q=zephyralpha9481`);
      expect(searchAInB.ok).toBe(true);
      const searchData = (await searchAInB.json()) as { results: Array<{ path: string; snippet?: string }> };
      expect(searchData.results.some((r) => r.path === 'Alpha.md' || (r.snippet || '').includes('zephyralpha9481'))).toBe(false);
      expect(searchData.results.length).toBe(0);

      const propsB = await fetch(`${backendB.url}/api/proposals?status=all`);
      expect(propsB.ok).toBe(true);
      const propsData = (await propsB.json()) as { proposals: Array<{ path: string }> };
      expect(propsData.proposals.length).toBe(0);

      expect(pageErrors).toEqual([]);
    } finally {
      await backendB.stop();
    }
  });
});
