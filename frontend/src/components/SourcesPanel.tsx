import { useEffect, useRef } from 'react';
import type { KeyboardEvent } from 'react';
import { useEscapeKey } from '../accessibility/useEscapeKey';
import { tokens } from '../design-system/tokens';
import { IconClose } from './icons';
import { Button } from './Button';
import type { ViewSource } from '../engine/viewModel';

type Props = {
  sources: ViewSource[];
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
  const highlightedCard = useRef<HTMLElement>(null);
  useEscapeKey(true, onClose);
  useEffect(() => {
    panel.current?.focus();
  }, []);
  useEffect(() => {
    // Ne faire défiler que la liste : le titre et la fermeture restent visibles.
    const target = highlightedCard.current;
    if (typeof target?.scrollIntoView === 'function') {
      target.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'auto' });
    }
  }, [highlightId]);

  function keepMobileFocus(event: KeyboardEvent<HTMLElement>) {
    if (event.key !== 'Tab' ||
        !window.matchMedia(`(max-width: ${tokens.layout.sourcesColumnBreakpointPx - 1}px)`).matches) return;
    // Le tiroir superposé n'a qu'une commande : fermer. Ne pas laisser Tab
    // tomber sur <body> ou derrière le voile tant qu'il est ouvert.
    event.preventDefault();
    if (event.shiftKey) panel.current?.focus();
    else panel.current?.querySelector<HTMLButtonElement>('.sources__close')?.focus();
  }

  return (
    <aside
      id="hermes-sources"
      ref={panel}
      tabIndex={-1}
      className="sources"
      aria-label="Sources de démonstration"
      onKeyDown={keepMobileFocus}
    >
      <div className="sources__head">
        <h2>Sources</h2>
        {/*
          Bouton discret : un bouton plein concurrencerait le titre de la
          colonne, alors qu'il n'est pas l'action principale de la page.
        */}
        <Button
          variant="quiet"
          iconOnly
          className="sources__close"
          aria-label="Fermer les sources"
          onClick={onClose}
        >
          <IconClose />
        </Button>
      </div>
      <div className="sources__list">
        {sources.map((item, index) => (
          <article
            key={item.id}
            ref={item.id === highlightId ? highlightedCard : null}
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
            <p className="sources__label">{item.sourceUri}</p>
            <blockquote>{item.excerpt}</blockquote>
          </article>
        ))}
      </div>
    </aside>
  );
}
