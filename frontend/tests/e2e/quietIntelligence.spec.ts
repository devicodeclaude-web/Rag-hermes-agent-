import { expect, test } from '@playwright/test';
import { ask, setScenario, setTheme } from './helpers';

/**
 * Contrôles ajoutés par la tranche v0.2. Chacun verrouille un défaut constaté
 * en REGARDANT les captures, pas un comportement supposé.
 */

test('toutes les suggestions sont atteignables, y compris à 320 px', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 568 });
  await page.goto('/');

  const tiles = page.getByRole('list', { name: 'Suggestions de démonstration' }).getByRole('button');
  await expect(tiles).toHaveCount(4);

  // Chaque suggestion doit pouvoir être amenée à l'écran et actionnée. Une
  // tuile présente dans le DOM mais hors de toute zone défilable est un leurre.
  for (let index = 0; index < 4; index += 1) {
    const tile = tiles.nth(index);
    await tile.scrollIntoViewIfNeeded();
    await expect(tile, `suggestion ${index + 1} non visible à 320 px`).toBeInViewport();
    const box = await tile.boundingBox();
    expect(box!.height, `suggestion ${index + 1} trop basse`).toBeGreaterThanOrEqual(44);
  }

  // Et au clavier : chaque suggestion reçoit réellement le focus. On parcourt
  // assez de tabulations pour boucler, puis on compare l'ENSEMBLE atteint —
  // compter les passages compterait aussi les tours de boucle.
  const focused = new Set<string>();
  for (let i = 0; i < 20; i += 1) {
    await page.keyboard.press('Tab');
    const label = await page.evaluate(() => {
      const el = document.activeElement as HTMLElement | null;
      return el?.classList.contains('tile') ? (el.textContent ?? '').trim() : '';
    });
    if (label) focused.add(label);
  }
  expect([...focused].sort()).toEqual(
    ['Analyser un document', 'Explorer mes connaissances', 'Préparer une synthèse', 'Rédiger une note'].sort(),
  );
});

test('la réponse se lit comme un texte, pas comme une carte', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto('/');
  await ask(page, 'Comment Hermes relie-t-il mes documents ?');
  await expect(page.locator('.answer')).toBeVisible();

  const style = await page.locator('.answer').evaluate((node) => {
    const computed = getComputedStyle(node);
    const page_ = getComputedStyle(document.body);
    return {
      borderTop: computed.borderTopWidth,
      borderLeft: computed.borderLeftWidth,
      background: computed.backgroundColor,
      pageBackground: page_.backgroundColor,
    };
  });
  expect(style.borderTop).toBe('0px');
  expect(style.borderLeft).toBe('0px');
  // Pas de fond propre : soit transparent, soit exactement le fond de page.
  expect(['rgba(0, 0, 0, 0)', style.pageBackground]).toContain(style.background);

  // Témoin positif : l'abstention, elle, A un cadre — les deux états restent
  // visuellement distincts, sinon ce test passerait aussi sur une page vide.
  await setScenario(page, 'abstention');
  await ask(page, 'Question sans preuve');
  const abstention = page.locator('.abstention');
  await expect(abstention).toBeVisible();
  expect(await abstention.evaluate((node) => getComputedStyle(node).borderTopStyle)).toBe('dashed');
});

test('panne et abstention ne se ressemblent pas', async ({ page }) => {
  await page.goto('/');
  await setScenario(page, 'error');
  await ask(page, 'Question en panne');
  const failure = page.locator('.failure');
  await expect(failure).toHaveAttribute('role', 'alert');
  const failureStyle = await failure.evaluate((node) => getComputedStyle(node).borderTopStyle);
  expect(failureStyle).toBe('solid');
  // Aucun rejeu dans un contexte dont le commit serveur n'est pas prouvé absent.
  await expect(page.getByRole('button', { name: 'Réessayer cette question' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Envoyer la question' })).toHaveAttribute('aria-disabled', 'true');
  await expect(page.getByRole('button', { name: 'Reformuler cette question' })).toBeEnabled();

  // « Reformuler » remet vraiment la question dans le champ et lui rend le focus.
  await page.getByRole('button', { name: 'Reformuler cette question' }).click();
  await expect(page.getByRole('textbox', { name: 'Votre question' })).toBeFocused();
  await expect(page.getByRole('textbox', { name: 'Votre question' })).toHaveValue('Question en panne');
});

test('le composer au repos laisse l’écran à la conversation sur mobile', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  const composer = await page.locator('.composer').boundingBox();
  // Avant la tranche v0.2 le composer occupait près d'un tiers de l'écran à
  // 390 px (textarea deux lignes + sélecteur + bouton texte sur deux lignes).
  expect(composer!.height, 'composer trop haut au repos').toBeLessThanOrEqual(844 * 0.22);

  // Et il grandit réellement quand on écrit plusieurs lignes.
  const input = page.getByRole('textbox', { name: 'Votre question' });
  const before = (await input.boundingBox())!.height;
  await input.fill('une\ndeux\ntrois\nquatre');
  const after = (await input.boundingBox())!.height;
  expect(after, 'la zone de saisie ne grandit pas').toBeGreaterThan(before);
});

test('une conversation longue reste lisible et sans débordement', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  for (const [index, question] of [
    'Première question de démonstration',
    'Deuxième question, nettement plus longue, pour éprouver le retour à la ligne du fil',
    'Troisième question',
  ].entries()) {
    await ask(page, question);
    await expect(page.locator('.turn').nth(index).locator('.answer')).toBeVisible();
  }
  await expect(page.locator('.turn')).toHaveCount(3);
  expect(await page.locator('.turn .answer').count(), 'chaque tour doit avoir sa réponse avant la capture').toBe(3);

  // Fixtures multilingues et à sources multiples réellement rendues.
  await expect(page.getByText(/Auf Deutsch/)).toBeVisible();
  await expect(page.getByRole('button', { name: /^Source 3 :/ })).toBeVisible();

  const overflow = await page.evaluate(() => ({
    scroll: document.documentElement.scrollWidth,
    client: document.documentElement.clientWidth,
  }));
  expect(overflow.scroll).toBeLessThanOrEqual(overflow.client + 1);
});

test('deux soumissions synchrones ne créent pas de question orpheline', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('textbox', { name: 'Votre question' }).fill('Question unique');
  await page.evaluate(() => {
    const form = document.querySelector('form.composer');
    if (!form) throw new Error('composer absent');
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  });
  await expect(page.locator('.turn')).toHaveCount(1);
  await expect(page.locator('.turn').first().locator('.answer')).toBeVisible();
  await expect(page.locator('.turn').first()).not.toHaveAttribute('aria-busy', 'true');
  await ask(page, 'Question suivante');
  await expect(page.locator('.turn')).toHaveCount(2);
});

