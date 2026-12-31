/**
 * v0.4.a — machine d'état de session.
 *
 * Couche délibérément SANS interface : aucun composant React, aucun style,
 * aucune dépendance au DOM. L'identité artistique v0.3.3 n'est touchée par
 * aucune ligne de cette tranche.
 *
 * Elle tient quatre engagements que le moteur ne tient pas pour nous :
 *
 *   ADR-03 — le jeton ne figure dans aucun état sérialisable, et un changement
 *            d'identité purge l'état, invalide les opérations en cours et
 *            rejette les réponses tardives de l'identité précédente.
 *   ADR-04 — masquer une réponse n'annule rien : le tour reste potentiellement
 *            actif côté serveur, et n'est JAMAIS rejoué automatiquement.
 *   ADR-05 — changer de mode moteur ouvre une nouvelle conversation ; les
 *            anciens tours restent visibles, marqués, et non transférés.
 *   §3.8   — rien n'est persistant : cet état vit dans la mémoire du процесс.
 */
import type { EngineFailure, RequestableMode, TurnResult } from './contract';
import type { EngineRequest, EngineTransport, TransportReply } from './fixtures';
import { mapHttpFailure, mapTransportError } from './failures';
import { parseTurn } from './parseTurn';

export type TurnDisplay = 'pending' | 'shown' | 'masked';

/**
 * État SERVEUR du tour, distinct de son état d'affichage.
 *
 * `possibly-active` est la valeur honnête quand l'issue est inconnue : réponse
 * masquée, ou transport tombé. Le serveur a pu traiter le tour et il compte
 * dans les huit disponibles.
 */
export type TurnServerState = 'running' | 'settled' | 'possibly-active';

export type SessionTurn = {
  readonly id: string;
  readonly question: string;
  display: TurnDisplay;
  server: TurnServerState;
  result?: TurnResult;
  failure?: EngineFailure;
};

export type SessionContext = {
  readonly id: string;
  readonly mode: RequestableMode;
  state: 'current' | 'previous';
  /** `confirmed` seulement après un 200 du serveur. Jamais par déduction. */
  closure: 'unconfirmed' | 'confirmed';
  /** Abandon du seul contexte client : ne préjuge jamais d'une fermeture serveur. */
  reconciliation: 'ready' | 'abandoned';
  turns: SessionTurn[];
};

export type SessionState = {
  readonly requestedMode: RequestableMode;
  readonly conversationId: string | null;
  readonly closure: 'open' | 'closing' | 'uncertain' | 'closed';
  /** Booléen, jamais le jeton : un secret dans un état sérialisable finit en capture. */
  readonly hasIdentity: boolean;
  readonly contexts: SessionContext[];
};

export type AskOutcome =
  | { readonly kind: 'turn'; readonly turn: TurnResult }
  | { readonly kind: 'no-identity' }
  | { readonly kind: 'stale-identity' }
  | { readonly kind: 'masked' }
  | EngineFailure;

export type CloseOutcome =
  | { readonly kind: 'closed' }
  | { readonly kind: 'stale-identity' }
  | { readonly kind: 'refused'; readonly reason: 'conversation_busy' }
  | { readonly kind: 'no-identity' }
  | { readonly kind: 'no-conversation' }
  | EngineFailure;

export type EngineSession = {
  state(): SessionState;
  setIdentity(handle: string | null): void;
  setRequestedMode(mode: RequestableMode): void;
  /** Action explicite : abandonne le contexte client, sans fermer la session serveur. */
  startNewContext(): void;
  ask(question: string): Promise<AskOutcome>;
  maskTurn(turnId: string): void;
  requestClose(): Promise<CloseOutcome>;
};

