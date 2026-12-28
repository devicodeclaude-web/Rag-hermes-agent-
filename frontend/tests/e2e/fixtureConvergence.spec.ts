import { expect, test } from '@playwright/test';
import { ask, setTheme } from './helpers';

for (const theme of ['obsidian', 'porcelain'] as const) {
  for (const width of [320, 360, 390, 768, 1280]) {
    test(`fil long multisource ${theme} à ${width}px garde ses trois tours`, async ({ page }) => {
      await page.setViewportSize({ width, height: 844 });
      await page.goto('/');
      await setTheme(page, theme);
      for (const [index, question] of ['Courte', 'Longue', 'Multilingue'].entries()) {
        await ask(page, question);
        await expect(page.locator('.turn').nth(index).locator('.answer')).toBeVisible();
      }
      const turns = page.locator('.turn');
      await expect(turns).toHaveCount(3);
      await expect(turns.nth(1).locator('.citation')).toHaveCount(3);
      await expect(turns.nth(2).locator('.citation')).toHaveCount(3);
      const texts = await Promise.all([0, 1, 2].map((index) => turns.nth(index).locator('.answer__body').innerText()));
      for (const level of ['Expert', 'Professionnel', 'Essentiel']) {
        await page.getByRole('radio', { name: level }).check();
        await expect(turns).toHaveCount(3);
        for (const [index, text] of texts.entries()) {
          expect(await turns.nth(index).locator('.answer__body').innerText()).toBe(text);
        }
        await expect(turns.nth(1).locator('.citation')).toHaveCount(3);
        expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth))
          .toBeLessThanOrEqual(1);
      }
      await turns.nth(1).getByRole('button', { name: /Source 2 :/ }).click();
      await expect(page.getByRole('complementary', { name: 'Sources de démonstration' })).toBeVisible();
      await expect(page.locator('.sources__card--current')).toContainText('document-demo-long-2');
      await page.getByRole('button', { name: 'Fermer les sources' }).click();
      await expect(turns).toHaveCount(3);
      await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
    });
  }
}
