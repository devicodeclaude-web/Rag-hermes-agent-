import { expect, test } from '@playwright/test';
import { ask, setScenario, setTheme } from './helpers';

/**
 * UI-003 — états interactifs des boutons.
 *
 * Avant cette tranche, AUCUN bouton n'avait d'état de survol ou d'appui :
 * mesuré sur les deux thèmes, le fond peint au repos et au survol était
 * identique pour l'envoi, « Nouvelle discussion », « Réessayer » et
 * « Reformuler ». Ces tests verrouillent le retour visuel, et surtout son
 * ABSENCE là où elle est voulue.
 */

const THEMES = ['obsidian', 'porcelain'] as const;

async function background(page: import('@playwright/test').Page, selector: string) {
  return page.locator(selector).first().evaluate((node) => getComputedStyle(node).backgroundColor);
}

for (const theme of THEMES) {
  test(`le survol change le fond des trois variantes — ${theme}`, async ({ page }) => {
    // Transitions neutralisées : la couleur est lue À L'ARRIVÉE, pas au milieu
    // d'une interpolation. La durée réelle a son propre test plus bas.
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.goto('/');
    await setTheme(page, theme);
    await setScenario(page, 'error');
    await ask(page, 'Question en panne');
    await page.getByRole('alert').waitFor();

    const cases: [string, string][] = [
      ['primaire', '.composer__send'],
      ['défaut', '.failure__actions .button'],
      ['discret', '.failure__actions .button--quiet'],
    ];

    for (const [label, selector] of cases) {
      // Le clic précédent laisse le pointeur SUR le bouton : sans ce retrait,
      // l'état « repos » mesuré serait déjà l'état survolé.
      await page.mouse.move(0, 0);
      const rest = await background(page, selector);
      await page.locator(selector).first().hover();
      const hovered = await background(page, selector);
      expect(hovered, `variante ${label} : aucun retour au survol en ${theme}`).not.toBe(rest);
      // Le survol doit rester opaque : un fond semi-transparent laisserait
      // passer le texte du dessous sur le bouton discret.
      expect(hovered, `variante ${label} : survol transparent`).not.toBe('rgba(0, 0, 0, 0)');
    }
  });
}

test('un bouton momentanément indisponible ne promet rien au survol', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/');
  // Pendant une requête simulée, l'envoi passe en aria-disabled : il ne doit
  // PAS s'éclairer au survol, sans quoi l'interface promet une action qu'elle
  // refusera. Témoin positif d'abord : au repos, le survol fonctionne.
  const send = page.locator('.composer__send');
  await page.mouse.move(0, 0);
  const idle = await background(page, '.composer__send');
  await send.hover();
  expect(await background(page, '.composer__send')).not.toBe(idle);

  await page.mouse.move(0, 0);
  await page.getByRole('textbox', { name: 'Votre question' }).fill('Question longue');
  // Le clic laisse le pointeur SUR le bouton : c'est exactement la situation
  // réelle où l'utilisateur vient de cliquer et ne bouge pas la souris.
  await send.click();

  // Lecture ATOMIQUE : l'indisponibilité, le survol réel et le fond peint sont
  // relevés dans la même évaluation. Les lire séparément laisserait la latence
  // simulée se terminer entre deux mesures et rendrait le verdict douteux.
  const state = await send.evaluate((node) => ({
    disabled: node.getAttribute('aria-disabled'),
    hovered: node.matches(':hover'),
    background: getComputedStyle(node).backgroundColor,
  }));
  expect(state.disabled, 'la requête simulée est déjà terminée').toBe('true');
  expect(state.hovered, 'le pointeur n’est plus sur le bouton').toBe(true);
  expect(state.background, 'le bouton indisponible s’éclaire au survol').toBe(idle);
});

test('les boutons à icône seule gardent leur cible tactile et leur nom', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  await ask(page, 'Question avec sources');
  await page.getByRole('button', { name: /^Source 1 :/ }).click();

  for (const name of ['Envoyer la question', 'Fermer les sources']) {
    const button = page.getByRole('button', { name });
    await expect(button).toBeVisible();
    const box = (await button.boundingBox())!;
    expect(box.width, `${name} : largeur sous 44 px`).toBeGreaterThanOrEqual(44);
    expect(box.height, `${name} : hauteur sous 44 px`).toBeGreaterThanOrEqual(44);
    // Le nom vient de aria-label, pas d'un texte visible : l'icône est muette.
    expect((await button.textContent())?.trim()).toBe('');
    expect(await button.evaluate((node) => node.classList.contains('button--icon'))).toBe(true);
  }
});

test('prefers-reduced-motion neutralise la transition de survol', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.goto('/');
  const moving = await page
    .locator('.composer__send')
    .evaluate((node) => getComputedStyle(node).transitionDuration);
  // Témoin positif : sans préférence, la transition dure réellement.
  expect(parseFloat(moving)).toBeGreaterThan(0.05);

  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.reload();
  const still = await page
    .locator('.composer__send')
    .evaluate((node) => getComputedStyle(node).transitionDuration);
  expect(parseFloat(still)).toBeLessThanOrEqual(0.01);
});

test('le survol n’est pas appliqué sur un appareil sans pointeur fin', async ({ browser }) => {
  // Sur écran tactile, un style :hover reste « collé » après le tap. La règle
  // vit donc derrière @media (hover: hover) ; ici le contexte tactile doit
  // laisser le fond inchangé.
  const context = await browser.newContext({ hasTouch: true, viewport: { width: 390, height: 844 } });
  const page = await context.newPage();
  await page.goto('/');
  const send = page.locator('.composer__send');
  const rest = await send.evaluate((node) => getComputedStyle(node).backgroundColor);
  await send.hover();
  expect(
    await send.evaluate((node) => getComputedStyle(node).backgroundColor),
    'le survol s’applique malgré un pointeur grossier',
  ).toBe(rest);
  await context.close();
});
