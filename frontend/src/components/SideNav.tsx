import { SCREENS, type ScreenId } from '../screens/screens';

type Props = {
  current: ScreenId;
  open: boolean;
  onSelect: (id: ScreenId) => void;
};

export function SideNav({ current, open, onSelect }: Props) {
  return (
    <nav
      id="hermes-nav"
      className={`sidenav${open ? ' sidenav--open' : ''}`}
      aria-label="Navigation principale"
    >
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
