import { expect, test } from '@playwright/test';
import { ask, setTheme } from './helpers';

const WIDTHS = [320, 360, 390, 430, 768, 1280, 1440, 1920];

for (const width of WIDTHS) {
  test(`aucun débordement horizontal et capture à ${width} px`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: width < 700 ? 844 : 900 });
    await page.goto('/');
    await ask(page, 'Comment Hermes relie-t-il mes documents ?');
    await expect(page.getByText(/Réponse de démonstration/)).toBeVisible();

    const overflow = await page.evaluate(() => ({
      scroll: document.documentElement.scrollWidth,
      client: document.documentElement.clientWidth,
    }));
    expect(overflow.scroll, `débordement horizontal à ${width}px`).toBeLessThanOrEqual(overflow.client + 1);

    for (const theme of ['obsidian', 'porcelain'] as const) {
      await setTheme(page, theme);
      const shot = await page.screenshot({ fullPage: false });
      await testInfo.attach(`hermes-${width}-${theme}`, { body: shot, contentType: 'image/png' });
    }
  });
}
