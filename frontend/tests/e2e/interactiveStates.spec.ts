import { expect, test, type Page } from '@playwright/test';
import { ask, setScenario, setTheme } from './helpers';

/**
 * UI-003 — états interactifs des boutons.
 *
 * Avant cette tranche, AUCUN bouton n'avait d'état de survol ou d'appui :
 * mesuré sur les deux thèmes, le fond peint au repos et au survol était
 * identique pour l'envoi, « Nouvelle discussion », « Réessayer » et
 * « Reformuler ». Ces tests verrouillent le retour visuel, et surtout son
 * ABSENCE là où elle est voulue.
 *
 * La capacité du pointeur n'est JAMAIS supposée. `hover` et `pointer` ne sont
 * pas des caractéristiques émulables : ni `page.emulateMedia`, ni
 * `Emulation.setEmulatedMedia` ne les modifient (mesuré). Elles dépendent du
 * binaire lancé et de l'option de contexte `hasTouch`, décidée à la création du
 * contexte. Chaque test qui mesure un survol commence donc par vérifier que le
 * navigateur annonce bien la capacité attendue.
 */

const THEMES = ['obsidian', 'porcelain'] as const;

/**
 * Garde-fou : le navigateur annonce-t-il réellement la capacité attendue ?
 *
 * En headless, ce sont les réglages Blink passés par Playwright
 * (`--blink-settings=primaryHoverType=2,…`) qui donnent `hover: hover` ; retirer
 * ce drapeau fait répondre `hover: none` au même binaire (mesuré). La capacité
 * dépend donc du binaire et de ses drapeaux, pas d'une émulation à chaud.
 *
 * Sans ce garde-fou, un environnement qui annonce `hover: none` partout fait
 * échouer les tests de survol sans dire pourquoi, et rend vacants ceux qui
 * vérifient l'ABSENCE de survol : ils passeraient même avec une interface
 * entièrement dépourvue d'états. La version du navigateur est dans le message
 * parce que le diagnostic commence toujours par « lequel ? ».
 */
async function assertPointer(page: Page, expected: 'fin' | 'grossier') {
  const fine = expected === 'fin';
  const seen = await page.evaluate(() => ({
    hover: matchMedia('(hover: hover)').matches,
    pointer: matchMedia('(pointer: fine)').matches,
  }));
  const version = page.context().browser()?.version() ?? 'version inconnue';
  expect(seen, `le navigateur (${version}) n’annonce pas un pointeur ${expected}`).toEqual({
    hover: fine,
    pointer: fine,
  });
}

async function background(page: Page, selector: string) {
  return page.locator(selector).first().evaluate((node) => getComputedStyle(node).backgroundColor);
}

/**
 * Attend qu'un frame soit réellement rendu, DANS la page.
 *
 * `prefers-reduced-motion` ne supprime pas la transition : le bloc global de
 * `base.css` la ramène à `1ms !important`. Une transition de 1 ms reste une
 * transition, et `getComputedStyle` rend pendant ce temps la valeur
 * INTERPOLÉE. Lue dans le même frame que le survol, la couleur est donc encore
 * celle du repos — un faux négatif qui ne dépend que de la vitesse de la
 * machine : lent, un frame s'intercale et la couleur est arrivée ; rapide, non.
 * C'est exactement ce qui opposait l'ARM local au runner x86.
 *
 * Deux `requestAnimationFrame` plutôt qu'un délai : un délai suppose une durée,
 * un frame rendu la constate.
 */
async function frameRendu(page: Page) {
  await page.evaluate(
    () =>
      new Promise<void>((resolve) => {
        requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
      }),
  );
}

/**
 * Retire le pointeur ET attend que le retrait soit rendu.
 *
 * Symétrique de `hoverAndPaint` : quitter le bouton relance la transition de
 * 1 ms en sens inverse, donc un fond lu dans la foulée est encore celui du
 * SURVOL. Mesuré en CI, où « repos » valait la couleur de survol et faisait
 * échouer la comparaison pour la raison opposée à celle qu'on cherchait.
 */
