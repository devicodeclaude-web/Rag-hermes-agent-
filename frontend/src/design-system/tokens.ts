/**
 * Source unique des valeurs graphiques de Quiet Intelligence v0.1.
 *
 * Toute modification visuelle passe d'abord par docs/ui/DESIGN_SYSTEM.md, puis
 * par ce fichier : aucun composant ne doit coder une couleur en dur.
 */

export type ThemeName = 'obsidian' | 'porcelain';

export type ThemeTokens = {
  background: string;
  surface: string;
  surfaceRaised: string;
  border: string;
  accent: string;
  accentContrast: string;
  text: string;
  muted: string;
};

export const tokens = {
  version: '0.1.0',
  themes: {
    // Identité validée (contre-revue ChatGPT, Quiet Intelligence v0.1).
    obsidian: {
      background: '#0C0D10',
      surface: '#17191F',
      surfaceRaised: '#1E2129',
      border: '#292C35',
      accent: '#A49AFF',
      accentContrast: '#0C0D10',
      text: '#F1F2F5',
      muted: '#A5A8B5',
    },
    porcelain: {
      background: '#F7F6F2',
      surface: '#FFFFFF',
      surfaceRaised: '#FFFFFF',
      border: '#E3E2DE',
      accent: '#6552C8',
      accentContrast: '#FFFFFF',
      text: '#212229',
      muted: '#646571',
    },
  } satisfies Record<ThemeName, ThemeTokens>,
  fonts: {
    ui: "'Inter Variable', 'Inter', system-ui, -apple-system, 'Segoe UI', sans-serif",
    mono: "'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace",
  },
  // Échelle d'espacement en pixels (multiples de 4).
  spacing: [4, 8, 12, 16, 24, 32, 48] as const,
  radius: { sm: 8, md: 12, lg: 16, xl: 18, pill: 999 },
  motion: { fastMs: 150, normalMs: 200, slowMs: 250 },
  touchTargetPx: 44,
  layout: { contentMaxWidth: 760, navWidth: 248, headerHeight: 64, mobileBreakpoint: 680 },
} as const;

const CSS_COLOR_NAMES: Record<keyof ThemeTokens, string> = {
  background: '--hermes-color-background',
  surface: '--hermes-color-surface',
  surfaceRaised: '--hermes-color-surface-raised',
  border: '--hermes-color-border',
  accent: '--hermes-color-accent',
  accentContrast: '--hermes-color-accent-contrast',
  text: '--hermes-color-text',
  muted: '--hermes-color-muted',
};

function themeBlock(name: ThemeName): string {
  const theme = tokens.themes[name];
  const scheme = name === 'obsidian' ? 'dark' : 'light';
  const lines = (Object.keys(CSS_COLOR_NAMES) as (keyof ThemeTokens)[])
    .map((key) => `  ${CSS_COLOR_NAMES[key]}: ${theme[key]};`)
    .join('\n');
  return `[data-theme="${name}"] {\n  color-scheme: ${scheme};\n${lines}\n}`;
}

/** Génère les variables CSS des deux thèmes depuis les tokens (jamais l'inverse). */
export function themeCss(): string {
  const spacing = tokens.spacing.map((step, index) => `  --hermes-space-${index}: ${step}px;`).join('\n');
  const radius = Object.entries(tokens.radius).map(([key, value]) => `  --hermes-radius-${key}: ${value}px;`).join('\n');
  const root = [
    ':root {',
    `  --hermes-font-ui: ${tokens.fonts.ui};`,
    `  --hermes-font-mono: ${tokens.fonts.mono};`,
    spacing,
    radius,
    `  --hermes-motion-fast: ${tokens.motion.fastMs}ms;`,
    `  --hermes-motion-normal: ${tokens.motion.normalMs}ms;`,
    `  --hermes-motion-slow: ${tokens.motion.slowMs}ms;`,
    `  --hermes-touch-target: ${tokens.touchTargetPx}px;`,
    `  --hermes-content-max: ${tokens.layout.contentMaxWidth}px;`,
    `  --hermes-nav-width: ${tokens.layout.navWidth}px;`,
    `  --hermes-header-height: ${tokens.layout.headerHeight}px;`,
    '}',
  ].join('\n');
  return [root, themeBlock('obsidian'), themeBlock('porcelain')].join('\n\n');
}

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
