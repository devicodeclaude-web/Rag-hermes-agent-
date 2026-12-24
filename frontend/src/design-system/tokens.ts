/**
 * Accès typé aux tokens de Quiet Intelligence v0.1.
 *
 * La source unique des VALEURS est `tokens.json`. Les variables CSS sont
 * générées depuis ce même fichier par `scripts/generate-tokens-css.mjs` vers
 * `tokens.generated.css`, importé statiquement : aucune valeur graphique n'est
 * injectée au runtime (l'interface est stylée dès la première frame, même si le
 * JavaScript échoue), et aucune n'est écrite deux fois.
 *
 * Toute modification visuelle commence par docs/ui/DESIGN_SYSTEM.md, puis par
 * tokens.json — jamais par une valeur en dur dans un composant ou dans base.css.
 */
import raw from './tokens.json';

export type ThemeName = 'obsidian' | 'porcelain';

export type ThemeTokens = {
  background: string;
  surface: string;
  surfaceRaised: string;
  /** Fond d'une commande survolée. Doit rester perceptiblement distinct de `surface`. */
  surfaceHover: string;
  border: string;
  accent: string;
  /** Accent survolé : même violet, luminosité décalée. */
  accentHover: string;
  accentContrast: string;
  text: string;
  muted: string;
};

export const tokens: typeof raw & { themes: Record<ThemeName, ThemeTokens> } = raw;

function channel(value: number): number {
  const ratio = value / 255;
  return ratio <= 0.04045 ? ratio / 12.92 : ((ratio + 0.055) / 1.055) ** 2.4;
}

function relativeLuminance(hex: string): number {
  const clean = hex.replace('#', '');
  const r = channel(parseInt(clean.slice(0, 2), 16));
  const g = channel(parseInt(clean.slice(2, 4), 16));
  const b = channel(parseInt(clean.slice(4, 6), 16));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** Rapport de contraste WCAG entre deux couleurs hexadécimales. */
export function contrastRatio(foreground: string, background: string): number {
  const a = relativeLuminance(foreground);
  const b = relativeLuminance(background);
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}
