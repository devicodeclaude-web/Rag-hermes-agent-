/**
 * v0.4.a — fixtures du contrat d'adaptateur.
 *
 * TOUT ce fichier est fictif. Aucun document, aucune recherche, aucun modèle,
 * aucun serveur. Les identifiants sont des étiquettes inventées et les URI
 * pointent vers le domaine réservé `exemple.test`, qui ne résout nulle part.
 *
 * ADR-03 : aucune valeur de secret réelle n'apparaît ici. Les identités de
 * fixture sont des chaînes manifestement factices.
 */
import type { EngineMode, RequestableMode } from './contract';

export const FIXTURE_LABEL = 'Donnée fictive · aucun moteur interrogé';

export type FixtureName = 'answer' | 'abstention' | 'reformulated' | 'contradictory-abstention';

/** Corps bruts, tels qu'un serveur les rendrait. Volontairement non typés. */
const FIXTURE_BODIES: Record<FixtureName, () => Record<string, unknown>> = {
  answer: () => ({
    conversation_id: 'fixture-conversation-1',
    mode: 'documents',
    turn_index: 1,
    resolved_mode: 'documents',
    retrieval_question: null,
    response: {
      answer: 'Fixture de réponse : rien ici ne provient d’un document réel [1].',
      abstained: false,
      citations: [
        {
          document_id: 'fixture-doc-1',
          chunk_id: 'fixture-doc-1#0',
          source_uri: 'https://exemple.test/fixture/document-1',
          quote: 'Fixture d’extrait : un passage inventé, cité pour éprouver le rendu.',
        },
      ],
    },
    web_sources: null,
  }),

  abstention: () => ({
    conversation_id: 'fixture-conversation-1',
    mode: 'documents',
    turn_index: 1,
    resolved_mode: 'documents',
    retrieval_question: null,
    response: {
      answer: 'Fixture d’abstention : aucun passage ne permet de répondre.',
      abstained: true,
      citations: [],
    },
    web_sources: null,
  }),

  reformulated: () => ({
    conversation_id: 'fixture-conversation-1',
    mode: 'documents',
    turn_index: 1,
    resolved_mode: 'documents',
    retrieval_question: 'fixture : question reformulée pour la recherche',
    response: {
      answer: 'Fixture de réponse après reformulation [1].',
      abstained: false,
      citations: [
        {
          document_id: 'fixture-doc-2',
          chunk_id: 'fixture-doc-2#3',
          source_uri: 'https://exemple.test/fixture/document-2',
          quote: 'Fixture d’extrait : la question recherchée différait de celle posée.',
        },
      ],
    },
    web_sources: null,
  }),

  /** Corps délibérément contradictoire : abstention ET citations. */
  'contradictory-abstention': () => ({
    conversation_id: 'fixture-conversation-1',
    mode: 'documents',
    turn_index: 1,
    resolved_mode: 'documents',
    retrieval_question: null,
    response: {
      answer: 'Fixture contradictoire.',
      abstained: true,
      citations: [
        {
          document_id: 'fixture-doc-1',
          chunk_id: 'fixture-doc-1#0',
          source_uri: 'https://exemple.test/fixture/document-1',
          quote: 'Fixture d’extrait.',
        },
      ],
    },
    web_sources: null,
  }),
};

/** Chaque appel rend un objet NEUF : les tests le modifient par copie. */
export function fixtureBody(name: FixtureName): Record<string, unknown> {
  return FIXTURE_BODIES[name]();
}

/**
 * Requête telle que l'adaptateur la remettrait à un transport.
 *
 * ADR-03 : l'identité n'y figure PAS. Un jeton glissé dans un objet
 * sérialisable se retrouve tôt ou tard dans un journal ou une capture ; le
 * transport le reçoit séparément.
 */
export type EngineRequest = {
  readonly intent: 'ask' | 'close';
  readonly conversationId: string | null;
  readonly mode: RequestableMode | EngineMode;
  readonly question?: string;
};

export type TransportReply = {
  readonly status: number;
  readonly body: unknown;
  readonly retryAfterSeconds?: number;
};

export type EngineTransport = (
  request: EngineRequest,
  context: { signal: AbortSignal; identity: string },
) => Promise<TransportReply>;

type RecordedCall = {
  readonly request: EngineRequest;
  readonly signal: AbortSignal;
  resolve: (reply: TransportReply) => void;
  reject: (error: unknown) => void;
};

/**
 * Transport de test piloté à la main.
 *
 * Aucune temporisation : les tests décident du moment exact où chaque réponse
 * revient. C'est ce qui rend reproductibles les scénarios de réponse tardive,
 * qui dépendraient sinon de l'horloge.
 */
export function createControllableTransport(): {
  transport: EngineTransport;
  calls: RecordedCall[];
  settle: (index: number, reply: TransportReply) => void;
  fail: (index: number, error: unknown) => void;
} {
  const calls: RecordedCall[] = [];

  const transport: EngineTransport = (request, context) =>
    new Promise<TransportReply>((resolve, reject) => {
      calls.push({ request, signal: context.signal, resolve, reject });
    });

  return {
    transport,
    calls,
    settle: (index, reply) => {
      const call = calls[index];
      if (!call) throw new Error(`Aucun appel de transport au rang ${index}`);
      call.resolve(reply);
    },
    fail: (index, error) => {
      const call = calls[index];
      if (!call) throw new Error(`Aucun appel de transport au rang ${index}`);
      call.reject(error);
    },
  };
}
