#!/usr/bin/env node
// Render the Homelab Grafana dashboards to PNG with Playwright.
//
// The Grafana image renderer is not installed, so the MCP's get_panel_image and
// the /render endpoint answer 500. This script drives the real Grafana UI with a
// service-account token instead: Grafana accepts `Authorization: Bearer` on the
// dashboard route, and the page's API calls carry the same header.
//
// Usage:
//   source ~/.config/secrets/homelab.env
//   npx --yes playwright@1.65.2 install chromium   # once, if the browser is missing
//   node hack/render-dashboards.mjs                # all fifteen, into out/wip/dashboard-renders
//   node hack/render-dashboards.mjs homelab-health # one board
//
// Environment:
//   GRAFANA_TOKEN  required; the repo service account token
//   PW_CHROME      optional; an explicit Chromium/headless-shell binary
//   RENDER_WAIT_MS optional; settle time per board (default 8000)
//   OUT_DIR        optional; default out/wip/dashboard-renders

import { createRequire } from 'node:module';
import { execSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const require = createRequire(import.meta.url);

function loadPlaywright() {
  try {
    return require('playwright');
  } catch {
    // Fall back to the package npx already installed in its cache.
    const pkg = execSync(
      "find \"$HOME/.npm/_npx\" -path '*/node_modules/playwright/package.json' 2>/dev/null | head -1",
      { shell: '/bin/bash' },
    ).toString().trim();
    if (!pkg) {
      throw new Error('playwright not found; run `npx --yes playwright@1.65.2 install chromium`');
    }
    return require(pkg.replace(/\/package\.json$/, ''));
  }
}

function findChrome() {
  if (process.env.PW_CHROME) return process.env.PW_CHROME;
  const cache = path.join(os.homedir(), '.cache', 'ms-playwright');
  if (!fs.existsSync(cache)) return undefined;
  const candidates = fs.readdirSync(cache)
    .filter((d) => d.startsWith('chromium_headless_shell-'))
    .sort()
    .reverse()
    .map((d) => path.join(cache, d, 'chrome-headless-shell-linux64', 'chrome-headless-shell'));
  return candidates.find((p) => fs.existsSync(p));
}

const DASHBOARDS = [
  ['homelab-health', 'Homelab Health'],
  ['homelab-applications', 'Homelab Applications'],
  ['homelab-platform', 'Homelab Platform'],
  ['homelab-network', 'Homelab Network'],
  ['homelab-logs', 'Homelab Logs'],
  ['homelab-disks', 'Homelab Disks'],
  ['homelab-showcase', 'Homelab Showcase'],
  ['homelab-media', 'Homelab Media'],
  ['cloud-services', 'Cloud'],
  ['homelab-backups', 'Homelab Backups'],
  ['homelab-traefik', 'Homelab Traefik'],
  ['homelab-security', 'Homelab Security'],
  ['homelab-litellm', 'Homelab LiteLLM'],
  ['homelab-minecraft', 'Homelab Minecraft'],
  ['homelab-quota', 'Homelab Quota and credits'],
];

const token = process.env.GRAFANA_TOKEN;
if (!token) {
  console.error('GRAFANA_TOKEN is not set; source ~/.config/secrets/homelab.env first');
  process.exit(2);
}

const requested = process.argv.slice(2);
const selected = requested.length
  ? DASHBOARDS.filter(([uid]) => requested.includes(uid))
  : DASHBOARDS;
if (requested.length && selected.length !== requested.length) {
  const known = new Set(DASHBOARDS.map(([uid]) => uid));
  console.error(`unknown dashboard: ${requested.filter((u) => !known.has(u)).join(', ')}`);
  process.exit(2);
}

const repoRoot = path.resolve(path.dirname(new URL(import.meta.url).pathname), '..');
const outDir = process.env.OUT_DIR || path.join(repoRoot, 'out', 'wip', 'dashboard-renders');
fs.mkdirSync(outDir, { recursive: true });

const { chromium } = loadPlaywright();
const executablePath = findChrome();
const wait = Number(process.env.RENDER_WAIT_MS || 8000);

const browser = await chromium.launch({
  ...(executablePath ? { executablePath } : {}),
  args: ['--no-sandbox', '--no-proxy-server', '--host-resolver-rules=MAP grafana.kub.internal 192.168.1.46'],
});
try {
  const context = await browser.newContext({
    ignoreHTTPSErrors: true,
    extraHTTPHeaders: { Authorization: `Bearer ${token}` },
    viewport: { width: 1600, height: 1400 },
  });
  const page = await context.newPage();
  for (const [uid, title] of selected) {
    const url = `https://grafana.kub.internal/d/${uid}/${uid}?orgId=1&from=now-6h&to=now&refresh=0&kiosk`;
    await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 60000 });
    await page.waitForTimeout(wait);
    // Grafana lazy-loads panels below the fold and uPlot paints on resize;
    // walk the page once, then return to the top for a full-page capture.
    const height = await page.evaluate(() => document.body.scrollHeight);
    for (let y = 0; y < height; y += 900) {
      await page.evaluate((yy) => window.scrollTo(0, yy), y);
      await page.waitForTimeout(350);
    }
    await page.evaluate(() => window.scrollTo(0, 0));
    // A fullPage screenshot drops the uPlot canvas layers; size the viewport to
    // the whole board and take a normal viewport capture instead.
    let pageHeight = await page.evaluate(() => document.body.scrollHeight);
    await page.setViewportSize({ width: 1600, height: Math.min(4000, Math.max(1000, pageHeight)) });
    await page.waitForTimeout(2500);
    pageHeight = await page.evaluate(() => document.body.scrollHeight);
    if (pageHeight > 4000) console.warn(`${uid}: page is ${pageHeight}px tall, captured the first 4000px`);
    const file = path.join(outDir, `${uid}.png`);
    await page.screenshot({ path: file, fullPage: false });
    console.log(`${uid}\t${title}\t${file}`);
  }
} finally {
  await browser.close();
}
