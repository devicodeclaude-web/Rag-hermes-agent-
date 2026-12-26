import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { buildCss, readTokens, PUBLISHED_SCALE_VARS } from '../../scripts/generate-tokens-css.mjs';

const root = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const basePath = join(root, 'src', 'design-system', 'base.css');
const generatedPath = join(root, 'src', 'design-system', 'tokens.generated.css');

const base = readFileSync(basePath, 'utf8');
const withoutComments = base.replace(/\/\*[\s\S]*?\*\//g, '');

/**
 * Longueurs littérales tolérées, chacune justifiée. Toute nouvelle dérogation
 * doit être ajoutée ici explicitement : elle devient alors visible en revue
 * plutôt que de passer en silence.
 */
const ALLOWED_LENGTHS = new Set([
  '1ms', // réduction de mouvement : valeur sémantique « quasi nul », pas un token de design
]);

describe('garde-fou : tokens comme source unique', () => {
  it('base.css ne contient aucune couleur littérale', () => {
    const colors = withoutComments.match(/#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(/g) ?? [];
    expect(colors).toEqual([]);
  });

  it('base.css ne contient aucune longueur en pixels hors dérogation déclarée', () => {
    // Les points de bascule des media queries sont exclus ici : CSS n'y accepte
    // pas var(), et ils ont leur propre test d'égalité avec les tokens.
    const scanned = withoutComments.replace(/@media[^{}]*\{/g, '@media {');
    const lengths = (scanned.match(/(?<![\w-])\d+(?:\.\d+)?(?:px|rem|em|ms|s)\b/g) ?? [])
      .filter((value) => !ALLOWED_LENGTHS.has(value));
    expect(lengths).toEqual([]);
  });

  it('les points de bascule des media queries correspondent exactement aux tokens', () => {
    const tokens = readTokens();
    const breakpoints = [...base.matchAll(/\((?:max|min)-width: (\d+)px\)/g)].map((m) => Number(m[1]));
    const expected = new Set([
      tokens.layout.mobileBreakpointPx,
      tokens.layout.mobileBreakpointPx + 1,
      tokens.layout.tabletCompactBreakpointPx,
      tokens.layout.sourcesColumnBreakpointPx,
      tokens.layout.sourcesColumnBreakpointPx - 1,
      tokens.layout.compactBreakpointPx,
      tokens.layout.compactBreakpointPx - 1,
    ]);
    const required = [
      tokens.layout.mobileBreakpointPx,
      tokens.layout.mobileBreakpointPx + 1,
      tokens.layout.tabletCompactBreakpointPx,
      tokens.layout.sourcesColumnBreakpointPx,
      tokens.layout.sourcesColumnBreakpointPx - 1,
      tokens.layout.compactBreakpointPx - 1,
    ];
    for (const value of required) expect(breakpoints, `point de bascule manquant : ${value}`).toContain(value);
    expect(tokens.layout.tabletCompactBreakpointPx).toBe(tokens.layout.navWidth + tokens.layout.tabletReadingWidthPx);
    expect(breakpoints.length).toBeGreaterThan(0);
    for (const value of breakpoints) expect(expected).toContain(value);
  });

  it('le CSS généré est à jour vis-à-vis de tokens.json', () => {
    expect(readFileSync(generatedPath, 'utf8')).toBe(buildCss(readTokens()));
  });

  it('base.css importe statiquement les variables, sans injection au runtime', () => {
    expect(base).toContain("@import './tokens.generated.css'");
    const generated = readFileSync(generatedPath, 'utf8');
    // Un bloc :root garantit une interface stylée avant toute exécution de React.
    expect(generated).toMatch(/^:root \{/m);
  });

  it('n’expose aucun jeton mort hors échelle publiée', () => {
    const generated = readFileSync(generatedPath, 'utf8');
    const declared = new Set(generated.match(/--hermes-[a-z0-9-]+(?=:)/g) ?? []);
    const used = new Set(base.match(/--hermes-[a-z0-9-]+(?=\))/g) ?? []);
    const dead = [...declared].filter((name) => !used.has(name) && !PUBLISHED_SCALE_VARS.has(name));
    expect(dead, `jetons déclarés mais jamais consommés : ${dead.join(', ')}`).toEqual([]);
  });

  it('n’utilise aucune variable non déclarée', () => {
    const generated = readFileSync(generatedPath, 'utf8');
    const declared = new Set(generated.match(/--hermes-[a-z0-9-]+(?=:)/g) ?? []);
    const used = base.match(/--hermes-[a-z0-9-]+(?=\))/g) ?? [];
    const undeclared = [...new Set(used)].filter((name) => !declared.has(name));
    expect(undeclared, `variables utilisées sans déclaration : ${undeclared.join(', ')}`).toEqual([]);
  });

  it('les points de bascule ne sont pas exposés en variables CSS trompeuses', () => {
    // CSS ne peut pas lire var() dans une media query : les émettre laisserait
    // croire qu'on peut changer un point de bascule depuis le CSS.
    const generated = readFileSync(generatedPath, 'utf8');
    expect(generated).not.toContain('--hermes-layout-mobile-breakpoint');
    expect(generated).not.toContain('--hermes-layout-sources-column-breakpoint');
  });
});
