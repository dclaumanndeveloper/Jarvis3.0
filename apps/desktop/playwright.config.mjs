import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests/e2e',
  timeout: 30_000,
  workers: 1,
  retries: 0,
  outputDir: '../../.artifacts/e2e/results',
  reporter: [['list'], ['html', { outputFolder: '../../.artifacts/e2e/report', open: 'never' }]],
  // The WebGL neural orb is software-rendered in headless CI browsers and made the Windows suite ~4x slower
  // (2.4 min -> 10 min), which tripped the 30 s timeouts. Reduced motion selects the still 2D sphere instead.
  use: { reducedMotion: 'reduce', baseURL: 'http://127.0.0.1:5179', trace: 'retain-on-failure', screenshot: 'only-on-failure' },
  webServer: { command: 'npm run dev -- --port 5179 --strictPort', url: 'http://127.0.0.1:5179', reuseExistingServer: false },
});
