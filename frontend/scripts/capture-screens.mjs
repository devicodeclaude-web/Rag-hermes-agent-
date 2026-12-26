#!/usr/bin/env node
/**
 * Génère les captures de référence pour la contre-revue artistique.
 *
 * Usage :
 *   HERMES_E2E_CHROMIUM=<chrome> HERMES_SHOT_DIR=<dir> node scripts/capture-screens.mjs
 *
 * Le serveur de développement doit déjà tourner (npm run dev -- --port 4173).
 * Un test vert ne vaut pas une revue visuelle : ces fichiers existent pour être
 * REGARDÉS, pas seulement produits.
 */
import { mkdir } from 'node:fs/promises';
import { chromium } from 'playwright-core';

const WIDTHS = [320, 360, 390, 430, 768, 1024, 1440, 1920];
const THEMES = ['obsidian', 'porcelain'];
const BASE = process.env.HERMES_E2E_BASE_URL ?? 'http://127.0.0.1:4173';
const OUT = process.env.HERMES_SHOT_DIR ?? '../docs/ui/captures';

const SCENARIO_LABELS = {
  answer: 'Réponse fictive',
  abstention: 'Abstention fictive',
  error: 'Erreur fictive',
};

async function setTheme(page, theme) {
  const name = theme === 'obsidian' ? 'Sombre' : 'Clair';
  await page.getByRole('radiogroup', { name: 'Apparence' }).getByRole('radio', { name }).click();
  await page.waitForFunction((expected) => document.documentElement.dataset.theme === expected, theme);
  // Les couleurs de texte basculent immédiatement, mais certaines bordures
  // interpolent encore : capturer maintenant figerait un état transitoire.
  await page.evaluate(async () => {
    await new Promise((resolve) => requestAnimationFrame(resolve));
    const transitions = document.getAnimations().filter((animation) => animation instanceof CSSTransition);
    await Promise.all(transitions.map((animation) => animation.finished.catch(() => {})));
  });
}

async function setScenario(page, scenario) {
  await page.getByRole('button', { name: /Scénario de démonstration/ }).click();
  await page
    .getByRole('radiogroup', { name: 'Scénario de démonstration' })
    .getByRole('radio', { name: SCENARIO_LABELS[scenario] })
    .click();
}

async function ask(page, question) {
  await page.getByRole('textbox', { name: 'Votre question' }).fill(question);
  await page.getByRole('button', { name: 'Envoyer la question' }).click();
}

const browser = await chromium.launch({
  executablePath: process.env.HERMES_E2E_CHROMIUM,
  channel: process.env.HERMES_E2E_CHROMIUM ? undefined : 'chromium',
  args: ['--no-sandbox'],
});
await mkdir(OUT, { recursive: true });

for (const width of WIDTHS) {
  const height = width < 700 ? 844 : 900;
  for (const theme of THEMES) {
    // 1. Accueil au repos : marque, suggestions, composer compact.
    const home = await browser.newPage({ viewport: { width, height } });
    await home.goto(BASE);
    await setTheme(home, theme);
    await home.screenshot({ path: `${OUT}/hermes-${width}-${theme}-accueil.png` });
    await home.close();

    // 2. Réponse avec sources ouvertes, 3. abstention, 4. panne.
    for (const scenario of ['answer', 'abstention', 'error']) {
      const page = await browser.newPage({ viewport: { width, height } });
      await page.goto(BASE);
      await setTheme(page, theme);
      if (scenario !== 'answer') await setScenario(page, scenario);
      await ask(page, 'Comment Hermes relie-t-il mes documents entre eux ?');
      if (scenario === 'answer') {
        await page.getByRole('button', { name: /^Source 1 :/ }).click();
        await page.getByRole('complementary', { name: 'Sources de démonstration' }).waitFor();
      } else if (scenario === 'abstention') {
        await page.locator('.abstention').waitFor();
      } else {
        await page.getByRole('alert').waitFor();
      }
      await page.screenshot({ path: `${OUT}/hermes-${width}-${theme}-${scenario}.png` });
      await page.close();
    }

    // 5. Conversation longue : trois tours, fixtures longue et multilingue.
    const thread = await browser.newPage({ viewport: { width, height } });
    await thread.goto(BASE);
    await setTheme(thread, theme);
    for (const [index, question] of [
      'Première question de démonstration',
      'Deuxième question, volontairement plus longue, pour éprouver le retour à la ligne',
      'Troisième question',
    ].entries()) {
      await ask(thread, question);
      // Une réponse antérieure ne doit jamais satisfaire l'attente du tour courant.
      await thread.locator('.turn').nth(index).locator('.answer').waitFor();
    }
    const latestAnswer = thread.locator('.turn').nth(2).locator('.answer');
    // Le viewport du fil est défilant : cadrer la réponse finale, pas seulement la question.
    await latestAnswer.scrollIntoViewIfNeeded();
    await thread.screenshot({ path: `${OUT}/hermes-${width}-${theme}-fil.png` });
    await thread.close();

    // Tiroir court : la troisième source et sa commande de fermeture doivent
    // apparaître ensemble, dans les deux thèmes, sans défiler l'en-tête.
    if (width <= 430) {
      const short = await browser.newPage({ viewport: { width, height: 568 } });
      await short.goto(BASE);
      await setTheme(short, theme);
      for (const [index, question] of ['Première question', 'Deuxième question'].entries()) {
        await ask(short, question);
        await short.locator('.turn').nth(index).locator('.answer').waitFor();
      }
      await short.getByRole('button', { name: /^Source 3 :/ }).click();
      await short.getByRole('complementary', { name: 'Sources de démonstration' }).waitFor();
      await short.screenshot({ path: `${OUT}/hermes-${width}-${theme}-source3-court.png` });
      await short.close();
    }
  }
}

await browser.close();
console.log(`Captures écrites dans ${OUT}`);
