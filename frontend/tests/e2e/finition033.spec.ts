import { expect, test } from '@playwright/test';
import { ask } from './helpers';

async function threeReplies(page: import('@playwright/test').Page) {
  for (const [index, question] of ['Première question', 'Deuxième question', 'Troisième question'].entries()) {
    await ask(page, question);
    await expect(page.locator('.turn').nth(index).locator('.answer')).toBeVisible();
  }
}

test('la réponse multilingue emploie les polices locales et isole les passages RTL', async ({ page }) => {
  const external: string[] = [];
  page.on('request', (request) => {
    if (!request.url().startsWith('http://127.0.0.1:4173/')) external.push(request.url());
  });
  await page.goto('/');
  await threeReplies(page);
  const japanese = page.locator('.turn').nth(2).locator('.answer__body [lang="ja"]');
  const arabic = page.locator('.turn').nth(2).locator('.answer__body [lang="ar"]');
  await expect(japanese).toContainText('日本語');
  await expect(arabic).toContainText('العربية');
  await expect(arabic).toHaveAttribute('dir', 'rtl');
  await expect(arabic.getByRole('button', { name: /^Source 2 :/ })).toBeVisible();
  await arabic.getByRole('button', { name: /^Source 2 :/ }).click();
  await expect(page.locator('.sources__card--current')).toContainText('document-demo-ml-2');
  await expect(page.locator('.sources__card--current')).toContainText('https://exemple.test/demo/ml/2');
  await page.getByRole('button', { name: 'Fermer les sources' }).click();
  await expect(arabic.getByRole('button', { name: /^Source 2 :/ })).toBeFocused();
  const faces = await page.evaluate(async () => {
    await document.fonts.ready;
    return [...document.fonts].filter((face) => face.status === 'loaded').map((face) => face.family);
  });
  expect(faces).toContain('Noto Sans JP Local');
  expect(faces).toContain('Noto Sans Arabic Local');
  expect(external).toEqual([]);
});

test('un échec gèle le composer ; seule Nouvelle discussion ouvre un contexte indépendant', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: /Scénario de démonstration/ }).click();
  await page.getByRole('radio', { name: 'Erreur fictive' }).click();
  await ask(page, 'Première question en erreur');
  await expect(page.getByRole('alert')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Réessayer cette question' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Envoyer la question' })).toHaveAttribute('aria-disabled', 'true');
  await page.getByRole('button', { name: 'Nouvelle discussion' }).click();
  await page.getByRole('button', { name: /Scénario de démonstration/ }).click();
  await page.getByRole('radio', { name: 'Réponse fictive' }).click();
  await ask(page, 'Deuxième question répondue');
  await expect(page.locator('.turn').first().locator('.answer')).toBeVisible();
  await expect(page.locator('.turn')).toHaveCount(1);
  await expect(page.getByRole('button', { name: 'Envoyer la question' })).toHaveAttribute('aria-disabled', 'false');
});

test('polices différées : aucun téléchargement avant le fil multilingue et assets locaux réussis', async ({ page }) => {
  const fonts: { url: string; status: number }[] = [];
  page.on('response', (response) => {
    if (response.url().endsWith('.woff2')) fonts.push({ url: response.url(), status: response.status() });
  });
  await page.goto('/');
  for (const [index, question] of ['Première question', 'Deuxième question'].entries()) {
    await ask(page, question);
    await expect(page.locator('.turn').nth(index).locator('.answer')).toBeVisible();
  }
  expect(fonts, 'les fontes ne sont pas nécessaires aux deux premières réponses').toEqual([]);
  await ask(page, 'Troisième question');
  await expect(page.locator('.turn').nth(2).locator('[lang="ja"]')).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
  expect(fonts).toHaveLength(2);
  expect(fonts.map(({ status }) => status)).toEqual([200, 200]);
  expect(fonts.every(({ url }) => url.startsWith('http://127.0.0.1:4173/'))).toBe(true);
});

