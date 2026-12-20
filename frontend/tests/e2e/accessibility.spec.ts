import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';

const THEMES = ['obsidian', 'porcelain'] as const;

/**
 * Contrôle automatisé : axe ne certifie pas la conformité WCAG 2.2 complète,
 * il détecte une partie des défauts. L'audit humain reste à faire.
 */
for (const theme of THEMES) {
  test(`axe ne relève aucune violation sérieuse — thème ${theme}`, async ({ page }) => {
    await page.goto('/');
    await page.getByLabel('Apparence').selectOption(theme);
    await page.getByRole('textbox', { name: 'Votre question' }).fill('Question de contrôle');
    await page.getByRole('button', { name: 'Envoyer' }).click();
    await expect(page.getByText(/Réponse de démonstration/)).toBeVisible();
    await page.getByRole('button', { name: 'Voir la source fictive' }).click();

    const results = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
      .analyze();
    const blocking = results.violations.filter((item) => item.impact === 'serious' || item.impact === 'critical');
    expect(blocking.map((item) => `${item.id}: ${item.nodes.length} nœud(s)`)).toEqual([]);
  });
}
