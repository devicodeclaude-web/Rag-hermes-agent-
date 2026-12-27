/**
 * v0.4.a — vocabulaire du contrat d'adaptateur.
 *
 * Ces types décrivent la frontière entre l'interface et le moteur RAG. Ils ne
 * raccordent rien : aucun transport HTTP réel n'existe dans cette tranche.
 * Référence normative : `docs/ui/V04A_CONTRAT.md`.
 *
 * Le typage seul ne prouve RIEN sur une réponse réellement reçue : il
 * disparaît à la compilation. Toute donnée entrante traverse `parseTurn`.
 */

/**
 * Vocabulaire de mode du moteur, relevé dans `rag_hermes/conversation.py`.
 * C'est un constat factuel sur le serveur, pas une liste de ce que l'interface
 * propose.
 */
export const ENGINE_MODES = ['documents', 'auto', 'general', 'attachment', 'websearch'] as const;
export type EngineMode = (typeof ENGINE_MODES)[number];

/**
 * ADR-02 : seuls ces deux modes sont représentés. Les autres dépendent de
 * variables d'environnement au lancement du serveur et ne sont attestés par
 * aucune route de capacité — les proposer serait une promesse non tenue.
 */
export const REQUESTABLE_MODES = ['documents', 'auto'] as const;
export type RequestableMode = (typeof REQUESTABLE_MODES)[number];

/**
 * Résolutions admises pour chaque mode demandé. `documents` ne se résout qu'en
 * lui-même ; `auto` est documents-first et peut se replier en chat général
 * quand le serveur l'autorise. Toute autre combinaison contredit le contrat du
 * serveur et devient une erreur de protocole.
 */
export const ALLOWED_RESOLUTIONS: Record<RequestableMode, readonly EngineMode[]> = {
  documents: ['documents'],
  auto: ['documents', 'general'],
};

/**
 * Citation documentaire. Exactement les quatre champs rendus par le moteur,
 * plus `linkable`, calculé par l'adaptateur.
 *
 * Il n'y a NI score, NI rang, NI page, NI mesure de confiance : le moteur n'en
 * expose aucun, et en afficher un serait une invention.
 *
 * `quote` et `sourceUri` sont des DONNÉES NON FIABLES : du contenu documentaire
 * et une chaîne fournie par le serveur. Ils se rendent comme texte.
 */
export type Citation = {
  readonly documentId: string;
  readonly chunkId: string;
  readonly sourceUri: string;
  readonly quote: string;
  /** `true` seulement pour http/https : aucune autre URI n'est activable. */
  readonly linkable: boolean;
};

/** Source web — ce n'est PAS une citation documentaire et ne se rend pas comme telle. */
export type WebSource = {
  readonly title: string;
  readonly url: string;
  readonly linkable: boolean;
};

/**
 * Résultat MÉTIER : le moteur a répondu, ou s'est abstenu. Jamais une panne.
 *
 * L'abstention ne porte pas de champ `citations` : l'invariant « une abstention
 * n'a pas de source » est tenu par le type, pas par une convention.
 */
export type EngineOutcome =
  | { readonly kind: 'answer'; readonly text: string; readonly citations: readonly Citation[]; readonly webSources: readonly WebSource[] }
  | { readonly kind: 'abstention'; readonly text: string };

/**
 * PANNE. Disjointe d'`EngineOutcome` par le type : aucun oubli de `if` ne peut
 * rendre une panne comme une abstention.
 */
export type EngineFailure =
  | { readonly kind: 'unauthorized' }
  | { readonly kind: 'forbidden' }
  /** 404 — identifiant inconnu OU appartenant à autrui. L'ambiguïté est voulue. */
  | { readonly kind: 'unknown-or-foreign' }
  | { readonly kind: 'busy' }
  | { readonly kind: 'capacity'; readonly scope: 'conversation' | 'attachment' | 'write' }
  | { readonly kind: 'rejected'; readonly reason: string }
  | { readonly kind: 'backend' }
  | { readonly kind: 'unavailable'; readonly retryAfterMs?: number }
  /** Le transport a échoué : l'issue serveur reste INCONNUE. */
  | { readonly kind: 'transport' }
  /** Abandon local décidé par l'interface — ce n'est pas une panne du système. */
  | { readonly kind: 'aborted' }
  /** Un 200 au corps non conforme, ou un statut non documenté. */
  | { readonly kind: 'protocol'; readonly field: string };

export type TurnResult = {
  readonly conversationId: string;
  readonly turnIndex: number;
  readonly requestedMode: RequestableMode;
  /** Toujours présent : l'interface n'affiche jamais le mode demandé à sa place. */
  readonly resolvedMode: EngineMode;
  /** Non nul = la question recherchée diffère de celle posée. À rendre consultable. */
  readonly retrievalQuestion: string | null;
  readonly outcome: EngineOutcome;
};

/** Sortie de `parseTurn` : un tour valide, ou une panne. Jamais les deux. */
export type AdapterResult = { readonly kind: 'turn'; readonly turn: TurnResult } | EngineFailure;

/** Seules ces deux URI sont activables ; tout le reste reste du texte. */
export function isLinkableUri(uri: string): boolean {
  try {
    const parsed = new URL(uri);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
}