test('bornes du rail 681–848 et retour desktop à 849 px', async ({ page }) => {
  await page.setViewportSize({ width: 680, height: 900 });
  await page.goto('/');
  await expect(page.getByRole('button', { name: 'Afficher la navigation' })).toBeVisible();
  for (const width of [681, 768, 848, 849]) {
    await page.setViewportSize({ width, height: 900 });
    const nav = (await page.locator('.app__nav').boundingBox())!;
    const main = (await page.locator('.app__main').boundingBox())!;
    const expected = width <= 848 ? 72 : 248;
    expect(nav.width, `navigation à ${width}px`).toBe(expected);
    expect(main.width, `lecture à ${width}px`).toBe(width - expected);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width + 1);
    if (width <= 848) {
      await expect(page.getByRole('button', { name: 'Développer la navigation' })).toBeVisible();
      await expect(page.getByRole('button', { name: /Confidentialité/ })).toHaveAccessibleName('Confidentialité · démo');
    }
  }
});

test('navigation tablette lisible sans survol : rail, expansion, sources et resize', async ({ page }) => {
  await page.setViewportSize({ width: 768, height: 900 });
  await page.goto('/');
  const nav = page.locator('.app__nav');
  const main = page.locator('.app__main');
  expect((await nav.boundingBox())!.width).toBe(72);
  expect((await main.boundingBox())!.width).toBe(696);
  const expand = page.locator('.sidenav__expand');
  await expect(expand).toHaveAccessibleName('Développer la navigation');
  await expect(expand).toBeVisible();
  await expect(expand).not.toHaveAttribute('aria-expanded');
  await expect(expand).not.toHaveAttribute('aria-controls');
  const menuBounds = (await expand.boundingBox())!;
  const railBounds = (await nav.boundingBox())!;
  expect(menuBounds.x).toBeGreaterThanOrEqual(railBounds.x);
  expect(menuBounds.x + menuBounds.width).toBeLessThanOrEqual(railBounds.x + railBounds.width);
  expect(await expand.evaluate((node) => node.scrollWidth)).toBeLessThanOrEqual(menuBounds.width);
  const privacy = page.getByRole('button', { name: /Confidentialité/ });
  await expect(privacy).toBeVisible();
  const labels = await nav.locator('.sidenav__item, .sidenav__new').all();
  for (const control of labels) {
    const box = (await control.boundingBox())!;
    expect(box.width).toBeGreaterThanOrEqual(44);
    expect(box.height).toBeGreaterThanOrEqual(44);
  }
  await expand.focus();
  await expect(expand).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(expand).toBeFocused();
  await expect(expand).toHaveAccessibleName('Réduire la navigation');
  await expect(expand).not.toHaveAttribute('aria-expanded');
  expect((await nav.boundingBox())!.width).toBe(248);
  await ask(page, 'Question tablette');
  await page.getByRole('button', { name: /^Source 1 :/ }).click();
  await expect(page.getByRole('complementary', { name: 'Sources de démonstration' })).toBeVisible();
  await page.getByRole('button', { name: 'Fermer les sources' }).click();
  await page.setViewportSize({ width: 1024, height: 900 });
  expect((await nav.boundingBox())!.width).toBe(248);
  await page.setViewportSize({ width: 768, height: 900 });
  await expect(page.locator('.turn')).toHaveCount(1);
  await expect(page.locator('.turn .answer')).toBeVisible();
});

test('rail tablette tactile : libellés, cibles et tiroir mobile après resize', async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 768, height: 900 }, hasTouch: true });
  const page = await context.newPage();
  await page.goto('/');
  const rail = page.locator('.app__nav');
  await expect(rail.getByText('Confid.', { exact: true })).toBeVisible();
  await expect(rail.getByText('démo', { exact: true })).toHaveCount(5);
  await page.getByRole('button', { name: /Confidentialité/ }).click();
  await expect(page.getByRole('main')).toContainText('Écran de démonstration');
  await page.getByRole('button', { name: 'Développer la navigation' }).click();
  expect((await rail.boundingBox())!.width).toBe(248);
  await page.setViewportSize({ width: 390, height: 568 });
  await page.getByRole('button', { name: 'Afficher la navigation' }).click();
  await expect(rail).toHaveAttribute('role', 'dialog');
  await page.keyboard.press('Escape');
  await expect(rail).not.toHaveAttribute('role', 'dialog');
  await context.close();
});