async function retirerPointeur(page: Page) {
  await page.mouse.move(0, 0);
  await frameRendu(page);
}

/**
 * Survole, laisse la transition arriver, puis rend le fond peint — en ayant
 * VÉRIFIÉ que `:hover` correspond réellement.
 *
 * Sans cette vérification, un fond inchangé a deux causes indiscernables : la
 * règle `@media (hover: hover)` est morte, ou le pointeur n'a jamais atterri sur
 * le bouton (élément recouvert, défilement, boîte déplacée entre la visée et le
 * clic). Le message d'échec doit nommer laquelle des deux, sinon le diagnostic
 * recommence de zéro à chaque passage de CI.
 */
async function hoverAndPaint(page: Page, selector: string, label: string) {
  const target = page.locator(selector).first();
  await target.hover();
  const seen = await target.evaluate(
    (node) =>
      new Promise<{ hovered: boolean; background: string }>((resolve) => {
        requestAnimationFrame(() =>
          requestAnimationFrame(() =>
            resolve({
              hovered: node.matches(':hover'),
              background: getComputedStyle(node).backgroundColor,
            }),
          ),
        );
      }),
  );
  expect(seen.hovered, `${label} : le pointeur n’a pas atterri sur le bouton`).toBe(true);
  return seen.background;
}

for (const theme of THEMES) {
  test(`le survol change le fond des trois variantes — ${theme}`, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.goto('/');
    // Transitions figées : la couleur est lue À L'ARRIVÉE, jamais au milieu
    // d'une interpolation. La durée réelle a son propre test plus bas.
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await assertPointer(page, 'fin');
    await setTheme(page, theme);
    // Le bouton primaire est encore utilisable AVANT l'échec. Après un non-200,
    // l'invariant de gel le rend indisponible et son survol ne doit rien promettre.
    await retirerPointeur(page);
    const idlePrimary = await background(page, '.composer__send');
    const hoveredPrimary = await hoverAndPaint(page, '.composer__send', `variante primaire en ${theme}`);
    expect(hoveredPrimary, `variante primaire : aucun retour au survol en ${theme}`).not.toBe(idlePrimary);
    await setScenario(page, 'error');
    await ask(page, 'Question en panne');
    await page.getByRole('alert').waitFor();

    const cases: [string, string][] = [
      ['défaut', '.sidenav__new'],
      ['discret', '.failure__actions .button--quiet'],
    ];

    for (const [label, selector] of cases) {
      // Le clic précédent laisse le pointeur SUR le bouton : sans ce retrait,
      // l'état « repos » mesuré serait déjà l'état survolé.
      await retirerPointeur(page);
      const rest = await background(page, selector);
      const hovered = await hoverAndPaint(page, selector, `variante ${label} en ${theme}`);
      expect(hovered, `variante ${label} : aucun retour au survol en ${theme}`).not.toBe(rest);
      // Le survol doit rester opaque : un fond semi-transparent laisserait
      // passer le texte du dessous sur le bouton discret.
      expect(hovered, `variante ${label} : survol transparent`).not.toBe('rgba(0, 0, 0, 0)');
    }
  });
}

