import { useEffect, useRef } from 'react';
import { useEscapeKey } from '../accessibility/useEscapeKey';
import type { DemoSource } from '../services/mockConversation';

type Props = {
  sources: DemoSource[];
  onClose: () => void;
};

/**
 * Panneau latéral sur grand écran, tiroir superposé en dessous (même composant,
 * une seule bascule CSS) : le contenu reste identifié comme fictif.
 *
 * Le panneau prend le focus à l'ouverture pour qu'un lecteur d'écran annonce la
 * région apparue ; `App` rend le focus au déclencheur à la fermeture.
 */
export function SourcesPanel({ sources, onClose }: Props) {
  const panel = useRef<HTMLElement>(null);
  useEscapeKey(true, onClose);
  useEffect(() => {
    panel.current?.focus();
  }, []);

  return (
    <aside
      id="hermes-sources"
      ref={panel}
      tabIndex={-1}
      className="sources"
      aria-label="Sources de démonstration"
    >
      <div className="sources__head">
        <h2>Sources</h2>
        {/*
          Bouton discret : un bouton plein concurrencerait le titre de la
          colonne, alors qu'il n'est pas l'action principale de la page.
        */}
        <button
          type="button"
          className="button button--quiet sources__close"
          aria-label="Fermer les sources"
          onClick={onClose}
        >
          <span aria-hidden="true">✕</span>
        </button>
      </div>
      {sources.map((item) => (
        <article key={item.id} className="sources__card">
          <h3>{item.title}</h3>
          <p className="sources__label">{item.label}</p>
          <blockquote>{item.excerpt}</blockquote>
        </article>
      ))}
    </aside>
  );
}