test('lecture éditoriale et états restent distincts sans dépendre de la couleur', async ({ page }) => {
  await page.goto('/');
  await threeReplies(page);
  const body = page.locator('.turn').nth(1).locator('.answer__body');
  const metrics = await body.evaluate((node) => {
    const paragraphs = [...node.querySelectorAll('p')];
    const a = paragraphs[0]!.getBoundingClientRect();
    const b = paragraphs[1]!.getBoundingClientRect();
    return { gap: b.top - a.bottom, lineHeight: parseFloat(getComputedStyle(paragraphs[0]!).lineHeight),
      fontSize: parseFloat(getComputedStyle(paragraphs[0]!).fontSize) };
  });
  expect(metrics.gap).toBeGreaterThanOrEqual(16);
  expect(metrics.lineHeight / metrics.fontSize).toBeGreaterThanOrEqual(1.7);
  await page.getByRole('button', { name: /Scénario de démonstration/ }).click();
  await page.getByRole('radio', { name: 'Erreur fictive' }).click();
  await ask(page, 'Question en panne');
  await expect(page.getByRole('alert').getByText('Erreur', { exact: true })).toBeVisible();
  expect(await page.locator('.failure').evaluate((node) => getComputedStyle(node).borderLeftStyle)).toBe('solid');
  // L'issue non-200 gèle cette discussion : l'abstention suivante exige une
  // nouvelle discussion explicite, sans tenter un second ask dans l'ancienne.
  await page.getByRole('button', { name: 'Nouvelle discussion' }).click();
  await page.getByRole('button', { name: /Scénario de démonstration/ }).click();
  await page.getByRole('radio', { name: 'Abstention fictive' }).click();
  await ask(page, 'Question sans preuve');
  await expect(page.locator('.abstention__tag')).toHaveText('Abstention');
  expect(await page.locator('.abstention').evaluate((node) => getComputedStyle(node).borderTopStyle)).toBe('dashed');
});

test('focus du composer est net sans double contour séparé', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('textbox', { name: 'Votre question' }).focus();
  const style = await page.locator('.composer__box').evaluate((node) => {
    const css = getComputedStyle(node);
    return { width: css.outlineWidth, style: css.outlineStyle, offset: css.outlineOffset };
  });
  expect(style.width).toBe('2px');
  expect(style.style).toBe('solid');
  expect(style.offset).toBe('-2px');
});

for (const width of [320, 360, 390, 430]) {
  test(`composer et avertissements restent accessibles avec viewport raccourci à ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 568 });
    await page.goto('/');
    await page.getByRole('textbox', { name: 'Votre question' }).focus();
    const composer = (await page.locator('.composer').boundingBox())!;
    expect(composer.y + composer.height).toBeLessThanOrEqual(568);
    expect(composer.y).toBeGreaterThan(88);
    await expect(page.getByText('Démonstration · aucun moteur connecté')).toBeVisible();
    await expect(page.getByText('Réponses simulées · aucune requête réseau')).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth))
      .toBeLessThanOrEqual(width + 1);
    const tiles = page.locator('.tile');
    for (let i = 0; i < 4; i += 1) {
      await tiles.nth(i).scrollIntoViewIfNeeded();
      await expect(tiles.nth(i)).toBeInViewport();
    }
  });
}

for (const [width, visibleTiles] of [[320, 3], [360, 4]] as const) {
  test(`accueil ${width} px : ${visibleTiles} suggestions entières sans sacrifier la confidentialité`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/');
    const scroll = (await page.locator('.home__scroll').boundingBox())!;
    const last = (await page.locator('.tile').nth(visibleTiles - 1).boundingBox())!;
    expect(last.y + last.height, 'suggestion tronquée sous le composer').toBeLessThanOrEqual(scroll.y + scroll.height - 4);
    for (const tile of await page.locator('.tile').all()) {
      const bounds = (await tile.boundingBox())!;
      expect(bounds.width).toBeGreaterThanOrEqual(44);
      expect(bounds.height).toBeGreaterThanOrEqual(44);
    }
    await expect(page.getByText('Démonstration · aucun moteur connecté')).toBeVisible();
    await expect(page.getByText('Réponses simulées · aucune requête réseau')).toBeVisible();
  });
}
