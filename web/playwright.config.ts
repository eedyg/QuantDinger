import { defineConfig } from '@playwright/test';
import * as path from 'path';

/**
 * Minimal E2E scaffolding for QuantDinger acceptance specs.
 *
 * Evidence discipline (06-contract.md row 9): every artifact must land in an
 * UNTRACKED directory supplied by the operator through `E2E_EVIDENCE_DIR`.
 * Nothing here may write inside the repository, so there is deliberately no
 * in-repo default for the evidence directory.
 */
const evidenceDir = process.env.E2E_EVIDENCE_DIR;
if (!evidenceDir) {
  throw new Error(
    'E2E_EVIDENCE_DIR is required and must point at an untracked directory ' +
      '(e.g. /home/eestock/workspace/research/qd-deploy-evidence/w3/raw/e2e). ' +
      'Writing evidence inside the repository is forbidden.',
  );
}

export default defineConfig({
  testDir: path.join(__dirname, 'e2e'),
  // Contract row 9 names the spec `cnetf-eestock.e2e.ts`; the Playwright
  // default testMatch only recognizes *.spec.*/*.test.*, so match *.e2e.ts.
  testMatch: '**/*.e2e.ts',
  outputDir: path.join(evidenceDir, 'playwright-output'),
  timeout: 180_000,
  expect: { timeout: 30_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [
    ['list'],
    ['json', { outputFile: path.join(evidenceDir, 'e2e-results.json') }],
  ],
  use: {
    baseURL: process.env.QD_WEB_BASE_URL || 'http://127.0.0.1:8888',
    viewport: { width: 1600, height: 1000 },
    screenshot: 'on',
    trace: 'retain-on-failure',
    ignoreHTTPSErrors: true,
  },
  projects: [
    {
      name: 'chromium',
      use: {
        channel: process.env.E2E_BROWSER_CHANNEL || 'chromium',
        launchOptions: {
          args: ['--no-sandbox', '--disable-dev-shm-usage'],
        },
      },
    },
  ],
});
