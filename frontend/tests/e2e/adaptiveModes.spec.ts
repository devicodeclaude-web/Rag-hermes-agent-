import { expect, test } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import { ask, setScenario, setTheme } from './helpers';

for (const width of [320, 360, 390, 768, 1280]) {
  test(`niveaux adaptatifs accessibles et sans débordement à ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/');
    await ask(page, 'Question fictive sur les documents');
    await expect(page.locator('.turn .answer')).toHaveCount(1);
    const text = await page.locator('.turn .answer__body').innerText();
    const citation = page.getByRole('button', { name: /Source 1 :/ });
    await expect(citation).toBeVisible();
    for (const level of ['Professionnel', 'Expert', 'Essentiel']) {
      await page.getByRole('radio', { name: level }).check();
      await expect(page.locator('.turn .answer__body')).toHaveText(text);
      await expect(citation).toBeVisible();
    }
    await page.getByRole('radio', { name: 'Expert' }).check();
    await expect(page.getByText('Mode demandé fictif : auto')).toBeVisible();
    const dimensions = await page.evaluate(() => ({
      screen: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      controls: [...document.querySelectorAll('.presentation__option input')].map((node) => {
        const rect = node.getBoundingClientRect();
        return { width: rect.width, height: rect.height };
      }),
    }));
    expect(dimensions.screen).toBeLessThanOrEqual(1);
    expect(dimensions.controls).toHaveLength(3);
    for (const size of dimensions.controls) {
      expect(size.width).toBeGreaterThanOrEqual(44);
      expect(size.height).toBeGreaterThanOrEqual(44);
    }
    const axe = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa']).analyze();
    expect(axe.violations.filter((v) => v.impact === 'serious' || v.impact === 'critical')).toEqual([]);
  });
}

test('citations, reformulation et clavier restent fonctionnels au changement de niveau', async ({ page }) => {
  await page.goto('/');
  await ask(page, 'Une question');
  await expect(page.locator('.turn .answer')).toHaveCount(1);
  await page.getByRole('radio', { name: 'Expert' }).focus();
  await page.keyboard.press('ArrowLeft');
  await expect(page.getByRole('radio', { name: 'Professionnel' })).toBeChecked();
  await page.getByRole('button', { name: /Source 1 :/ }).click();
  await expect(page.getByRole('complementary', { name: 'Sources de démonstration' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('button', { name: /Source 1 :/ })).toBeFocused();
  await page.getByRole('radio', { name: 'Essentiel' }).check();
  await page.getByText('Consulter la question recherchée').click();
  await expect(page.getByText(/Comment rattacher une affirmation/)).toBeVisible();
  await page.getByRole('button', { name: /Nouvelle discussion/ }).click();
  await setScenario(page, 'abstention');
  await ask(page, 'À reformuler');
  await expect(page.locator('.turn .abstention')).toHaveCount(1);
  await page.getByRole('radio', { name: 'Expert' }).check();
  await page.getByRole('button', { name: 'Reformuler cette question' }).click();
  await expect(page.getByRole('textbox', { name: 'Votre question' })).toHaveValue('À reformuler');
  await expect(page.getByRole('textbox', { name: 'Votre question' })).toBeFocused();
});

test('abstention : niveaux consultables, inconnus explicites et aucune fausse source', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 844 });
  await page.goto('/');
  await setScenario(page, 'abstention');
  await ask(page, 'Question sans passage');
  await expect(page.locator('.turn .abstention')).toHaveCount(1);
  await page.getByText('Consulter la question recherchée').click();
  await expect(page.getByText('Question recherchée : inconnue dans cette démonstration.')).toBeVisible();
  await page.getByRole('radio', { name: 'Professionnel' }).check();
  await expect(page.getByText('Mode résolu fictif : inconnu')).toBeVisible();
  await page.getByRole('radio', { name: 'Expert' }).check();
  await expect(page.getByText('Mode demandé fictif : inconnu')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Sources documentaires de démonstration' })).toHaveCount(0);
  await expect(page.locator('.turn .citation')).toHaveCount(0);
  await page.getByRole('button', { name: 'Reformuler cette question' }).click();
  await expect(page.getByRole('textbox', { name: 'Votre question' })).toHaveValue('Question sans passage');
});

for (const theme of ['obsidian', 'porcelain'] as const) {
  test(`apparence ${theme} conservée dans les trois niveaux`, async ({ page }) => {
    await page.goto('/');
    await ask(page, 'Question fictive');
    await expect(page.locator('.turn .answer')).toHaveCount(1);
    await setTheme(page, theme);
    for (const level of ['Essentiel', 'Professionnel', 'Expert']) {
      await page.getByRole('radio', { name: level }).check();
      await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
    }
  });
}