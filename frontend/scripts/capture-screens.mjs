#!/usr/bin/env node
/**
 * Génère les captures de référence pour la contre-revue artistique.
 * Usage : HERMES_E2E_CHROMIUM=<chrome> node scripts/capture-screens.mjs
 * Sortie : docs/ui/captures/ (hors dépôt par défaut ; committer une sélection).
 */
import { mkdir } from 'node:fs/promises';
import { chromium } from 'playwright-core';

const WIDTHS = [320, 360, 390, 430, 768, 1280, 1440, 1920];
const BASE = process.env.HERMES_E2E_BASE_URL ?? 'http://127.0.0.1:4173';
const OUT = process.env.HERMES_SHOT_DIR ?? '../docs/ui/captures';

const browser = await chromium.launch({
  executablePath: process.env.HERMES_E2E_CHROMIUM,
  args: ['--no-sandbox'],
});
await mkdir(OUT, { recursive: true });

for (const width of WIDTHS) {
  for (const theme of ['obsidian', 'porcelain']) {
    const page = await browser.newPage({ viewport: { width, height: width < 700 ? 844 : 900 } });
    await page.goto(BASE);
    await page.getByLabel('Apparence').selectOption(theme);
    if (width >= 768) {
      await page.getByRole('textbox', { name: 'Votre question' }).fill('Comment Hermes relie-t-il mes documents ?');
      await page.getByRole('button', { name: 'Envoyer' }).click();
      await page.getByText(/Réponse de démonstration/).waitFor();
      await page.getByRole('button', { name: 'Voir la source fictive' }).click();
      await page.getByRole('complementary', { name: 'Sources de démonstration' }).waitFor();
    }
    await page.screenshot({ path: `${OUT}/hermes-${width}-${theme}.png` });
    await page.close();
  }
}

await browser.close();
console.log(`Captures écrites dans ${OUT}`);
