import { IconMenu, IconPlus } from './icons';
import { Button } from './Button';
import { SCREENS, type ScreenId } from '../screens/screens';

type Props = {
  current: ScreenId;
  onSelect: (id: ScreenId) => void;
  onNewDiscussion: () => void;
  compactExpanded: boolean;
  onToggleCompact: () => void;
};

const SHORT_LABEL: Record<ScreenId, string> = {
  home: 'Accueil', library: 'Biblio.', workspaces: 'Espaces',
  models: 'Modèles', privacy: 'Confid.', settings: 'Réglages',
};

/**
 * La visibilité du tiroir est pilotée par le conteneur `.app__nav` d'`App`
 * (classe `app__nav--open`), pas par ce composant : une classe `sidenav--open`
 * sans règle CSS donnerait l'illusion d'un état géré ici.
 *
 * « Nouvelle discussion » est placé EN TÊTE : c'est l'action la plus fréquente
 * de l'écran. En bas de colonne, elle était reléguée derrière six écrans de
 * démonstration et sortait du champ sur un tiroir mobile court.
 */
export function SideNav({ current, onSelect, onNewDiscussion, compactExpanded, onToggleCompact }: Props) {
  return (
    <div className="sidenav">
      <Button className="sidenav__new" onClick={onNewDiscussion} aria-label="Nouvelle discussion">
        <IconPlus />
        <span className="sidenav__full">Nouvelle discussion</span>
        <span className="sidenav__short" aria-hidden="true">Nouveau</span>
      </Button>
      <Button className="sidenav__expand" onClick={onToggleCompact}
        aria-label={compactExpanded ? 'Réduire la navigation' : 'Développer la navigation'}
        aria-expanded={compactExpanded} aria-controls="hermes-nav-drawer">
        <IconMenu /><span className="sidenav__expand-label">Menu</span>
      </Button>
      <nav aria-label="Navigation principale">
        <ul className="sidenav__list">
          {SCREENS.map((screen) => (
            <li key={screen.id}>
              <button
                type="button"
                className="sidenav__item"
                aria-label={`${screen.label}${screen.demoOnly ? ' · démo' : ''}`}
                aria-current={current === screen.id ? 'page' : undefined}
                onClick={() => onSelect(screen.id)}
              >
                <screen.Icon />
                <span className="sidenav__label sidenav__full">{screen.label}</span>
                <span className="sidenav__short" aria-hidden="true">{SHORT_LABEL[screen.id]}</span>
                {screen.demoOnly && <span className="sidenav__tag">démo</span>}
              </button>
            </li>
          ))}
        </ul>
      </nav>
    </div>
  );
}
