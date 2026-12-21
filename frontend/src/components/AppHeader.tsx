import type { RefObject } from 'react';
import type { ThemePreference } from '../hooks/useTheme';

type Props = {
  navOpen: boolean;
  navToggleRef: RefObject<HTMLButtonElement | null>;
  onToggleNav: () => void;
  theme: ThemePreference;
  onThemeChange: (value: ThemePreference) => void;
};

export function AppHeader({ navOpen, navToggleRef, onToggleNav, theme, onThemeChange }: Props) {
  return (
    <header className="header">
      <button
        ref={navToggleRef}
        type="button"
        className="header__nav-toggle"
        aria-label={navOpen ? 'Masquer la navigation' : 'Afficher la navigation'}
        aria-expanded={navOpen}
        aria-controls="hermes-nav-drawer"
        onClick={onToggleNav}
      >
        <span aria-hidden="true">{navOpen ? '✕' : '☰'}</span>
      </button>
      <span className="header__brand">
        <span className="header__mark" aria-hidden="true">✳</span>
        <span className="header__wordmark">HERMES</span>
      </span>
      <span className="header__spacer" />
      {/*
        L'état et le sélecteur d'apparence sont deux informations distinctes :
        un séparateur les détache visuellement au lieu de les laisser se toucher.
      */}
      <p className="header__state">Démonstration · aucun moteur connecté</p>
      <span className="header__divider" aria-hidden="true" />
      <span className="field field--inline header__appearance">
        <label htmlFor="appearance" className="header__appearance-label">Apparence</label>
        <select
          id="appearance"
          value={theme}
          onChange={(event) => onThemeChange(event.target.value as ThemePreference)}
        >
          <option value="system">Système</option>
          <option value="obsidian">Obsidian · sombre</option>
          <option value="porcelain">Porcelain · clair</option>
        </select>
      </span>
    </header>
  );
}
