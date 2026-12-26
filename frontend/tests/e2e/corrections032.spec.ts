import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { expect, test } from '@playwright/test';

/**
 * Les jetons sont lus depuis le JSON, pas réécrits en dur.
 *
 * Le module TypeScript `src/design-system/tokens.ts` n'est pas importable ici :
 * le chargeur ESM de Playwright réclamerait une attribut d'import pour le JSON.
 * Les relire sur disque garde la source unique sans dupliquer une valeur, ce
 * qu'un autre test e2e fait encore (largeur minimale de conversation écrite 360).
 */
const tokens = JSON.parse(
  readFileSync(fileURLToPath(new URL('../../src/design-system/tokens.json', import.meta.url)), 'utf8'),
) as {
  touchTargetPx: number;
  layout: { headerHeightMobile: number };
};

/**
 * UI-004 — les corrections de la tranche 0.3.2, verrouillées.
 *
 * Chacun de ces tests correspond à un bloquant trouvé en contre-revue et
 * CONFIRMÉ par la mesure avant correction. Les valeurs relevées alors sont
 * citées dans les commentaires : un test qui redevient rouge doit pouvoir être
 * relié au défaut d'origine sans relire l'historique.
 */

const LARGEURS_MOBILES = [320, 360, 390, 430, 680];

test('la hauteur d’en-tête mobile est le jeton, pas une supposition', async ({ page }) => {
  // Mesuré avant correction : 86,2 px de haut pour un jeton à 64 px. Cette
  // variable sert de décalage haut aux voiles et tiroirs en position fixe ;
  // trop petite, elle les faisait démarrer sous l'en-tête.
  for (const width of LARGEURS_MOBILES) {
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/');
    const releve = await page.evaluate(() => {
      const header = document.querySelector('.header')!.getBoundingClientRect();
      const variable = getComputedStyle(document.documentElement)
        .getPropertyValue('--hermes-layout-header-height')
        .trim();
      return { hauteur: header.height, variable };
    });
    expect(releve.variable, `${width} px : le jeton mobile n’est pas appliqué`)
      .toBe(`${tokens.layout.headerHeightMobile}px`);
    // Le jeton doit COUVRIR l'en-tête réel, sans s'en éloigner au point de
    // creuser un vide visible sous la bannière.
    expect(releve.hauteur, `${width} px : l’en-tête dépasse le jeton`)
      .toBeLessThanOrEqual(tokens.layout.headerHeightMobile);
    expect(tokens.layout.headerHeightMobile - releve.hauteur, `${width} px : jeton trop grand`)
      .toBeLessThanOrEqual(8);
  }
});

test('le voile ne recouvre jamais la mention « aucun moteur connecté »', async ({ page }) => {
  // C'est la seule phrase à l'écran qui dit que rien n'est réel. Mesuré avant
  // correction : le voile démarrait à y=64 et la mention occupait 58 → 77,2.
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  const mention = page.getByText('Démonstration · aucun moteur connecté');
  await expect(mention).toBeVisible();

  await page.getByRole('button', { name: /navigation/i }).first().click();
  const releve = await page.evaluate(() => {
    const voile = document.querySelector('.app__scrim')!.getBoundingClientRect();
    const texte = document.querySelector('.header__state')!.getBoundingClientRect();
    return { voileHaut: voile.top, mentionBas: texte.bottom };
  });
  expect(releve.voileHaut, 'le voile démarre au-dessus de la mention de démonstration')
    .toBeGreaterThanOrEqual(releve.mentionBas);
});

test('le voile sépare réellement, dans les deux thèmes', async ({ page }) => {
  // Mesuré avant correction : peint avec la couleur de FOND du thème, le voile
  // ne faisait varier la navigation que de 1,6 % en Porcelain (25 % en
  // Obsidian). Un voile qui ne sépare rien laisse croire à un contenu coupé.
  for (const theme of ['obsidian', 'porcelain'] as const) {
    await page.setViewportSize({ width: 1024, height: 900 });
    await page.goto('/');
    await page.getByRole('radiogroup', { name: 'Apparence' })
      .getByRole('radio', { name: theme === 'obsidian' ? 'Sombre' : 'Clair' }).check();

    const lire = () =>
      page.evaluate(() => {
        const nav = document.querySelector('.sidenav')!.getBoundingClientRect();
        return { x: Math.round(nav.left + nav.width / 2), y: Math.round(nav.top + 40) };
      });
    const point = await lire();
    const avant = await page.screenshot({ clip: { ...point, width: 1, height: 1 } });

    await page.getByRole('textbox', { name: 'Votre question' }).fill('Question avec sources');
    await page.getByRole('button', { name: 'Envoyer la question' }).click();
    await page.getByRole('button', { name: /^Source 1 :/ }).click();
    await page.getByRole('complementary', { name: 'Sources de démonstration' }).waitFor();
    const apres = await page.screenshot({ clip: { ...point, width: 1, height: 1 } });

    // Les deux PNG d'un pixel diffèrent dès que la couleur peinte change.
    expect(Buffer.compare(avant, apres), `${theme} : le voile ne change rien à l’écran`).not.toBe(0);
  }
});

test('le tiroir de navigation confine le focus tant qu’il est ouvert', async ({ page }) => {
  // Mesuré avant correction : après la dernière entrée, Tab atteignait le voile
  // puis les quatre tuiles et le composer, tous masqués derrière le voile.
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  await page.getByRole('button', { name: /navigation/i }).first().click();
  await expect(page.locator('#hermes-nav-drawer')).toHaveAttribute('aria-modal', 'true');

  const visites: string[] = [];
  for (let i = 0; i < 16; i += 1) {
    await page.keyboard.press('Tab');
    visites.push(
      await page.evaluate(() => {
        const actif = document.activeElement;
        if (!actif) return 'aucun';
        return actif.closest('#hermes-nav-drawer') ? 'tiroir' : `DEHORS:${actif.className || actif.tagName}`;
      }),
    );
  }
  expect(visites.filter((v) => v.startsWith('DEHORS')), 'le focus sort du tiroir ouvert').toEqual([]);
});

test('les radios du menu de scénario tiennent la cible tactile', async ({ page }) => {
  // Mesuré avant correction : 13 x 13 px. Le test existant tournait panneau
  // FERMÉ : les trois radios n'étaient pas dans le DOM et il passait sans les
  // voir. Celui-ci ouvre le panneau d'abord, et le vérifie.
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  await page.getByRole('button', { name: /Scénario de démonstration/ }).click();
  const radios = page.getByRole('radiogroup', { name: /Scénario de démonstration/ }).getByRole('radio');
  const nombre = await radios.count();
  expect(nombre, 'aucune radio mesurée : le panneau est-il bien ouvert ?').toBe(3);

  for (let i = 0; i < nombre; i += 1) {
    const boite = (await radios.nth(i).boundingBox())!;
    expect(boite.width, `radio ${i} : largeur sous la cible tactile`)
      .toBeGreaterThanOrEqual(tokens.touchTargetPx);
    expect(boite.height, `radio ${i} : hauteur sous la cible tactile`)
      .toBeGreaterThanOrEqual(tokens.touchTargetPx);
  }
});
