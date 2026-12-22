import type { RefObject } from 'react';
import { AppearanceControl } from './AppearanceControl';
import { HermesMark } from './HermesMark';
import { IconClose, IconMenu } from './icons';
import type { ThemePreference } from '../hooks/useTheme';

type Props = {
  navOpen: boolean;
  navToggleRef: RefObject<HTMLButtonElement | null>;
  onToggleNav: () => void;
  theme: ThemePreference;
  onThemeChange: (value: ThemePreference) => void;
};

/**
 * En-tête compact.
 *
 * Trois informations seulement, dans cet ordre de priorité : la marque, l'état
 * de démonstration, l'apparence. L'état de démonstration n'est jamais masqué —
 * il passe sur sa propre ligne sous le point de bascule mobile — parce qu'il
 * dit à l'utilisateur que rien de ce qu'il voit n'est réel.
 */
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
        {navOpen ? <IconClose /> : <IconMenu />}
      </button>
      <span className="header__brand">
        <HermesMark className="header__mark" />
        <span className="header__wordmark">HERMES</span>
      </span>
      <span className="header__spacer" />
      <p className="header__state">Démonstration · aucun moteur connecté</p>
      <AppearanceControl value={theme} onChange={onThemeChange} />
    </header>
  );
}