test('un bouton momentanément indisponible ne promet rien au survol', async ({ page }) => {
  await page.goto('/');
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await assertPointer(page, 'fin');
  // Pendant une requête simulée, l'envoi passe en aria-disabled : il ne doit
  // PAS s'éclairer au survol, sans quoi l'interface promet une action qu'elle
  // refusera. Témoin positif d'abord : au repos, le survol fonctionne.
  const send = page.locator('.composer__send');
  await retirerPointeur(page);
  const idle = await background(page, '.composer__send');
  expect(
    await hoverAndPaint(page, '.composer__send', 'témoin au repos'),
    'témoin : le survol ne change rien avant même l’indisponibilité',
  ).not.toBe(idle);

  await retirerPointeur(page);
  await page.getByRole('textbox', { name: 'Votre question' }).fill('Question longue');
  // Le clic laisse le pointeur SUR le bouton : c'est exactement la situation
  // réelle où l'utilisateur vient de cliquer et ne bouge pas la souris.
  await send.click();

  // Lecture ATOMIQUE : l'indisponibilité, le survol réel et le fond peint sont
  // relevés dans la même évaluation. Les lire séparément laisserait la latence
  // simulée se terminer entre deux mesures et rendrait le verdict douteux.
  // Le frame rendu vient AVANT le relevé : sans lui, le fond lu serait celui
  // d'avant le survol, et l'absence d'éclairage serait constatée par pure
  // paresse du moteur de rendu plutôt que par la règle CSS.
  await frameRendu(page);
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
  // `prefers-reduced-motion`, LUI, est réellement émulable : c'est une
  // préférence utilisateur, pas une capacité matérielle du pointeur.
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.goto('/');
  const moving = await page
    .locator('.composer__send')
    .evaluate((node) => getComputedStyle(node).transitionDuration);
  // Témoin positif : sans préférence, la transition dure réellement.
  expect(parseFloat(moving)).toBeGreaterThan(0.05);

  await page.emulateMedia({ reducedMotion: 'reduce' });
  const still = await page
    .locator('.composer__send')
    .evaluate((node) => getComputedStyle(node).transitionDuration);
  expect(parseFloat(still)).toBeLessThanOrEqual(0.01);
});

test('le survol n’est pas appliqué sur un appareil sans pointeur fin', async ({ browser }, info) => {
  // Sur écran tactile, un style :hover reste « collé » après le tap. La règle
  // vit donc derrière @media (hover: hover). `hasTouch` est la SEULE commande
  // de cette capacité, et elle se fixe à la création du contexte : d'où deux
  // contextes de même largeur plutôt qu'une bascule sur une page existante.
  // `browser.newContext` n'hérite pas des options du projet : baseURL est
  // reprise de la configuration plutôt que réécrite en dur ici.
  const viewport = { width: 390, height: 844 };
  const baseURL = info.project.use.baseURL;

  async function measure(hasTouch: boolean) {
    const context = await browser.newContext({ viewport, hasTouch, baseURL, reducedMotion: 'reduce' });
    const page = await context.newPage();
    try {
      await page.goto('/');
      const send = page.locator('.composer__send');
      await send.waitFor();
      await assertPointer(page, hasTouch ? 'grossier' : 'fin');
      // Le pointeur est retiré avant la mesure de repos : sinon « repos »
      // serait déjà l'état survolé.
      await retirerPointeur(page);
      const rest = await background(page, '.composer__send');
      // Le garde-fou vaut SURTOUT pour le pointeur grossier : un pointeur qui
      // n'atterrit pas produirait lui aussi un fond inchangé, donc un succès
      // vacant. `:hover` est une pseudo-classe, pas une requête média : elle
      // correspond même sur un contexte tactile.
      const hovered = await hoverAndPaint(page, '.composer__send', `pointeur ${hasTouch ? 'grossier' : 'fin'}`);
      return { rest, hovered };
    } finally {
      await context.close();
    }
  }

  // TÉMOIN POSITIF obligatoire, à largeur identique : avec un pointeur fin, le
  // survol DOIT changer le fond. Sans lui, ce test passerait aussi sur un
  // navigateur où le survol n'existe nulle part — exactement le faux témoignage
  // qu'un binaire « headless shell » produirait.
  const fine = await measure(false);
  expect(fine.hovered, 'témoin : le survol ne marche pas même en pointeur fin').not.toBe(fine.rest);

  const coarse = await measure(true);
  expect(coarse.hovered, 'le survol s’applique malgré un pointeur grossier').toBe(coarse.rest);
});

