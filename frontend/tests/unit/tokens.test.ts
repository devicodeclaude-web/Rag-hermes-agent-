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
});
