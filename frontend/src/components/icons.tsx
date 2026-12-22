/**
 * Jeu d'icônes SVG local — aucun paquet d'icônes, aucun CDN, aucune police.
 *
 * Règles :
 * - toutes les icônes partagent la grille 24 × 24 et un tracé en `currentColor`
 *   (épaisseur et teinte viennent de `.icon` dans `base.css`, donc des jetons) ;
 * - une icône est TOUJOURS décorative (`aria-hidden`) : le sens est porté par le
 *   texte à côté, ou par le nom accessible du contrôle. Une icône seule ne doit
 *   jamais être la seule source d'information.
 */
import type { ReactNode } from 'react';

type IconProps = { className?: string };

function Glyph({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <svg
      className={['icon', className ?? ''].filter(Boolean).join(' ')}
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
      focusable="false"
    >
      {children}
    </svg>
  );
}

/* ---------- Apparence ---------- */

export function IconSystem({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <rect x="3" y="4" width="18" height="12" rx="2" />
      <path d="M8 20h8M12 16v4" />
    </Glyph>
  );
}

export function IconLight({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
    </Glyph>
  );
}

export function IconDark({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5Z" />
    </Glyph>
  );
}

/* ---------- Commandes ---------- */

export function IconSend({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <path d="M12 19V5" />
      <path d="M6 11l6-6 6 6" />
    </Glyph>
  );
}

export function IconMenu({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <path d="M4 7h16M4 12h16M4 17h16" />
    </Glyph>
  );
}

export function IconClose({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <path d="M6 6l12 12M18 6L6 18" />
    </Glyph>
  );
}

export function IconSliders({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <path d="M4 7h10M18 7h2M4 17h4M12 17h8" />
      <circle cx="16" cy="7" r="2" />
      <circle cx="10" cy="17" r="2" />
    </Glyph>
  );
}

export function IconPlus({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <path d="M12 5v14M5 12h14" />
    </Glyph>
  );
}

export function IconRetry({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <path d="M20 12a8 8 0 1 1-2.6-5.9" />
      <path d="M20 4v4h-4" />
    </Glyph>
  );
}

export function IconEdit({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <path d="M4 20h4l10-10-4-4L4 16v4Z" />
      <path d="M14 6l4 4" />
    </Glyph>
  );
}

/* ---------- Navigation ---------- */

export function IconHome({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <path d="M4 11l8-6.5 8 6.5" />
      <path d="M6 10v9h12v-9" />
    </Glyph>
  );
}

export function IconLibrary({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <path d="M5 4h5v16H5zM12 4h3v16h-3z" />
      <path d="M17.5 4.5l2.5 15" />
    </Glyph>
  );
}

export function IconWorkspaces({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <rect x="4" y="4" width="7" height="7" rx="1.5" />
      <rect x="13" y="4" width="7" height="7" rx="1.5" />
      <rect x="4" y="13" width="7" height="7" rx="1.5" />
      <rect x="13" y="13" width="7" height="7" rx="1.5" />
    </Glyph>
  );
}

/*
 * Puce, et non un second soleil : « Modèles », « Paramètres » et le thème clair
 * portaient trois glyphes radiaux presque identiques dans la même fenêtre.
 */
export function IconModels({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <rect x="7" y="7" width="10" height="10" rx="2" />
      <path d="M10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4" />
    </Glyph>
  );
}

export function IconPrivacy({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <path d="M12 3l7 3v6c0 4.2-2.9 7.6-7 9-4.1-1.4-7-4.8-7-9V6l7-3Z" />
    </Glyph>
  );
}

/* Roue dentée fermée : silhouette franche, distincte d'un disque à rayons. */
export function IconSettings({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <circle cx="12" cy="12" r="3" />
      <path d="M19.4 14a1.6 1.6 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.6 1.6 0 0 0-1.8-.3 1.6 1.6 0 0 0-1 1.5V20a2 2 0 1 1-4 0v-.1a1.6 1.6 0 0 0-1-1.5 1.6 1.6 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.6 1.6 0 0 0 .3-1.8 1.6 1.6 0 0 0-1.5-1H4a2 2 0 1 1 0-4h.1a1.6 1.6 0 0 0 1.5-1 1.6 1.6 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.6 1.6 0 0 0 1.8.3H10a1.6 1.6 0 0 0 1-1.5V4a2 2 0 1 1 4 0v.1a1.6 1.6 0 0 0 1 1.5 1.6 1.6 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.6 1.6 0 0 0-.3 1.8V10a1.6 1.6 0 0 0 1.5 1H20a2 2 0 1 1 0 4h-.1a1.6 1.6 0 0 0-1.5 1Z" />
    </Glyph>
  );
}

/* ---------- Suggestions ---------- */

export function IconDocument({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <path d="M6 3h7l5 5v13H6z" />
      <path d="M13 3v5h5M9 13h6M9 17h4" />
    </Glyph>
  );
}

export function IconCompass({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M15 9l-2 4.5L8.5 15 10.5 10.5 15 9Z" />
    </Glyph>
  );
}

export function IconSynthesis({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <path d="M4 7h16M4 12h10M4 17h7" />
      <circle cx="18.5" cy="16.5" r="2.5" />
    </Glyph>
  );
}

export function IconNote({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <path d="M5 5h14v10l-4 4H5z" />
      <path d="M19 15h-4v4" />
    </Glyph>
  );
}

export function IconQuote({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <path d="M6 15c0-4 2-6 5-7M15 15c0-4 2-6 5-7" />
      <path d="M4 15h4v4H4zM13 15h4v4h-4z" />
    </Glyph>
  );
}