test('une citation mobile amène la source ciblée dans le panneau visible', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 568 });
  await page.goto('/');
  for (const [index, question] of ['Première question', 'Deuxième question'].entries()) {
    await ask(page, question);
    await expect(page.locator('.turn').nth(index).locator('.answer')).toBeVisible();
  }
  await page.getByRole('button', { name: /^Source 3 :/ }).click();
  const current = page.locator('.sources__card--current');
  await expect(current).toHaveCount(1);
  const position = await current.evaluate((card) => {
    const panel = card.closest('.sources');
    if (!panel) throw new Error('panneau absent');
    const item = card.getBoundingClientRect();
    const viewport = panel.getBoundingClientRect();
    return { top: item.top, bottom: item.bottom, visibleTop: viewport.top, visibleBottom: viewport.bottom };
  });
  expect(position.top).toBeGreaterThanOrEqual(position.visibleTop);
  expect(position.bottom).toBeLessThanOrEqual(position.visibleBottom);
});

for (const width of [320, 360, 390, 430, 768, 1024, 1440, 1920]) {
  test(`source 3 et fermeture restent simultanément visibles à ${width} px`, async ({ page }) => {
    const height = width <= 430 ? 568 : 900;
    await page.setViewportSize({ width, height });
    await page.goto('/');
    for (const [index, question] of ['Première question', 'Deuxième question'].entries()) {
      await ask(page, question);
      await expect(page.locator('.turn').nth(index).locator('.answer')).toBeVisible();
    }
    await page.getByRole('button', { name: /^Source 3 :/ }).click();
    const panel = page.getByRole('complementary', { name: 'Sources de démonstration' });
    const card = panel.locator('.sources__card--current');
    const close = panel.getByRole('button', { name: 'Fermer les sources' });
    await expect(card).toHaveCount(1);
    await expect(panel).toBeFocused();
    const geometry = await panel.evaluate((node) => {
      const bounds = node.getBoundingClientRect();
      const rect = (selector: string) => {
        const element = node.querySelector(selector);
        if (!element) throw new Error(`élément absent : ${selector}`);
        const box = element.getBoundingClientRect();
        return { top: box.top, bottom: box.bottom, left: box.left, right: box.right };
      };
      return { bounds: { top: bounds.top, bottom: bounds.bottom }, card: rect('.sources__card--current'), head: rect('.sources__head'), close: rect('.sources__close'), viewportHeight: innerHeight, viewportWidth: innerWidth };
    });
    for (const [name, box] of [['carte', geometry.card], ['en-tête', geometry.head], ['fermeture', geometry.close]] as const) {
      expect(box.top, `${name} au-dessus du tiroir à ${width} px`).toBeGreaterThanOrEqual(geometry.bounds.top - 1);
      expect(box.bottom, `${name} sous le tiroir à ${width} px`).toBeLessThanOrEqual(geometry.bounds.bottom + 1);
      expect(box.top, `${name} hors écran à ${width} px`).toBeGreaterThanOrEqual(-1);
      expect(box.bottom, `${name} hors écran à ${width} px`).toBeLessThanOrEqual(geometry.viewportHeight + 1);
      expect(box.left, `${name} hors écran à ${width} px`).toBeGreaterThanOrEqual(-1);
      expect(box.right, `${name} hors écran à ${width} px`).toBeLessThanOrEqual(geometry.viewportWidth + 1);
    }
    expect(geometry.head.bottom, 'la carte ne doit pas recouvrir l’en-tête').toBeLessThanOrEqual(geometry.card.top + 1);
    await close.focus();
    await expect(close).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(panel).toHaveCount(0);
    await expect(page.getByRole('button', { name: /^Source 3 :/ })).toBeFocused();
  });
}

