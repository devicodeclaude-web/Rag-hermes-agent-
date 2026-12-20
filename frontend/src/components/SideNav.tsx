import { SCREENS, type ScreenId } from '../screens/screens';

type Props = {
  current: ScreenId;
  onSelect: (id: ScreenId) => void;
};

/**
 * La visibilité du tiroir est pilotée par le conteneur `.app__nav` d'`App`
 * (classe `app__nav--open`), pas par ce composant : une classe `sidenav--open`
 * sans règle CSS donnerait l'illusion d'un état géré ici.
 */
export function SideNav({ current, onSelect }: Props) {
  return (
    <nav className="sidenav" aria-label="Navigation principale">
      <ul className="sidenav__list">
        {SCREENS.map((screen) => (
          <li key={screen.id}>
            <button
              type="button"
              className="sidenav__item"
              aria-current={current === screen.id ? 'page' : undefined}
              onClick={() => onSelect(screen.id)}
            >
              <span>{screen.label}</span>
              {screen.demoOnly && <span className="sidenav__tag">démo</span>}
            </button>
          </li>
        ))}
      </ul>
    </nav>
  );
}
