import { expect, test, type Page } from '@playwright/test';
import { setScenario } from './helpers';

/** Toute requête sortante hors du serveur de développement est un échec dur. */
async function failOnExternalRequests(page: Page): Promise<string[]> {
  const external: string[] = [];
  page.on('request', (request) => {
    const url = request.url();
    if (!url.startsWith('http://127.0.0.1:4173') && !url.startsWith('data:') && !url.startsWith('blob:')) {
      external.push(url);
    }
  });
  return external;
}

test('parcours de démonstration : question, réponse fictive, sources', async ({ page }) => {
  const external = await failOnExternalRequests(page);
  await page.goto('/');

  await expect(page.getByRole('heading', { name: /Que souhaitez-vous explorer/ })).toBeVisible();
  await page.getByRole('textbox', { name: 'Votre question' }).fill('Comment fonctionne Hermes ?');
  await page.getByRole('button', { name: 'Envoyer la question' }).click();

  await expect(page.getByText('Comment fonctionne Hermes ?')).toBeVisible();
  await expect(page.getByText(/Réponse de démonstration/)).toBeVisible();
  await page.getByRole('button', { name: /^Source 1 :/ }).click();
  const panel = page.getByRole('complementary', { name: 'Sources de démonstration' });
  await expect(panel).toBeVisible();
  await expect(panel).toContainText('Source fictive · aucune recherche réelle');

  await page.keyboard.press('Escape');
  await expect(panel).toBeHidden();
  // Le focus revient au déclencheur : l'utilisateur clavier ne repart pas du haut.
  await expect(page.getByRole('button', { name: /^Source 1 :/ })).toBeFocused();
  expect(external, `requêtes externes inattendues : ${external.join(', ')}`).toEqual([]);
});

test('abstention et erreur restent deux états distincts', async ({ page }) => {
  await page.goto('/');
  const question = page.getByRole('textbox', { name: 'Votre question' });

  await setScenario(page, 'abstention');
  await question.fill('Question sans preuve');
  await page.getByRole('button', { name: 'Envoyer la question' }).click();
  await expect(page.getByText(/Abstention de démonstration/)).toBeVisible();
  await expect(page.getByRole('button', { name: /^Source 1 :/ })).toHaveCount(0);

  await setScenario(page, 'error');
  await question.fill('Question en panne');
  await page.getByRole('button', { name: 'Envoyer la question' }).click();
  await expect(page.getByRole('alert')).toContainText('Erreur de démonstration');
  // Portée restreinte au DERNIER tour : le fil conserve volontairement le tour
  // d'abstention précédent. C'est la panne qui ne doit pas être présentée comme
  // une abstention, pas l'historique qui doit disparaître.
  const lastTurn = page.locator('.turn').last();
  await expect(lastTurn.locator('.abstention')).toHaveCount(0);
  await expect(lastTurn.getByText(/Abstention de démonstration/)).toHaveCount(0);
  await expect(lastTurn.locator('.failure')).toHaveCount(1);
});

test('navigation au clavier : chaque contrôle est atteignable ET son focus réellement peint', async ({ page }) => {
  await page.goto('/');
  const reachable: string[] = [];
  const invisibleFocus: string[] = [];

  for (let i = 0; i < 24; i += 1) {
    await page.keyboard.press('Tab');
    const described = await page.evaluate(() => {
      const el = document.activeElement as HTMLElement | null;
      if (!el || el === document.body) return null;
      // getComputedStyle reflète les pseudo-classes appliquées, donc la règle
      // :focus-visible réellement en vigueur sur l'élément focalisé au clavier.
      const painted = (node: Element) => {
        const style = getComputedStyle(node);
        const width = parseFloat(style.outlineWidth) || 0;
        return (
          style.outlineStyle !== 'none' &&
          width >= 2 &&
          style.outlineColor !== 'transparent' &&
          !style.outlineColor.includes('rgba(0, 0, 0, 0)')
        );
      };
      // Un champ peut déléguer son indicateur à son cadre (:focus-within) :
      // l'utilisateur voit alors bien le focus, sur un conteneur direct.
      const container = el.closest('.composer__box');
      const style = getComputedStyle(el);
      return {
        tag: el.tagName,
        label: (el.getAttribute('aria-label') ?? el.textContent ?? '').trim().slice(0, 40),
        detail: `${style.outlineStyle} ${style.outlineWidth} ${style.outlineColor}`,
        painted: painted(el) || (container !== null && painted(container)),
        // Un <select> natif conserve son propre indicateur système.
        native: el.tagName === 'SELECT',
      };
    });
    if (!described) continue;
    reachable.push(`${described.tag}:${described.label}`);
    if (!described.painted && !described.native) {
      invisibleFocus.push(`${described.tag}:${described.label} (${described.detail})`);
    }
  }

  expect(reachable.some((item) => item.includes('Accueil'))).toBe(true);
  expect(reachable.some((item) => item.startsWith('TEXTAREA'))).toBe(true);
  expect(reachable.some((item) => item.includes('Envoyer'))).toBe(true);
  expect(reachable.some((item) => item.includes('Nouvelle discussion'))).toBe(true);
  expect(invisibleFocus, `focus clavier non visible sur : ${invisibleFocus.join(' | ')}`).toEqual([]);
});

