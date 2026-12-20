import { useEffect } from 'react';

export type ThemePreference = 'system' | 'obsidian' | 'porcelain';

/**
 * Applique le thème résolu sur `document.documentElement`, sans persistance.
 *
 * Les variables CSS ne sont PAS injectées ici : elles viennent de
 * `tokens.generated.css`, importé statiquement, et `:root` porte déjà un thème
 * par défaut aligné sur `prefers-color-scheme`. L'interface est donc stylée dès
 * la première frame, même avant — ou sans — exécution de React.
 */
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
