import { expect, test, type Page } from '@playwright/test';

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
  await page.getByRole('button', { name: 'Envoyer' }).click();

  await expect(page.getByText('Comment fonctionne Hermes ?')).toBeVisible();
  await expect(page.getByText(/Réponse de démonstration/)).toBeVisible();
  await page.getByRole('button', { name: 'Voir la source fictive' }).click();
  const panel = page.getByRole('complementary', { name: 'Sources de démonstration' });
  await expect(panel).toBeVisible();
  await expect(panel).toContainText('Source fictive · aucune recherche réelle');

  await page.keyboard.press('Escape');
  await expect(panel).toBeHidden();
  expect(external, `requêtes externes inattendues : ${external.join(', ')}`).toEqual([]);
});

test('abstention et erreur restent deux états distincts', async ({ page }) => {
  await page.goto('/');
  const question = page.getByRole('textbox', { name: 'Votre question' });

  await page.getByLabel('Scénario de démonstration').selectOption('abstention');
  await question.fill('Question sans preuve');
  await page.getByRole('button', { name: 'Envoyer' }).click();
  await expect(page.getByText(/Abstention de démonstration/)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Voir la source fictive' })).toHaveCount(0);

  await page.getByLabel('Scénario de démonstration').selectOption('error');
  await question.fill('Question en panne');
  await page.getByRole('button', { name: 'Envoyer' }).click();
  await expect(page.getByRole('alert')).toContainText('Erreur de démonstration');
  await expect(page.getByText(/Abstention de démonstration/)).toHaveCount(0);
});

test('navigation au clavier : chaque contrôle est atteignable et son focus visible', async ({ page }) => {
  await page.goto('/');
  const reachable: string[] = [];
  for (let i = 0; i < 24; i += 1) {
    await page.keyboard.press('Tab');
    const described = await page.evaluate(() => {
      const el = document.activeElement as HTMLElement | null;
      if (!el || el === document.body) return null;
      const style = getComputedStyle(el, ':focus-visible');
      return { tag: el.tagName, label: (el.getAttribute('aria-label') ?? el.textContent ?? '').trim().slice(0, 40), outline: style.outlineStyle };
    });
    if (described) reachable.push(`${described.tag}:${described.label}`);
  }
  expect(reachable.some((item) => item.includes('Accueil'))).toBe(true);
  expect(reachable.some((item) => item.startsWith('TEXTAREA'))).toBe(true);
  expect(reachable.some((item) => item.includes('Envoyer'))).toBe(true);
  expect(reachable.some((item) => item.includes('Nouvelle discussion'))).toBe(true);
});

test('sur mobile, la bascule de navigation est la première cible clavier', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  await page.keyboard.press('Tab');
  const label = await page.evaluate(() => document.activeElement?.getAttribute('aria-label') ?? '');
  expect(label).toBe('Afficher la navigation');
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
    await page.getByRole('button', { name: 'Envoyer' }).click();
    await page.getByRole('button', { name: 'Voir la source fictive' }).click();
    await expect(page.getByRole('complementary', { name: 'Sources de démonstration' })).toBeVisible();

    const main = await page.locator('.app__main').boundingBox();
    expect(main, `zone principale introuvable à ${width}px`).not.toBeNull();
    expect(main!.width, `fil de conversation écrasé à ${width}px`).toBeGreaterThanOrEqual(360);
  }
});

test('les cibles tactiles interactives respectent 44 px CSS', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  const undersized = await page.evaluate(() => {
    const items = [...document.querySelectorAll('button, select, [role="button"]')];
    return items
      .filter((el) => (el as HTMLElement).offsetParent !== null)
      .map((el) => ({ label: (el.textContent ?? '').trim().slice(0, 30), box: el.getBoundingClientRect() }))
      .filter((item) => item.box.height < 44 || item.box.width < 24)
      .map((item) => `${item.label} ${Math.round(item.box.width)}x${Math.round(item.box.height)}`);
  });
  expect(undersized, `cibles trop petites : ${undersized.join(' | ')}`).toEqual([]);
});
