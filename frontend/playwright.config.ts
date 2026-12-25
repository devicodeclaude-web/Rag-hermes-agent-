import { defineConfig, devices } from '@playwright/test';

/**
 * Chromium : binaire téléchargé par Playwright par défaut. Sur un hôte sans
 * téléchargement possible (ARM, hors ligne), passer HERMES_E2E_CHROMIUM vers un
 * exécutable Chromium local. Aucun chemin machine n'est codé en dur ici.
 */
const executablePath = process.env.HERMES_E2E_CHROMIUM;

/**
 * `channel: 'chromium'` réclame le navigateur COMPLET.
 *
 * Vérifié dans le résolveur de Playwright 1.66.1 (`getExecutableName`) : sans
 * canal, un lancement headless choisit `chromium-headless-shell`, un binaire
 * allégé — c'est lui que la CI exécutait, et toutes les règles derrière
 * `@media (hover: hover)` y paraissent mortes. Avec `channel: 'chromium'`, c'est
 * l'exécutable `chromium` complet, que `playwright install chromium` télécharge
 * au même titre que le shell. Ces capacités ne sont pas émulables après coup —
 * ni `page.emulateMedia`, ni `Emulation.setEmulatedMedia` ne les touchent
 * (mesuré) — donc le choix du binaire est la seule prise.
 *
 * Le canal n'est pas demandé quand un `executablePath` est fourni : en local
 * (ARM, hors ligne) le Chromium installé à la main EST déjà le navigateur
 * complet, et c'est le chemin explicite qui doit l'emporter.
 */
const channel = executablePath ? undefined : ('chromium' as const);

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
    channel,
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
