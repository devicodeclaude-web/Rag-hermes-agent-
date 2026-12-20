import { useEscapeKey } from '../accessibility/useEscapeKey';
import type { DemoSource } from '../services/mockConversation';

type Props = {
  sources: DemoSource[];
  onClose: () => void;
};

/**
 * Panneau latéral sur grand écran, tiroir bas sur mobile (même composant, une
 * seule règle CSS de bascule) : le contenu reste identifié comme fictif.
 */
export function SourcesPanel({ sources, onClose }: Props) {
  useEscapeKey(true, onClose);
  return (
    <aside className="sources" aria-label="Sources de démonstration">
      <div className="sources__head">
        <h2>Sources</h2>
        <button type="button" className="button button--quiet" onClick={onClose}>
          Fermer les sources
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
