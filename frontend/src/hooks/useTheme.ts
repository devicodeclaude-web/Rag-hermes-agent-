import { useEffect } from 'react';
import { themeCss } from '../design-system/tokens';

const STYLE_ID = 'hermes-theme-tokens';

/**
 * Injecte les variables CSS dérivées des tokens. Les feuilles de style ne
 * contiennent aucune valeur brute : elles ne lisent que ces variables.
 */
export function useThemeTokens(): void {
  useEffect(() => {
    let style = document.getElementById(STYLE_ID) as HTMLStyleElement | null;
    if (!style) {
      style = document.createElement('style');
      style.id = STYLE_ID;
      document.head.append(style);
    }
    style.textContent = themeCss();
  }, []);
}

export type ThemePreference = 'system' | 'obsidian' | 'porcelain';

/** Applique le thème résolu sur `document.documentElement`, sans persistance. */
export function useAppliedTheme(preference: ThemePreference): void {
  useEffect(() => {
    const media = window.matchMedia?.('(prefers-color-scheme: dark)');
    const apply = () => {
      const resolved = preference === 'system' ? (media?.matches ? 'obsidian' : 'porcelain') : preference;
      document.documentElement.dataset.theme = resolved;
    };
    apply();
    media?.addEventListener('change', apply);
    return () => media?.removeEventListener('change', apply);
  }, [preference]);
}
