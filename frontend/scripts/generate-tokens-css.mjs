#!/usr/bin/env node
/**
 * Génère `src/design-system/tokens.generated.css` depuis `tokens.json`.
 *
 * Pourquoi un fichier généré plutôt qu'une injection au runtime : les variables
 * doivent exister dès la PREMIÈRE frame peinte. Une injection par useEffect
 * laisse une interface nue tant que React n'a pas monté, et une page
 * entièrement nue si le JS échoue.
 *
 * Le fichier généré est committé ; un test vérifie qu'il correspond bien à
 * tokens.json, de sorte qu'il ne peut pas dériver en silence.
 */
import { readFileSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
export const TOKENS_PATH = join(here, '..', 'src', 'design-system', 'tokens.json');
export const CSS_PATH = join(here, '..', 'src', 'design-system', 'tokens.generated.css');

const COLOR_VARS = {
  background: '--hermes-color-background',
  surface: '--hermes-color-surface',
  surfaceRaised: '--hermes-color-surface-raised',
  surfaceHover: '--hermes-color-surface-hover',
  border: '--hermes-color-border',
  accent: '--hermes-color-accent',
  accentHover: '--hermes-color-accent-hover',
  accentContrast: '--hermes-color-accent-contrast',
  text: '--hermes-color-text',
  muted: '--hermes-color-muted',
  // Voile des panneaux superposés. Il ne peut PAS être peint avec la couleur de
  // fond du thème : sur Porcelain, dont les surfaces sont déjà quasi blanches,
  // un voile couleur fond à 55 % ne fait varier la navigation que de 1,6 %
  // (mesuré) et ne sépare donc rien. Un neutre sombre propre à chaque thème.
  scrim: '--hermes-color-scrim',
};

const kebab = (value) => value.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`);
const px = (value) => (typeof value === 'number' ? `${value}px` : value);

/** Jetons de mise en page sans équivalent exploitable en CSS (media queries). */
export const CSS_EXCLUDED_LAYOUT_KEYS = new Set([
  'compactBreakpointPx',
  'mobileBreakpointPx',
  'tabletCompactBreakpointPx',
  'tabletReadingWidthPx',
  'sourcesColumnBreakpointPx',
  'conversationMinWidthPx',
]);

/**
 * Jetons d'échelle publiés : ils font partie du vocabulaire documenté du design
 * system et peuvent n'être pas encore employés. Tout AUTRE jeton inutilisé est
 * un jeton mort, et le test de garde le signale.
 */
export const PUBLISHED_SCALE_VARS = new Set([
  '--hermes-font-mono',
  '--hermes-font-size-lg',
  '--hermes-motion-fast',
  '--hermes-space-5',
  '--hermes-space-6',
  '--hermes-weight-regular',
]);

function colorBlock(theme) {
  return Object.entries(COLOR_VARS)
    .map(([key, variable]) => `  ${variable}: ${theme[key]};`)
    .join('\n');
}

export function buildCss(tokens) {
  const lines = [];
  lines.push('/* FICHIER GÉNÉRÉ — ne pas éditer à la main.');
  lines.push(' * Source : src/design-system/tokens.json');
  lines.push(' * Régénérer : node scripts/generate-tokens-css.mjs');
  lines.push(' */');
  lines.push('');

  const scale = [];
  scale.push(`  --hermes-font-ui: ${tokens.fonts.ui};`);
  scale.push(`  --hermes-font-mono: ${tokens.fonts.mono};`);
  scale.push(`  --hermes-font-japanese: ${tokens.fonts.japanese};`);
  scale.push(`  --hermes-font-arabic: ${tokens.fonts.arabic};`);
  for (const [key, value] of Object.entries(tokens.fontSize)) scale.push(`  --hermes-font-size-${key}: ${px(value)};`);
  for (const [key, value] of Object.entries(tokens.fontWeight)) scale.push(`  --hermes-weight-${key}: ${value};`);
  for (const [key, value] of Object.entries(tokens.letterSpacing)) scale.push(`  --hermes-tracking-${key}: ${value};`);
  for (const [key, value] of Object.entries(tokens.lineHeight)) scale.push(`  --hermes-leading-${key}: ${value};`);
  tokens.spacing.forEach((value, index) => scale.push(`  --hermes-space-${index}: ${px(value)};`));
  for (const [key, value] of Object.entries(tokens.radius)) scale.push(`  --hermes-radius-${key}: ${px(value)};`);
  for (const [key, value] of Object.entries(tokens.borderWidth)) scale.push(`  --hermes-border-${key}: ${px(value)};`);
  // Les épaisseurs de tracé SVG sont exprimées en unités de viewBox : elles
  // n'ont donc PAS d'unité CSS. Les suffixer en px les ferait dépendre de la
  // taille de rendu au lieu de la grille du dessin.
  for (const [key, value] of Object.entries(tokens.strokeWidth)) scale.push(`  --hermes-stroke-${kebab(key)}: ${value};`);
  // Durée nulle nommée : `visibility` est une propriété DISCRÈTE et bascule à
  // mi-durée dans un raccourci de transition. La faire changer instantanément,
  // avec un délai, est le seul moyen de retirer un tiroir de l'ordre de
  // tabulation ni trop tôt ni trop tard. Un `0s` littéral serait, lui, refusé
  // par le garde-fou des jetons — à raison.
  scale.push(`  --hermes-motion-instant: ${tokens.motion.instantMs}ms;`);
  scale.push(`  --hermes-motion-fast: ${tokens.motion.fastMs}ms;`);
  scale.push(`  --hermes-motion-normal: ${tokens.motion.normalMs}ms;`);
  scale.push(`  --hermes-motion-slow: ${tokens.motion.slowMs}ms;`);
  // Respiration du symbole : durée longue, volontairement hors de l'échelle
  // d'interaction (150/200/250 ms) qui, elle, sert aux transitions de commandes.
  scale.push(`  --hermes-motion-mark-breath: ${tokens.motion.markBreathMs}ms;`);
  for (const [key, value] of Object.entries(tokens.opacity)) scale.push(`  --hermes-opacity-${kebab(key)}: ${value};`);
  scale.push(`  --hermes-touch-target: ${px(tokens.touchTargetPx)};`);
  for (const [key, value] of Object.entries(tokens.size)) scale.push(`  --hermes-size-${kebab(key)}: ${px(value)};`);
  // Les points de bascule et la largeur minimale de conversation restent hors
  // du CSS : une media query ne peut pas lire var(), les exposer en variables
  // laisserait croire qu'elles y pilotent quelque chose. Elles sont consommées
  // par les tests depuis tokens.json, qui reste la source unique.
  for (const [key, value] of Object.entries(tokens.layout)) {
    if (CSS_EXCLUDED_LAYOUT_KEYS.has(key)) continue;
    scale.push(`  --hermes-layout-${kebab(key)}: ${px(value)};`);
  }

  // Thème par défaut dans :root — l'interface est stylée même sans JavaScript.
  lines.push(':root {');
  lines.push('  color-scheme: light;');
  lines.push(...scale);
  lines.push(colorBlock(tokens.themes.porcelain));
  lines.push('}');
  lines.push('');
  lines.push('@media (prefers-color-scheme: dark) {');
  lines.push('  :root {');
  lines.push('    color-scheme: dark;');
  lines.push(colorBlock(tokens.themes.obsidian).replace(/^ {2}/gm, '    '));
  lines.push('  }');
  lines.push('}');
  lines.push('');

  for (const [name, theme] of Object.entries(tokens.themes)) {
    lines.push(`[data-theme="${name}"] {`);
    lines.push(`  color-scheme: ${name === 'obsidian' ? 'dark' : 'light'};`);
    lines.push(colorBlock(theme));
    lines.push('}');
    lines.push('');
  }

  return `${lines.join('\n').trimEnd()}\n`;
}

export function readTokens() {
  return JSON.parse(readFileSync(TOKENS_PATH, 'utf8'));
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  writeFileSync(CSS_PATH, buildCss(readTokens()), 'utf8');
  console.log(`Écrit ${CSS_PATH}`);
}