test('sur mobile, la bascule de navigation est la première cible clavier', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  // Attendre le montage de l'interface : Tab avant le premier rendu n'est pas
  // une mesure du premier contrôle clavier de l'application.
  await expect(page.getByRole('button', { name: 'Afficher la navigation' })).toBeVisible();
  await page.keyboard.press('Tab');
  const label = await page.evaluate(() => document.activeElement?.getAttribute('aria-label') ?? '');
  expect(label).toBe('Afficher la navigation');
});

test('fermer la navigation mobile rend le focus à sa bascule', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  const toggle = page.getByRole('button', { name: 'Afficher la navigation' });
  await toggle.click();
  await page.getByRole('button', { name: /Bibliothèque/ }).focus();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('navigation', { name: 'Navigation principale' })).toBeHidden();
  await expect(toggle).toBeFocused();
});

test('Nouvelle discussion ferme le tiroir mobile et montre la conversation vide', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  await page.getByRole('button', { name: 'Afficher la navigation' }).click();
  await page.getByRole('button', { name: 'Nouvelle discussion' }).click();
  await expect(page.getByRole('navigation', { name: 'Navigation principale' })).toBeHidden();
  await expect(page.getByRole('status')).toContainText('Conversation vide');
});

test('l’en-tête mobile reste compact et la marque reste lisible', async ({ page }) => {
  // Un en-tête qui déborde sur trois lignes mange l'écran utile : la marque et
  // la commande d'apparence doivent partager la première ligne. Et la marque,
  // elle, ne doit JAMAIS disparaître : c'est le seul repère d'identité.
  for (const width of [320, 360, 390, 430]) {
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/');
    const header = await page.locator('.header').boundingBox();
    const brand = await page.locator('.header__brand').boundingBox();
    const appearance = await page.locator('.segmented').boundingBox();
    expect(header, `en-tête introuvable à ${width}px`).not.toBeNull();
    // Deux lignes au plus : hauteur d'en-tête ≤ 2 × hauteur de référence (64 px).
    expect(header!.height, `en-tête sur plus de deux lignes à ${width}px`).toBeLessThanOrEqual(128);
    // Marque et commande sur la même ligne : leurs bandes verticales se croisent.
    const sameRow = Math.abs(brand!.y - appearance!.y) < Math.max(brand!.height, appearance!.height);
    expect(sameRow, `marque et apparence sur deux lignes à ${width}px`).toBe(true);

    // Le sigle HERMES est peint, pas seulement présent dans le DOM.
    const wordmark = page.locator('.header__wordmark');
    await expect(wordmark, `sigle masqué à ${width}px`).toBeVisible();
    const box = await wordmark.boundingBox();
    expect(box!.width, `sigle illisible à ${width}px`).toBeGreaterThanOrEqual(40);
    // Le symbole est un SVG local, pas un caractère typographique de secours.
    await expect(page.locator('.header__mark')).toBeVisible();
    expect(await page.locator('.header__mark .mark__ray').count()).toBe(8);
  }
});

test('le tiroir fermé n’est ni focalisable ni exposé aux lecteurs d’écran', async ({ page }) => {
  // aria-expanded="false" doit correspondre à la réalité : des commandes hors
  // champ mais focalisables piégeraient l'utilisateur clavier dans le vide.
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');

  const navItem = page.getByRole('button', { name: /Bibliothèque/ });
  await expect(navItem).toBeHidden();
  await expect(page.getByRole('button', { name: 'Afficher la navigation' })).toHaveAttribute('aria-expanded', 'false');

  // Aucune touche Tab ne doit poser le focus dans le tiroir fermé.
  const visited: string[] = [];
  for (let i = 0; i < 14; i += 1) {
    await page.keyboard.press('Tab');
    visited.push(await page.evaluate(() => {
      const el = document.activeElement as HTMLElement | null;
      if (!el) return '';
      return el.closest('.app__nav') ? `DANS LE TIROIR: ${(el.textContent ?? '').trim().slice(0, 30)}` : '';
    }));
  }
  expect(visited.filter(Boolean), 'le tiroir fermé reste focalisable').toEqual([]);

  // Une fois ouvert, il redevient accessible.
  await page.getByRole('button', { name: 'Afficher la navigation' }).click();
  await expect(page.getByRole('button', { name: /Bibliothèque/ })).toBeVisible();
});

