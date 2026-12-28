/**
 * v0.4.a — projection d'un tour selon le niveau de présentation.
 *
 * Périmètre volontairement étroit : ce module ne construit AUCUNE interface.
 * Les trois niveaux Essentiel / Professionnel / Expert relèvent de la v0.4.b.
 * Ce qui est fourni ici, c'est la preuve contractuelle d'ADR-05 — qu'un
 * changement de niveau est une projection d'une réponse DÉJÀ REÇUE, et ne peut
 * donc rien demander au moteur.
 *
 * `projectTurn` est une fonction pure : pas de transport, pas d'état, pas
 * d'effet. Aucune nouvelle requête n'est structurellement possible.
 */
import type { Citation, EngineMode, RequestableMode, TurnResult, WebSource } from './contract';

export const PRESENTATION_LEVELS = ['essentiel', 'professionnel', 'expert'] as const;
export type PresentationLevel = (typeof PRESENTATION_LEVELS)[number];

export type TurnProjection = {
  readonly level: PresentationLevel;
  readonly answer: string;
  readonly abstained: boolean;
  /**
   * Consultable aux TROIS niveaux. La masquer en Essentiel cacherait à
   * l'utilisateur le moins averti ce que le moteur a réellement cherché ;
   * l'interface peut la replier, jamais la supprimer.
   */
  readonly retrievalQuestion: string | null;
  readonly citations: readonly Citation[];
  readonly webSources: readonly WebSource[];
  /** Révélé à partir du niveau Professionnel. */
  readonly resolvedMode: EngineMode | null;
  /** Révélé au niveau Expert seulement. */
  readonly requestedMode: RequestableMode | null;
  /** Révélé au niveau Expert seulement. */
  readonly chunkIds: readonly string[];
};

/**
 * Projette un tour déjà reçu. Ne change ni la requête, ni la session, ni le
 * budget, ni le modèle : il n'y a rien à changer, la réponse est en main.
 *
 * Aucun champ de score, de rang ou de confiance n'est produit à aucun niveau :
 * le moteur n'en expose aucun, et Expert n'a pas le droit d'en inventer un.
 */
export function projectTurn(turn: TurnResult, level: PresentationLevel): TurnProjection {
  const abstained = turn.outcome.kind === 'abstention';
  const citations = turn.outcome.kind === 'answer' ? turn.outcome.citations : [];
  const webSources = turn.outcome.kind === 'answer' ? turn.outcome.webSources : [];

  return {
    level,
    answer: turn.outcome.text,
    abstained,
    retrievalQuestion: turn.retrievalQuestion,
    citations,
    webSources,
    resolvedMode: level === 'essentiel' ? null : turn.resolvedMode,
    requestedMode: level === 'expert' ? turn.requestedMode : null,
    chunkIds: level === 'expert' ? citations.map((citation) => citation.chunkId) : [],
  };
}
