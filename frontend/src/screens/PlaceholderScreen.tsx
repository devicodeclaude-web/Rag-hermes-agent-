import type { ScreenDefinition } from './screens';

/**
 * Écran volontairement non fonctionnel : il annonce son état de démonstration
 * au lieu de simuler une capacité produit inexistante.
 */
export function PlaceholderScreen({ screen }: { screen: ScreenDefinition }) {
  return (
    <section className="placeholder" aria-labelledby={`screen-${screen.id}`}>
      <h1 id={`screen-${screen.id}`}>{screen.label}</h1>
      <p className="placeholder__summary">{screen.summary}</p>
      <p className="placeholder__notice">Écran de démonstration : aucune donnée réelle.</p>
    </section>
  );
}
