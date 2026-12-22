import { useEffect, useRef } from 'react';
import { useEscapeKey } from '../accessibility/useEscapeKey';
import { IconClose } from './icons';
import type { DemoSource } from '../services/mockConversation';

type Props = {
  sources: DemoSource[];
  /** Source visée par la citation cliquée, mise en évidence à l'ouverture. */
  highlightId: string | null;
  onClose: () => void;
};

/**
 * Panneau latéral sur grand écran, tiroir superposé en dessous (même composant,
 * une seule bascule CSS) : le contenu reste identifié comme fictif.
 *
 * Le panneau prend le focus à l'ouverture pour qu'un lecteur d'écran annonce la
 * région apparue ; `App` rend le focus au déclencheur à la fermeture.
 */
export function SourcesPanel({ sources, highlightId, onClose }: Props) {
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
          <IconClose />
        </button>
      </div>
      {sources.map((item, index) => (
        <article
          key={item.id}
          className={`sources__card${item.id === highlightId ? ' sources__card--current' : ''}`}
        >
          <h3>
            {/*
              Le numéro répète celui de la citation cliquée dans le texte :
              sans ce repère, l'utilisateur ne sait pas laquelle des trois
              sources correspond au marqueur qu'il vient d'actionner.
            */}
            <span className="sources__index" aria-hidden="true">{index + 1}</span>
            {item.title}
          </h3>
          <p className="sources__label">{item.label}</p>
          <blockquote>{item.excerpt}</blockquote>
        </article>
      ))}
    </aside>
  );
}
