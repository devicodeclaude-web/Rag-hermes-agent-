import { IconPlus } from './icons';
import { Button } from './Button';
import { SCREENS, type ScreenId } from '../screens/screens';

type Props = {
  current: ScreenId;
  onSelect: (id: ScreenId) => void;
  onNewDiscussion: () => void;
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
export function SideNav({ current, onSelect, onNewDiscussion }: Props) {
  return (
    <div className="sidenav">
      <Button className="sidenav__new" onClick={onNewDiscussion}>
        <IconPlus />
        <span>Nouvelle discussion</span>
      </Button>
      <nav aria-label="Navigation principale">
        <ul className="sidenav__list">
          {SCREENS.map((screen) => (
            <li key={screen.id}>
              <button
                type="button"
                className="sidenav__item"
                aria-current={current === screen.id ? 'page' : undefined}
                onClick={() => onSelect(screen.id)}
              >
                <screen.Icon />
                <span className="sidenav__label">{screen.label}</span>
                {screen.demoOnly && <span className="sidenav__tag">démo</span>}
              </button>
            </li>
          ))}
        </ul>
      </nav>
    </div>
  );
}