export function createEngineSession(options: {
  transport: EngineTransport;
  mode: RequestableMode;
}): EngineSession {
  const { transport } = options;

  // Hors de l'état exposé, et volontairement : ADR-03.
  let identity: string | null = null;
  let generation = 0;

  let requestedMode: RequestableMode = options.mode;
  let conversationId: string | null = null;
  let closure: SessionState['closure'] = 'open';
  let counter = 0;
  let contexts: SessionContext[] = [];
  let inFlight: AbortController[] = [];
  // Uniquement les rangs CONFIRMÉS par le serveur ; aucun comptage de tours
  // affichés, masqués ou potentiellement traités n'entre dans ce calcul.
  const nextExpectedIndex = new WeakMap<SessionContext, number | null>();

  function newContext(mode: RequestableMode): SessionContext {
    counter += 1;
    const context: SessionContext = { id: `ctx-${counter}`, mode, state: 'current', closure: 'unconfirmed', reconciliation: 'ready', turns: [] };
    nextExpectedIndex.set(context, 1);
    return context;
  }

  contexts = [newContext(requestedMode)];

  function currentContext(): SessionContext {
    return contexts[contexts.length - 1]!;
  }

  function release(controller: AbortController): void {
    inFlight = inFlight.filter((candidate) => candidate !== controller);
  }

  function reveal(turn: SessionTurn): void {
    // Un tour masqué le reste : l'arrivée d'une réponse ne le ramène pas à
    // l'écran, sinon « masquer » ne voudrait rien dire.
    if (turn.display === 'pending') turn.display = 'shown';
  }

  function state(): SessionState {
    return {
      requestedMode,
      conversationId,
      closure,
      hasIdentity: identity !== null,
      contexts: contexts.map((context) => ({
        ...context,
        turns: context.turns.map((turn) => ({
          ...turn,
          // Le typage readonly est effacé à l'exécution : ne jamais rendre une
          // référence interne à la réponse, aux citations ou à leurs tableaux.
          result: turn.result === undefined ? undefined : structuredClone(turn.result),
          failure: turn.failure === undefined ? undefined : { ...turn.failure },
        })),
      })),
    };
  }

  function setIdentity(handle: string | null): void {
    // L'ordre compte : invalider AVANT de purger, pour qu'aucune opération ne
    // survive à l'ancienne identité.
    inFlight.forEach((controller) => controller.abort());
    inFlight = [];
    identity = handle;
    generation += 1;
    conversationId = null;
    closure = 'open';
    contexts = [newContext(requestedMode)];
  }

  function setRequestedMode(mode: RequestableMode): void {
    if (mode === requestedMode) return;
    // §3.2 : le mode est immuable pour la durée d'une conversation. Il faut
    // donc en ouvrir une nouvelle — sans prétendre que l'ancienne est close,
    // puisque le serveur n'a rien confirmé.
    requestedMode = mode;
    startNewContext();
  }

  function startNewContext(): void {
    // Abandon local des opérations encore en vol ; le signal n'annule rien
    // côté serveur et une réponse tardive ne rouvre jamais l'ancien contexte.
    inFlight.forEach((controller) => controller.abort());
    inFlight = [];
    currentContext().state = 'previous';
    conversationId = null;
    closure = 'open';
    contexts.push(newContext(requestedMode));
  }

  async function ask(question: string): Promise<AskOutcome> {
    if (identity === null) return { kind: 'no-identity' };
    if (closure !== 'open' || currentContext().reconciliation === 'abandoned' || currentContext().turns.some((turn) =>
      turn.server === 'running' || turn.server === 'possibly-active'
    )) return { kind: 'busy' };

    const askedGeneration = generation;
    const askedIdentity = identity;
    const context = currentContext();
    const askedMode = context.mode;
    const askedConversationId = conversationId;
    const expectedIndex = askedConversationId === null ? 1 : nextExpectedIndex.get(context) ?? null;
    counter += 1;
    const turn: SessionTurn = {
      id: `turn-${counter}`,
      question,
      display: 'pending',
      server: 'running',
    };
    context.turns.push(turn);

    const controller = new AbortController();
    inFlight.push(controller);

    const request: EngineRequest = {
      intent: 'ask',
      // `null` au premier tour : le serveur attribue l'identifiant. Aucun
      // contexte antérieur n'est recopié ici (ADR-05).
      conversationId: askedConversationId,
      mode: askedMode,
      question,
    };

    let reply: TransportReply;
    try {
      reply = await transport(request, { signal: controller.signal, identity: askedIdentity });
    } catch (error) {
      release(controller);
      if (askedGeneration !== generation) return { kind: 'stale-identity' };
      if (askedConversationId !== null) nextExpectedIndex.set(context, null);
      context.reconciliation = 'abandoned';
      const failure = mapTransportError(error);
      // L'issue serveur est INCONNUE : le tour a pu être traité et compter
      // dans les huit disponibles. Aucun rejeu automatique (ADR-04).
      turn.server = 'possibly-active';
      turn.failure = failure;
      reveal(turn);
      return failure;
    }
    release(controller);

    // Réponse tardive d'une identité révoquée : elle n'est ni rendue, ni
    // enregistrée. Le tour auquel elle appartenait a déjà été purgé.
    if (askedGeneration !== generation) return { kind: 'stale-identity' };

    if (reply.status !== 200) {
      if (askedConversationId !== null) nextExpectedIndex.set(context, null);
      context.reconciliation = 'abandoned';
      const failure = mapHttpFailure(reply.status, reply.body, {
        retryAfterSeconds: reply.retryAfterSeconds,
      });
      turn.server = 'settled';
      turn.failure = failure;
      reveal(turn);
      return failure;
    }

    const parsed = parseTurn(reply.body, { mode: askedMode, conversationId: askedConversationId });
    // Le serveur a rendu un 200 : il a traité le tour, même si le corps est
    // inexploitable.
    turn.server = 'settled';

    if (parsed.kind !== 'turn') {
      nextExpectedIndex.set(context, null);
      context.reconciliation = 'abandoned';
      turn.failure = parsed;
      reveal(turn);
      return parsed;
    }
    if (expectedIndex !== null && parsed.turn.turnIndex !== expectedIndex) {
      // Un 200 a pu faire avancer le serveur ; ne pas inventer le prochain rang.
      nextExpectedIndex.set(context, null);
      context.reconciliation = 'abandoned';
      const failure: EngineFailure = { kind: 'protocol', field: 'turn_index' };
      turn.failure = failure;
      reveal(turn);
      return failure;
    }
    nextExpectedIndex.set(context, parsed.turn.turnIndex + 1);

    if (currentContext() === context) conversationId = parsed.turn.conversationId;

    if (turn.display === 'masked') {
      // La réponse est arrivée et n'est pas affichée. Elle n'est pas non plus
      // conservée : la rendre plus tard contredirait le masquage.
      return { kind: 'masked' };
    }

    turn.result = parsed.turn;
    turn.display = 'shown';
    return { kind: 'turn', turn: structuredClone(parsed.turn) };
  }

  function maskTurn(turnId: string): void {
    for (const context of contexts) {
      for (const turn of context.turns) {
        if (turn.id !== turnId) continue;
        turn.display = 'masked';
        turn.result = undefined;
        // Rien n'est annulé côté serveur : il n'existe aucune route pour cela.
        if (turn.server === 'running') turn.server = 'possibly-active';
        return;
      }
    }
  }

  async function requestClose(): Promise<CloseOutcome> {
    if (identity === null) return { kind: 'no-identity' };
    if (closure !== 'open' || currentContext().reconciliation === 'abandoned') return { kind: 'refused', reason: 'conversation_busy' };

    const context = currentContext();
    const closingGeneration = generation;
    const encoreActif = context.turns.some(
      (turn) => turn.server === 'running' || turn.server === 'possibly-active',
    );
    if (encoreActif) {
      // Le serveur répondrait 409 ; autant ne pas consommer la requête, et
      // surtout ne pas laisser croire que la conversation est libérée.
      return { kind: 'refused', reason: 'conversation_busy' };
    }
    if (conversationId === null) return { kind: 'no-conversation' };

    closure = 'closing';
    const controller = new AbortController();
    inFlight.push(controller);

    let reply: TransportReply;
    try {
      reply = await transport(
        { intent: 'close', conversationId, mode: requestedMode },
        { signal: controller.signal, identity },
      );
    } catch (error) {
      release(controller);
      if (closingGeneration !== generation || currentContext() !== context) return { kind: 'stale-identity' };
      // L'envoi a pu atteindre le serveur : sans réponse, « open » serait une
      // déduction non fondée. Bloquer les tours et tout rejeu de fermeture.
      closure = 'uncertain';
      context.reconciliation = 'abandoned';
      return mapTransportError(error);
    }
    release(controller);
    if (closingGeneration !== generation || currentContext() !== context) return { kind: 'stale-identity' };

    if (reply.status !== 200) {
      closure = 'uncertain';
      context.reconciliation = 'abandoned';
      return mapHttpFailure(reply.status, reply.body, { retryAfterSeconds: reply.retryAfterSeconds });
    }
    if (typeof reply.body !== 'object' || reply.body === null ||
        (reply.body as Record<string, unknown>)['closed'] !== true) {
      // 200 ne suffit pas à confirmer la fermeture, mais ne prouve pas non plus
      // que le serveur a laissé la conversation ouverte.
      closure = 'uncertain';
      context.reconciliation = 'abandoned';
      return { kind: 'protocol', field: 'closed' };
    }

    closure = 'closed';
    context.closure = 'confirmed';
    return { kind: 'closed' };
  }

  return { state, setIdentity, setRequestedMode, startNewContext, ask, maskTurn, requestClose };
}