test('la bascule de navigation n’apparaît que sur petit écran', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto('/');
  await expect(page.getByRole('button', { name: 'Afficher la navigation' })).toBeHidden();
  await expect(page.getByRole('navigation', { name: 'Navigation principale' })).toBeVisible();

  await page.setViewportSize({ width: 390, height: 844 });
  const toggle = page.getByRole('button', { name: 'Afficher la navigation' });
  await expect(toggle).toBeVisible();
  await toggle.click();
  await expect(page.getByRole('navigation', { name: 'Navigation principale' })).toBeInViewport();
});

test('la colonne de conversation reste lisible quand les sources sont ouvertes', async ({ page }) => {
  // Garde contre l'écrasement : une grille à trois colonnes sur un écran étroit
  // ne doit pas réduire le fil de conversation à une bande illisible.
  for (const width of [768, 1024, 1280, 1920]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto('/');
    await page.getByRole('textbox', { name: 'Votre question' }).fill('Comment Hermes relie-t-il mes documents ?');
    await page.getByRole('button', { name: 'Envoyer la question' }).click();
    await page.getByRole('button', { name: /^Source 1 :/ }).click();
    await expect(page.getByRole('complementary', { name: 'Sources de démonstration' })).toBeVisible();

    const main = await page.locator('.app__main').boundingBox();
    expect(main, `zone principale introuvable à ${width}px`).not.toBeNull();
    expect(main!.width, `fil de conversation écrasé à ${width}px`).toBeGreaterThanOrEqual(360);
  }
});

test('les cibles tactiles interactives respectent 44 × 44 px CSS', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  // Exigence produit (au-delà du minimum WCAG 2.2 AA de 24 px) : la mesure doit
  // donc porter sur les DEUX dimensions, sinon elle ne vérifie pas la règle.
  const undersized = await page.evaluate(() => {
    // Les boutons radio natifs comptent aussi : ils portent le clic du contrôle
    // d'apparence. Les omettre laisserait passer trois cibles trop petites.
    const items = [...document.querySelectorAll('button, select, input[type="radio"], [role="button"]')];
    return items
      .filter((el) => (el as HTMLElement).offsetParent !== null)
      .filter((el) => !el.classList.contains('app__scrim') && !el.classList.contains('sources__scrim'))
      // La citation en ligne est volontairement petite : elle vit dans une
      // phrase. Sa zone d'activation est élargie par un pseudo-élément, mesuré
      // par le test dédié « zone d'activation des citations ».
      .filter((el) => !el.classList.contains('citation'))
      .map((el) => ({ label: (el.textContent ?? el.getAttribute('aria-label') ?? '').trim().slice(0, 30), box: el.getBoundingClientRect() }))
      .filter((item) => item.box.height < 44 || item.box.width < 44)
      .map((item) => `${item.label} ${Math.round(item.box.width)}x${Math.round(item.box.height)}`);
  });
  expect(undersized, `cibles trop petites : ${undersized.join(' | ')}`).toEqual([]);
});

test('la zone d’activation des citations atteint 24 px, minimum WCAG 2.2', async ({ page }) => {
  // Exception assumée à la règle produit des 44 px : une citation est un
  // élément en ligne dans une phrase ; l'agrandir déformerait l'interlignage.
  // Le minimum WCAG 2.2 AA (24 px) reste exigé, et il est mesuré, pas supposé.
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  await page.getByRole('textbox', { name: 'Votre question' }).fill('Question avec citation');
  await page.getByRole('button', { name: 'Envoyer la question' }).click();
  const citation = page.getByRole('button', { name: /^Source 1 :/ });
  await expect(citation).toBeVisible();
  const hit = await citation.evaluate((node) => {
    const target = node.getBoundingClientRect();
    const extra = getComputedStyle(node, '::after');
    const inset = (value: string) => Math.abs(parseFloat(value) || 0);
    return {
      width: target.width + inset(extra.left) + inset(extra.right),
      height: target.height + inset(extra.top) + inset(extra.bottom),
    };
  });
  expect(hit.height).toBeGreaterThanOrEqual(24);
  expect(hit.width).toBeGreaterThanOrEqual(24);
});