/**
 * UI-004 — la garde `@media (hover: hover)` protège TOUTES les commandes.
 *
 * Elle n'enveloppait que `.button` : cinq autres familles gardaient un survol
 * collant après un tap, dont la tuile de suggestion qui restait cerclée
 * d'accent. Le test précédent ne regardait que `.composer__send` — un sélecteur
 * trop étroit pour protéger la règle qu'il annonçait.
 */
const COMMANDES: [string, string, 'backgroundColor' | 'borderColor' | 'color'][] = [
  ['navigation', '.sidenav__item:not([aria-current="page"])', 'backgroundColor'],
  ['tuile de suggestion', '.tile', 'borderColor'],
  ['bouton d’envoi', '.composer__send', 'backgroundColor'],
  ['déclencheur de scénario', '.scenario__trigger', 'color'],
];

for (const theme of THEMES) {
  test(`toutes les commandes répondent au survol sur pointeur fin — ${theme}`, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.goto('/');
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await assertPointer(page, 'fin');
    await setTheme(page, theme);

    for (const [label, selector, propriete] of COMMANDES) {
      await retirerPointeur(page);
      const cible = page.locator(selector).first();
      const repos = await cible.evaluate((node, p) => getComputedStyle(node)[p as 'color'], propriete);
      await cible.hover();
      const survol = await cible.evaluate(
        (node, p) =>
          new Promise<string>((resolve) => {
            requestAnimationFrame(() =>
              requestAnimationFrame(() => resolve(getComputedStyle(node)[p as 'color'])),
            );
          }),
        propriete,
      );
      expect(survol, `${label} : aucun retour au survol en ${theme}`).not.toBe(repos);
    }
  });
}

test('aucune commande ne garde un survol collant sur pointeur grossier', async ({ browser }, info) => {
  // Sur écran tactile, un :hover hors garde reste peint après le tap et désigne
  // une commande déjà consommée. Chaque famille est vérifiée, pas seulement
  // l'envoi : c'est l'étroitesse du sélecteur qui avait laissé passer le défaut.
  const baseURL = info.project.use.baseURL;
  const viewport = { width: 1280, height: 900 };

  async function releve(hasTouch: boolean) {
    const context = await browser.newContext({ viewport, hasTouch, baseURL, reducedMotion: 'reduce' });
    const page = await context.newPage();
    try {
      await page.goto('/');
      await page.locator('.composer__send').waitFor();
      await assertPointer(page, hasTouch ? 'grossier' : 'fin');
      const mesures: Record<string, { repos: string; survol: string }> = {};
      for (const [label, selector, propriete] of COMMANDES) {
        await page.mouse.move(0, 0);
        const cible = page.locator(selector).first();
        const repos = await cible.evaluate(
          (node, p) =>
            new Promise<string>((r) =>
              requestAnimationFrame(() => requestAnimationFrame(() => r(getComputedStyle(node)[p as 'color'])))),
          propriete,
        );
        await cible.hover();
        const survol = await cible.evaluate(
          (node, p) =>
            new Promise<string>((r) =>
              requestAnimationFrame(() => requestAnimationFrame(() => r(getComputedStyle(node)[p as 'color'])))),
          propriete,
        );
        mesures[label] = { repos, survol };
      }
      return mesures;
    } finally {
      await context.close();
    }
  }

  // TÉMOIN POSITIF à largeur identique : sur pointeur fin, chaque commande DOIT
  // réagir. Sans lui, un survol mort partout ferait passer ce test.
  const fin = await releve(false);
  for (const [label, { repos, survol }] of Object.entries(fin)) {
    expect(survol, `témoin : ${label} ne réagit pas même en pointeur fin`).not.toBe(repos);
  }

  const grossier = await releve(true);
  for (const [label, { repos, survol }] of Object.entries(grossier)) {
    expect(survol, `${label} : survol appliqué malgré un pointeur grossier`).toBe(repos);
  }
});
