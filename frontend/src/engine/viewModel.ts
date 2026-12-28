import type { EngineMode, RequestableMode, TurnResult } from './contract';
import { projectTurn, type PresentationLevel } from './presentation';

/** Rien d'ici n'est un titre, score ou rang inféré du document réel. */
export type ViewSource = {
  id: string;
  title: string;
  excerpt: string;
  sourceUri: string;
  label: string;
  documentId: string;
  chunkId: string;
};

export type RetrievalState =
  | { kind: 'unknown' }
  | { kind: 'none' }
  | { kind: 'reformulated'; value: string };

export type ViewReply = {
  kind: 'answer' | 'abstention';
  text: string;
  sources: ViewSource[];
  retrieval: RetrievalState;
  requestedMode: RequestableMode | null;
  resolvedMode: EngineMode | null;
};

/** Un seul modèle de lecture, dérivé d'un tour validé ; jamais de DemoReply fabriqué. */
export function toViewReply(turn: TurnResult, level: PresentationLevel): ViewReply {
  const projection = projectTurn(turn, level);
  return {
    kind: projection.abstained ? 'abstention' : 'answer',
    text: projection.answer,
    sources: projection.citations.map((citation, index) => ({
      // Une même paire document/fragment peut être citée plusieurs fois :
      // la position dans ce tour distingue les cartes sans inventer un rang serveur.
      id: JSON.stringify([index, citation.documentId, citation.chunkId]),
      // Le moteur ne fournit pas de titre : seul l'identifiant confirmé est affiché.
      title: citation.documentId,
      excerpt: citation.quote,
      sourceUri: citation.sourceUri,
      label: 'Source fictive · aucune recherche réelle',
      documentId: citation.documentId,
      chunkId: citation.chunkId,
    })),
    retrieval: projection.retrievalQuestion === null
      ? { kind: 'none' }
      : { kind: 'reformulated', value: projection.retrievalQuestion },
    requestedMode: projection.requestedMode,
    resolvedMode: projection.resolvedMode,
  };
}
