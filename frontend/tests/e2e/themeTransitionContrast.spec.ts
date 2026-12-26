import { expect, test } from '@playwright/test';

function contrast(foreground: string, background: string): number {
  const luminance = (rgb: string) => {
    const channels = rgb.match(/\d+/g)!.slice(0, 3).map((part) => {
      const value = Number(part) / 255;
      return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
    });
    return channels[0]! * 0.2126 + channels[1]! * 0.7152 + channels[2]! * 0.0722;
  };
  const a = luminance(foreground);
  const b = luminance(background);
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}

for (const width of [1024, 1920]) {
  test(`Nouvelle discussion reste lisible pendant le changement de thème à ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto('/');
    await page.getByRole('button', { name: 'Nouvelle discussion' }).waitFor();
    const group = page.getByRole('radiogroup', { name: 'Apparence' });
    for (const [from, to, target] of [
      ['Clair', 'Sombre', 'rgb(255, 255, 255)'],
      ['Sombre', 'Clair', 'rgb(23, 25, 31)'],
    ] as const) {
      await group.getByRole('radio', { name: from }).check();
      await expect(page.getByRole('button', { name: 'Nouvelle discussion' })).toHaveCSS('background-color', target);
      const samples = await page.evaluate(async (value) => {
        const button = document.querySelector<HTMLButtonElement>('.sidenav__new')!;
        document.querySelector<HTMLInputElement>(`input[value="${value}"]`)!.click();
        const colors: { foreground: string; background: string }[] = [];
        for (let frame = 0; frame < 16; frame += 1) {
          await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));
          const style = getComputedStyle(button);
          colors.push({ foreground: style.color, background: style.backgroundColor });
        }
        return colors;
      }, to === 'Sombre' ? 'obsidian' : 'porcelain');
      expect(samples.length).toBe(16);
      const ratios = samples.map(({ foreground, background }) => contrast(foreground, background));
      expect(Math.min(...ratios), `${from} → ${to} : contraste transitoire`).toBeGreaterThanOrEqual(4.5);
    }
  });
}
