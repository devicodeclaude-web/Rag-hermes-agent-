import type { ButtonHTMLAttributes, Ref } from 'react';

type Variant = 'default' | 'primary' | 'quiet';

/**
 * Primitive visuelle : conserve les attributs natifs, le ref et le comportement
 * du bouton. Les états métier (dont aria-disabled) restent gérés par l'appelant.
 */
type Props = Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'disabled'> & {
  variant?: Variant;
  ref?: Ref<HTMLButtonElement>;
};

export function Button({ variant = 'default', className, type = 'button', ...props }: Props) {
  const classes = ['button', variant !== 'default' && `button--${variant}`, className]
    .filter(Boolean)
    .join(' ');
  return <button {...props} type={type} className={classes} />;
}
