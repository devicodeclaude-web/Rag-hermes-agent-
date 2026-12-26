import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';
import { ask, setTheme } from './helpers';

const THEMES = ['obsidian', 'porcelain'] as const;

/**
 * Contrôle automatisé : axe ne certifie pas la conformité WCAG 2.2 complète,
 * il détecte une partie des défauts. L'audit humain reste à faire.
 */
for (const theme of THEMES) {
  test(`axe ne relève aucune violation sérieuse — thème ${theme}`, async ({ page }) => {
    await page.goto('/');
    await setTheme(page, theme);
    await ask(page, 'Question de contrôle');
    await expect(page.getByText(/Réponse de démonstration/)).toBeVisible();
    await page.getByRole('button', { name: /^Source 1 :/ }).click();

    const results = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
      .analyze();
    const blocking = results.violations.filter((item) => item.impact === 'serious' || item.impact === 'critical');
    expect(blocking.map((item) => `${item.id}: ${item.nodes.length} nœud(s)`)).toEqual([]);
  });
}

for (const theme of THEMES) {
  test(`rail tablette ${theme} : audit axe replié puis développé`, async ({ page }) => {
    await page.setViewportSize({ width: 768, height: 900 });
    await page.goto('/');
    await setTheme(page, theme);
    const toggle = page.getByRole('button', { name: 'Développer la navigation' });
    for (const expanded of [false, true]) {
      await expect(page.getByRole('navigation', { name: 'Navigation principale' })).toBeVisible();
      const results = await new AxeBuilder({ page })
        .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
        .analyze();
      expect(results.violations.filter((item) => ['serious', 'critical'].includes(item.impact ?? ''))
        .map((item) => `${theme} ${expanded ? 'développé' : 'replié'} : ${item.id}`)).toEqual([]);
      if (!expanded) {
        await toggle.focus();
        await page.keyboard.press('Enter');
        await expect(page.getByRole('button', { name: 'Réduire la navigation' })).toBeFocused();
      }
    }
  });
}
