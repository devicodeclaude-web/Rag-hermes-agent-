import { useId } from 'react';
import { IconDark, IconLight, IconSystem } from './icons';
import type { ThemePreference } from '../hooks/useTheme';

type Props = {
  value: ThemePreference;
  onChange: (value: ThemePreference) => void;
};

/**
 * Trois boutons radio natifs présentés en commande segmentée.
 *
 * Pourquoi des radios natives plutôt qu'un `role="radiogroup"` maison : la
 * navigation par flèches, le `tabindex` mouvant et l'état coché sont fournis
 * par le navigateur. Une réimplémentation ajouterait du code et des défauts
 * sans rien apporter.
 *
 * Les libellés textuels restent dans le DOM (`visually-hidden`) : l'icône n'est
 * jamais le seul porteur du sens.
 */
const OPTIONS: { value: ThemePreference; label: string; Icon: typeof IconSystem }[] = [
  { value: 'system', label: 'Système', Icon: IconSystem },
  { value: 'porcelain', label: 'Clair', Icon: IconLight },
  { value: 'obsidian', label: 'Sombre', Icon: IconDark },
];

export function AppearanceControl({ value, onChange }: Props) {
  const group = useId();
  return (
    <fieldset className="segmented" role="radiogroup" aria-label="Apparence">
      {OPTIONS.map(({ value: option, label, Icon }) => {
        const id = `${group}-${option}`;
        return (
          <span className="segmented__option" key={option}>
            <input
              className="segmented__input"
              type="radio"
              id={id}
              name={`${group}-appearance`}
              value={option}
              checked={value === option}
              onChange={() => onChange(option)}
            />
            <label className="segmented__label" htmlFor={id}>
              <Icon />
              <span className="visually-hidden">{label}</span>
            </label>
          </span>
        );
      })}
    </fieldset>
  );
}
