import { describe, expect, it } from 'vitest';
import { contrastRatio, themeCss, tokens } from '../../src/design-system/tokens';

describe('design tokens Quiet Intelligence', () => {
  it('conserve l’identité validée des deux thèmes', () => {
    expect(tokens.themes.obsidian).toMatchObject({
      background: '#0C0D10',
      surface: '#17191F',
      border: '#292C35',
      accent: '#A49AFF',
      text: '#F1F2F5',
    });
    expect(tokens.themes.porcelain).toMatchObject({
      background: '#F7F6F2',
      surface: '#FFFFFF',
      border: '#E3E2DE',
      accent: '#6552C8',
      text: '#212229',
    });
    expect(tokens.touchTargetPx).toBe(44);
  });

  it('émet les deux thèmes comme variables CSS, source unique des valeurs', () => {
    const css = themeCss();
    expect(css).toContain('[data-theme="obsidian"]');
    expect(css).toContain('--hermes-color-accent: #A49AFF');
    expect(css).toContain('[data-theme="porcelain"]');
    expect(css).toContain('--hermes-color-accent: #6552C8');
    expect(css).toContain('--hermes-touch-target: 44px');
    for (const theme of Object.values(tokens.themes)) {
      for (const value of Object.values(theme)) expect(css).toContain(value);
    }
  });

  it('mesure un contraste texte/fond conforme au seuil AA de 4,5:1', () => {
    for (const theme of Object.values(tokens.themes)) {
      expect(contrastRatio(theme.text, theme.background)).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(theme.muted, theme.surface)).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(theme.accent, theme.background)).toBeGreaterThanOrEqual(4.5);
    }
  });
});
