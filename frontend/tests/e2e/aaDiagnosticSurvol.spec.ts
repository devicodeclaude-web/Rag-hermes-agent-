import { test } from '@playwright/test';

/**
 * SONDE TEMPORAIRE — à supprimer une fois le survol de la CI expliqué.
 *
 * Constat : en CI, `:hover` correspond bien sur le bouton primaire, le
 * navigateur annonce `hover: hover` et `pointer: fine`, les transitions sont
 * neutralisées, et pourtant le fond peint ne change pas. La même suite est
 * verte en local AVEC LE MÊME BINAIRE (Chrome for Testing 161.0.8219.4,
 * linux-arm64, canal `chromium`). Cette sonde n'affirme rien : elle relève
 * l'état réel du CSSOM et des requêtes média côté runner, parce que toutes les
 * hypothèses formulées sans mesure ont été fausses jusqu'ici.
 */
test('SONDE : état réel du survol en CI', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto('/');
  await page.emulateMedia({ reducedMotion: 'reduce' });

  const send = page.locator('.composer__send');
  await send.waitFor();
  await page.mouse.move(0, 0);
  const avant = await send.evaluate((node) => getComputedStyle(node).backgroundColor);
  await send.hover();

  // Les deux lectures qui décident : immédiatement après le survol, puis après
  // un frame réellement rendu. Si elles diffèrent, le fond « inchangé » de la CI
  // n'est pas une règle CSS morte mais une transition de 1 ms lue en cours
  // d'interpolation, et la vitesse de la machine décide du verdict.
  const immediat = await send.evaluate((node) => getComputedStyle(node).backgroundColor);
  const apresFrame = await send.evaluate(
    (node) =>
      new Promise<string>((resolve) => {
        requestAnimationFrame(() =>
          requestAnimationFrame(() => resolve(getComputedStyle(node).backgroundColor)),
        );
      }),
  );

  const releve = await send.evaluate((node) => {
    const questions = [
      '(hover: hover)',
      '(hover: none)',
      '(any-hover: hover)',
      '(pointer: fine)',
      '(pointer: coarse)',
      '(any-pointer: fine)',
      '(forced-colors: active)',
      '(prefers-reduced-motion: reduce)',
      '(prefers-color-scheme: dark)',
      '(prefers-contrast: more)',
    ];
    const media = Object.fromEntries(questions.map((q) => [q, matchMedia(q).matches]));

    const style = getComputedStyle(node);
    const element = {
      classes: node.className,
      ariaDisabled: node.getAttribute('aria-disabled'),
      matchesHover: node.matches(':hover'),
      matchesRegle: node.matches(".button--primary:hover:not([aria-disabled='true'])"),
      background: style.backgroundColor,
      transitionDuration: style.transitionDuration,
      accent: style.getPropertyValue('--hermes-color-accent').trim(),
      accentHover: style.getPropertyValue('--hermes-color-accent-hover').trim(),
    };

    // Le CSSOM tel qu'il est RÉELLEMENT chargé : une règle absente, une
    // condition média non reconnue ou un bloc tronqué se verraient ici.
    const regles: string[] = [];
    const feuilles: string[] = [];
    for (const sheet of Array.from(document.styleSheets)) {
      let liste: CSSRule[];
      try {
        liste = Array.from(sheet.cssRules);
      } catch {
        feuilles.push(`${sheet.href ?? 'en ligne'} : ILLISIBLE (cross-origin)`);
        continue;
      }
      feuilles.push(`${sheet.href ?? 'en ligne'} : ${liste.length} règles`);
      const parcourir = (rules: CSSRule[], condition: string) => {
        for (const rule of rules) {
          if (rule instanceof CSSMediaRule) {
            parcourir(
              Array.from(rule.cssRules),
              `${condition}${condition ? ' && ' : ''}@media ${rule.conditionText} [matches=${matchMedia(rule.conditionText).matches}]`,
            );
          } else if (rule instanceof CSSStyleRule && rule.selectorText.includes(':hover')) {
            regles.push(`${condition || '(sans média)'} :: ${rule.selectorText} { ${rule.style.cssText} }`);
          }
        }
      };
      parcourir(liste, '');
    }
    return { media, element, feuilles, regles: regles.filter((r) => r.includes('.button')) };
  });

  console.log('SONDE fond avant survol :', avant);
  console.log('SONDE fond immédiatement après survol :', immediat);
  console.log('SONDE fond après un frame rendu :', apresFrame);
  console.log('SONDE requêtes média :', JSON.stringify(releve.media, null, 1));
  console.log('SONDE élément :', JSON.stringify(releve.element, null, 1));
  console.log('SONDE feuilles :', JSON.stringify(releve.feuilles, null, 1));
  console.log('SONDE règles de survol des boutons :', JSON.stringify(releve.regles, null, 1));
});