test('le tiroir de sources mobile garde le focus jusqu’à sa fermeture', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 568 });
  await page.goto('/');
  await ask(page, 'Citation avec sources');
  await page.getByRole('button', { name: /^Source 1 :/ }).click();
  const panel = page.getByRole('complementary', { name: 'Sources de démonstration' });
  await expect(panel).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(page.getByRole('button', { name: 'Fermer les sources' })).toBeFocused();
  await page.keyboard.press('Tab');
  expect(await page.evaluate(() => document.activeElement?.closest('.sources') !== null)).toBe(true);
  await page.keyboard.press('Escape');
  await expect(panel).toHaveCount(0);
  await expect(page.getByRole('button', { name: /^Source 1 :/ })).toBeFocused();
});

test('à fort grossissement, la page ne déborde pas horizontalement', async ({ page }) => {
  // Équivalent d'un zoom navigateur : la page est rendue deux fois plus grande
  // dans le même cadre. WCAG 1.4.10 exige que le contenu reste utilisable sans
  // défilement horizontal.
  await page.setViewportSize({ width: 768, height: 900 });
  await page.goto('/');
  await ask(page, 'Question au zoom');
  await expect(page.locator('.answer')).toBeVisible();
  await page.evaluate(() => {
    document.documentElement.style.zoom = '2';
  });
  const overflow = await page.evaluate(() => ({
    scroll: document.documentElement.scrollWidth,
    client: document.documentElement.clientWidth,
  }));
  expect(overflow.scroll, 'débordement horizontal au zoom 200 %').toBeLessThanOrEqual(overflow.client + 1);
});

test('la ponctuation reste collée à la citation qui la précède', async ({ page }) => {
  // Défaut trouvé en REGARDANT une capture : « …passage précis  1  . » — la
  // marge droite du bouton détachait le point de la citation, ce qu'aucun test
  // d'accessibilité ou de débordement ne pouvait voir.
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto('/');
  await ask(page, 'Question avec citation suivie d’un point');
  const citation = page.getByRole('button', { name: /^Source 1 :/ });
  await expect(citation).toBeVisible();

  const gap = await citation.evaluate((node) => {
    const next = node.nextSibling as HTMLElement | null;
    if (!next) return null;
    const range = document.createRange();
    range.selectNodeContents(next);
    return range.getBoundingClientRect().left - node.getBoundingClientRect().right;
  });
  expect(gap, 'pas de nœud de texte après la citation').not.toBeNull();
  // Un espace typographique normal fait ~4 px ; au-delà, la ponctuation flotte.
  expect(gap!, 'ponctuation détachée de la citation').toBeLessThanOrEqual(2);
});

test('aucun libellé de navigation n’est tronqué par des points de suspension', async ({ page }) => {
  // « Confidentialité » s'affichait « Confidential… » : la colonne de 248 px
  // suffit si le libellé a le droit de passer à la ligne.
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto('/');
  const clipped = await page.evaluate(() =>
    [...document.querySelectorAll('.sidenav__label')]
      .filter((node) => node.scrollWidth > node.clientWidth + 1)
      .map((node) => (node.textContent ?? '').trim()),
  );
  expect(clipped, `libellés tronqués : ${clipped.join(', ')}`).toEqual([]);
});

test('le symbole Hermes est un SVG local, à huit rayons, dans les deux thèmes', async ({ page }) => {
  await page.goto('/');
  for (const theme of ['obsidian', 'porcelain'] as const) {
    await setTheme(page, theme);
    const hero = page.locator('.welcome__mark');
    await expect(hero).toBeVisible();
    expect(await hero.locator('.mark__ray').count()).toBe(8);
    expect(await hero.locator('.mark__ring').count()).toBe(2);
    expect(await hero.locator('.mark__core').count()).toBe(1);
    // Rien n'est chargé depuis l'extérieur : pas d'<img>, pas de <use href>.
    expect(await hero.locator('image, use').count()).toBe(0);
    const color = await hero.evaluate((node) => getComputedStyle(node).color);
    expect(color, `symbole sans couleur d'accent en ${theme}`).not.toBe('rgb(0, 0, 0)');
  }
});

test('prefers-reduced-motion neutralise l’animation du symbole', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.goto('/');
  const rings = page.locator('.welcome__mark .mark__rings');
  const moving = await rings.evaluate((node) => getComputedStyle(node).animationDuration);
  // Témoin positif : sans préférence, l'animation dure bien plusieurs secondes.
  expect(parseFloat(moving)).toBeGreaterThan(1);

  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.reload();
  const still = await page
    .locator('.welcome__mark .mark__rings')
    .evaluate((node) => getComputedStyle(node).animationDuration);
  expect(parseFloat(still)).toBeLessThanOrEqual(0.01);
});
