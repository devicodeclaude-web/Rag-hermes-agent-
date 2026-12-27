/**
 * v0.4.a — validation À L'EXÉCUTION du corps rendu par le moteur.
 *
 * Raison d'être : le typage TypeScript disparaît à la compilation. Déclarer
 * `body as TurnPayload` ne vérifie rien ; la première réponse mal formée se
 * propagerait jusqu'au rendu sous forme d'`undefined`.
 *
 * Règle tenue ici : tout champ manquant, de mauvais type, hors domaine ou
 * contradictoire produit une erreur de PROTOCOLE nommant le champ fautif.
 * Jamais une valeur par défaut silencieuse.
 */
import {
  ALLOWED_RESOLUTIONS,
  ENGINE_MODES,
  isLinkableUri,
  type AdapterResult,
  type Citation,
  type EngineMode,
  type RequestableMode,
  type WebSource,
} from './contract';

type Dict = Record<string, unknown>;

function protocolFailure(field: string): AdapterResult {
  return { kind: 'protocol', field };
}

function isDict(value: unknown): value is Dict {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function nonEmptyString(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}

function isEngineMode(value: unknown): value is EngineMode {
  return typeof value === 'string' && (ENGINE_MODES as readonly string[]).includes(value);
}

/**
 * @param body    corps brut, de type `unknown` : c'est tout l'intérêt.
 * @param expected mode demandé, et identifiant de conversation attendu quand
 *                 une conversation est déjà ouverte.
 */
export function parseTurn(
  body: unknown,
  expected: { mode: RequestableMode; conversationId?: string | null },
): AdapterResult {
  if (!isDict(body)) return protocolFailure('body');

  const conversationId = body['conversation_id'];
  if (!nonEmptyString(conversationId)) return protocolFailure('conversation_id');
  if (expected.conversationId != null && conversationId !== expected.conversationId) {
    // Une réponse rattachée à une autre conversation ne doit jamais être
    // affichée dans celle-ci, même si tout le reste du corps est valide.
    return protocolFailure('conversation_id');
  }

  const turnIndex = body['turn_index'];
  if (typeof turnIndex !== 'number' || !Number.isInteger(turnIndex) || turnIndex < 1) {
    return protocolFailure('turn_index');
  }

  const mode = body['mode'];
  if (!isEngineMode(mode)) return protocolFailure('mode');
  if (mode !== expected.mode) {
    // §3.2 : le mode est immuable pour la durée d'une conversation. Un serveur
    // qui en renvoie un autre contredit son propre contrat.
    return protocolFailure('mode');
  }

  const resolvedMode = body['resolved_mode'];
  if (!isEngineMode(resolvedMode)) return protocolFailure('resolved_mode');
  if (!ALLOWED_RESOLUTIONS[expected.mode].includes(resolvedMode)) {
    // Un repli vers un mode non autorisé pour la demande serait un glissement
    // silencieux vers une capacité non exposée (ADR-02).
    return protocolFailure('resolved_mode');
  }

  const retrievalQuestion = body['retrieval_question'];
  if (retrievalQuestion !== null && !nonEmptyString(retrievalQuestion)) {
    // L'absence du champ n'équivaut pas à `null` : le moteur le rend toujours,
    // et le supposer absent masquerait une reformulation réelle.
    return protocolFailure('retrieval_question');
  }

  const response = body['response'];
  if (!isDict(response)) return protocolFailure('response');

  const answer = response['answer'];
  if (typeof answer !== 'string') return protocolFailure('response.answer');

  const abstained = response['abstained'];
  if (typeof abstained !== 'boolean') return protocolFailure('response.abstained');

  const rawCitations = response['citations'];
  if (!Array.isArray(rawCitations)) return protocolFailure('response.citations');
  if (resolvedMode === 'general' && rawCitations.length > 0) {
    return protocolFailure('response.citations');
  }

  const rawWebSourcesValue = body['web_sources'];
  if (rawWebSourcesValue !== null && !Array.isArray(rawWebSourcesValue)) {
    return protocolFailure('web_sources');
  }
  // Le moteur rend null hors recherche web ; le champ absent reste une erreur.
  const rawWebSources: unknown[] = rawWebSourcesValue === null ? [] : rawWebSourcesValue;
  if (resolvedMode !== 'websearch' && rawWebSources.length > 0) {
    return protocolFailure('web_sources');
  }

  if (abstained) {
    // Une abstention porteuse de sources se contredit elle-même : le moteur
    // déclare n'avoir rien pu affirmer tout en exhibant des appuis.
    if (rawCitations.length > 0) return protocolFailure('response.citations');
    if (rawWebSources.length > 0) return protocolFailure('web_sources');
    return {
      kind: 'turn',
      turn: {
        conversationId,
        turnIndex,
        requestedMode: expected.mode,
        resolvedMode,
        retrievalQuestion: retrievalQuestion === null ? null : retrievalQuestion,
        outcome: { kind: 'abstention', text: answer },
      },
    };
  }

  const citations: Citation[] = [];
  for (let index = 0; index < rawCitations.length; index += 1) {
    const parsed = parseCitation(rawCitations[index], index);
    if (typeof parsed === 'string') return protocolFailure(parsed);
    citations.push(parsed);
  }

  const webSources: WebSource[] = [];
  for (let index = 0; index < rawWebSources.length; index += 1) {
    const parsed = parseWebSource(rawWebSources[index], index);
    if (typeof parsed === 'string') return protocolFailure(parsed);
    webSources.push(parsed);
  }

  return {
    kind: 'turn',
    turn: {
      conversationId,
      turnIndex,
      requestedMode: expected.mode,
      resolvedMode,
      retrievalQuestion: retrievalQuestion === null ? null : retrievalQuestion,
      outcome: { kind: 'answer', text: answer, citations, webSources },
    },
  };
}

/** Renvoie la citation validée, ou le chemin du champ fautif. */
function parseCitation(raw: unknown, index: number): Citation | string {
  const at = `response.citations[${index}]`;
  if (!isDict(raw)) return at;
  if (!nonEmptyString(raw['document_id'])) return `${at}.document_id`;
  if (!nonEmptyString(raw['chunk_id'])) return `${at}.chunk_id`;
  if (!nonEmptyString(raw['source_uri'])) return `${at}.source_uri`;
  if (typeof raw['quote'] !== 'string') return `${at}.quote`;

  const sourceUri = raw['source_uri'];
  // Reconstruction champ par champ, jamais par copie de l'objet reçu : un
  // champ surnuméraire — un « score » par exemple — ne doit pas pouvoir se
  // faufiler jusqu'au rendu et s'y faire passer pour une garantie du moteur.
  return {
    documentId: raw['document_id'],
    chunkId: raw['chunk_id'],
    sourceUri,
    // L'extrait traverse TEL QUEL : l'assainir ici masquerait le problème.
    // C'est au rendu de ne jamais l'interpréter comme du balisage.
    quote: raw['quote'],
    linkable: isLinkableUri(sourceUri),
  };
}

/** Renvoie la source web validée, ou le chemin du champ fautif. */
function parseWebSource(raw: unknown, index: number): WebSource | string {
  const at = `web_sources[${index}]`;
  if (!isDict(raw)) return at;
  if (!nonEmptyString(raw['title'])) return `${at}.title`;
  if (!nonEmptyString(raw['url'])) return `${at}.url`;
  const url = raw['url'];
  return { title: raw['title'], url, linkable: isLinkableUri(url) };
}
