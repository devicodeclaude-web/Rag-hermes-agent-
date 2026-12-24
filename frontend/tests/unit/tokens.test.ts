import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { contrastRatio, tokens } from '../../src/design-system/tokens';

const generated = readFileSync(
  join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'src', 'design-system', 'tokens.generated.css'),
  'utf8',
);

describe('design tokens Quiet Intelligence', () => {
  it('conserve l’identité validée des deux thèmes', () => {
    expect(tokens.themes.obsidian).toMatchObject({
      background: '#0C0D10',
      surface: '#17191F',
      border: '#292C35',
      accent: '#A49AFF',
      text: '#F1F2F5',
      muted: '#A5A8B5',
    });
    expect(tokens.themes.porcelain).toMatchObject({
      background: '#F7F6F2',
      surface: '#FFFFFF',
      border: '#E3E2DE',
      accent: '#6552C8',
      text: '#212229',
      muted: '#646571',
    });
    expect(tokens.touchTargetPx).toBe(44);
  });

  it('expose les deux thèmes et chaque valeur dans les variables CSS générées', () => {
    expect(generated).toContain('[data-theme="obsidian"]');
    expect(generated).toContain('--hermes-color-accent: #A49AFF');
    expect(generated).toContain('[data-theme="porcelain"]');
    expect(generated).toContain('--hermes-color-accent: #6552C8');
    expect(generated).toContain('--hermes-touch-target: 44px');
    for (const theme of Object.values(tokens.themes)) {
      for (const value of Object.values(theme)) expect(generated).toContain(value);
    }
  });

  /**
   * Toutes les paires réellement composées à l'écran, pas seulement trois :
   * une paire non testée est une régression de contraste qui passe inaperçue.
   */
  it('respecte le seuil AA de 4,5:1 sur chaque paire texte/fond employée', () => {
    const pairs: [keyof typeof tokens.themes.obsidian, keyof typeof tokens.themes.obsidian][] = [
      ['text', 'background'],
      ['text', 'surface'],
      ['text', 'surfaceRaised'],
      ['muted', 'background'],
      ['muted', 'surface'],
      ['muted', 'surfaceRaised'],
      ['accent', 'background'],
      ['accent', 'surface'],
      ['accentContrast', 'accent'],
      // États de survol : un fond survolé compose exactement les mêmes textes
      // que son état de repos. Ne pas les tester laisserait passer un survol
      // joli mais illisible.
      ['text', 'surfaceHover'],
      ['muted', 'surfaceHover'],
      ['accentContrast', 'accentHover'],
    ];
    const failures: string[] = [];
    for (const [name, theme] of Object.entries(tokens.themes)) {
      for (const [fg, bg] of pairs) {
        const ratio = contrastRatio(theme[fg], theme[bg]);
        if (ratio < 4.5) failures.push(`${name}: ${fg} sur ${bg} = ${ratio.toFixed(2)}:1`);
      }
    }
    expect(failures).toEqual([]);
  });

  /**
   * Un jeton de survol techniquement différent mais imperceptible ne donnerait
   * aucun retour à l'utilisateur. Le piège est réel : sur Porcelain,
   * `surfaceRaised` vaut exactement `surface`, donc réutiliser « raised » pour
   * le survol n'aurait rien changé à l'écran. On exige un écart MESURÉ.
   */
  it('rend le survol réellement perceptible dans les deux thèmes', () => {
    const tooFlat: string[] = [];
    for (const [name, theme] of Object.entries(tokens.themes)) {
      const surface = contrastRatio(theme.surface, theme.surfaceHover);
      const accent = contrastRatio(theme.accent, theme.accentHover);
      if (surface < 1.1) tooFlat.push(`${name}: surface→surfaceHover = ${surface.toFixed(3)}`);
      if (accent < 1.1) tooFlat.push(`${name}: accent→accentHover = ${accent.toFixed(3)}`);
    }
    expect(tooFlat).toEqual([]);
  });

  it('garde le violet minéral comme teinte d’accent survolée', () => {
    // L'identité ne doit pas dériver vers une autre couleur : le survol reste
    // une variation de luminosité du même violet, bleu dominant sur rouge.
    for (const [name, theme] of Object.entries(tokens.themes)) {
      const [r, g, b] = [1, 3, 5].map((i) => parseInt(theme.accentHover.slice(i, i + 2), 16));
      expect(b, `${name}: accentHover n’est plus à dominante bleue`).toBeGreaterThan(r!);
      expect(r, `${name}: accentHover n’est plus violet`).toBeGreaterThan(g!);
    }
  });
});
