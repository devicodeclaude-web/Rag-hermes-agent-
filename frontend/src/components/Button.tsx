import type { ButtonHTMLAttributes, Ref } from 'react';

type Variant = 'default' | 'primary' | 'quiet';

/**
 * Primitive visuelle : conserve les attributs natifs, le ref et le comportement
 * du bouton. Les états métier (dont aria-disabled) restent gérés par l'appelant.
 *
 * `iconOnly` est un contrat accessible, pas seulement un style : une commande
 * sans texte visible est muette pour un lecteur d'écran, donc le TYPE exige
 * alors un `aria-label` (ou un `aria-labelledby`). L'oubli est une erreur de
 * compilation, pas un défaut à découvrir à l'usage.
 */
type BaseProps = Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'disabled'> & {
  variant?: Variant;
  ref?: Ref<HTMLButtonElement>;
};

type NamedIconOnly =
  | { iconOnly: true; 'aria-label': string; 'aria-labelledby'?: string }
  | { iconOnly: true; 'aria-labelledby': string; 'aria-label'?: string }
  | { iconOnly?: false };

type Props = BaseProps & NamedIconOnly;

export function Button({
  variant = 'default',
  iconOnly = false,
  className,
  type = 'button',
  ...props
}: Props & { iconOnly?: boolean }) {
  const classes = [
    'button',
    variant !== 'default' && `button--${variant}`,
    iconOnly && 'button--icon',
    className,
  ]
    .filter(Boolean)
    .join(' ');
  return <button {...props} type={type} className={classes} />;
}
