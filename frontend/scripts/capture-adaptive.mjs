#!/usr/bin/env node
/** Captures comparatives v0.4.b : UNE réponse déjà reçue, trois lectures. */
import { mkdir } from 'node:fs/promises';
import { chromium } from 'playwright-core';

const output = process.env.HERMES_SHOT_DIR ?? '../docs/ui/captures/v04b';
const base = process.env.HERMES_E2E_BASE_URL ?? 'http://127.0.0.1:4173';
const browser = await chromium.launch({
  executablePath: process.env.HERMES_E2E_CHROMIUM,
  channel: process.env.HERMES_E2E_CHROMIUM ? undefined : 'chromium',
  args: ['--no-sandbox'],
});
await mkdir(output, { recursive: true });
try {
  for (const width of [390, 1280]) {
    for (const theme of ['obsidian', 'porcelain']) {
      const page = await browser.newPage({ viewport: { width, height: 900 } });
      try {
        await page.goto(base);
        await page.getByRole('radiogroup', { name: 'Apparence' })
          .getByRole('radio', { name: theme === 'obsidian' ? 'Sombre' : 'Clair' }).check();
        await page.waitForFunction((value) => document.documentElement.dataset.theme === value, theme);
        await page.getByRole('textbox', { name: 'Votre question' })
          .fill('Comment Hermes rattache-t-il une affirmation à un document ?');
        await page.getByRole('button', { name: 'Envoyer la question' }).click();
        await page.locator('.turn').first().locator('.answer').waitFor();
        for (const level of ['Essentiel', 'Professionnel', 'Expert']) {
          await page.getByRole('radio', { name: level }).check();
          await page.evaluate(async () => {
            await new Promise((resolve) => requestAnimationFrame(resolve));
            await Promise.all(document.getAnimations().filter((animation) => animation instanceof CSSTransition)
              .map((animation) => animation.finished.catch(() => {})));
          });
          await page.screenshot({ path: `${output}/${width}-${theme}-${level.toLowerCase()}.png` });
        }
      } finally {
        await page.close();
      }
    }
  }
} finally {
  await browser.close();
}
console.log(`Captures v0.4.b écrites : ${output}`);
