import { defineConfig, devices } from '@playwright/test';

/**
 * Chromium : binaire téléchargé par Playwright par défaut. Sur un hôte sans
 * téléchargement possible (ARM, hors ligne), passer HERMES_E2E_CHROMIUM vers un
 * exécutable Chromium local. Aucun chemin machine n'est codé en dur ici.
 */
const executablePath = process.env.HERMES_E2E_CHROMIUM;

export default defineConfig({
  testDir: './tests/e2e',
  timeout: 60_000,
  expect: { timeout: 10_000 },
  retries: 0,
  workers: 1,
  outputDir: './test-results',
  use: {
    baseURL: 'http://127.0.0.1:4173',
    ...devices['Desktop Chrome'],
    launchOptions: executablePath ? { executablePath, args: ['--no-sandbox'] } : { args: ['--no-sandbox'] },
  },
  webServer: {
    command: 'npm run dev -- --host 127.0.0.1 --port 4173 --strictPort',
    url: 'http://127.0.0.1:4173',
    reuseExistingServer: true,
    timeout: 120_000,
  },
  reporter: [['list']],
});
