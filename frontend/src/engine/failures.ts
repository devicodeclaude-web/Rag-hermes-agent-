/**
 * v0.4.a — traduction des défaillances du moteur.
 *
 * Trois natures strictement séparées, et le typage les rend disjointes :
 *
 *   1. résultat métier     → `EngineOutcome` (`abstention`), statut 200
 *   2. panne du pipeline   → `EngineFailure` `backend`, statut 502
 *   3. panne de transport  → `EngineFailure` `transport`, aucun statut
 *
 * Le piège que ce module existe pour éviter : une fenêtre de candidats vide
 * lève `GenerationError` côté moteur → 502. Ce n'est PAS une abstention, et la
 * confondre mentirait à l'utilisateur sur l'état réel du système.
 */
import type { EngineFailure, EngineOutcome } from './contract';

/** Statuts effectivement produits par `rag_hermes/http_api.py`. */
const STATUTS_DOCUMENTES = [400, 401, 403, 404, 405, 409, 413, 415, 429, 500, 502, 503] as const;
const REJECTION_CODES = new Set([
  'invalid_request', 'invalid_host', 'invalid_attachment', 'invalid_write',
  'method_not_allowed', 'payload_too_large', 'unsupported_media_type',
]);

function readErrorCode(body: unknown): string | null {
  if (typeof body !== 'object' || body === null) return null;
  const code = (body as Record<string, unknown>)['error'];
  return typeof code === 'string' && code.length > 0 ? code : null;
}

/**
 * Traduit une réponse d'erreur du moteur.
 *
 * Le corps n'est jamais requis : le moteur peut rendre un corps vide ou non
 * JSON, et le statut suffit à classer la défaillance.
 */
export function mapHttpFailure(
  status: number,
  body: unknown,
  options: { retryAfterSeconds?: unknown } = {},
): EngineFailure {
  const code = readErrorCode(body);

  if (!(STATUTS_DOCUMENTES as readonly number[]).includes(status)) {
    // Un statut hors du contrat n'est pas « une panne serveur de plus » : le
    // ranger là masquerait une dérive du serveur. C'est une violation de
    // protocole, et elle doit se voir.
    return { kind: 'protocol', field: 'status' };
  }

  switch (status) {
    case 401:
      return { kind: 'unauthorized' };
    case 403:
      return { kind: 'forbidden' };
    case 404:
      // Aucun champ supplémentaire : la moindre nuance révélerait, par
      // différence, l'existence d'un identifiant appartenant à autrui.
      return { kind: 'unknown-or-foreign' };
    case 409:
      return { kind: 'busy' };
    case 429:
      return { kind: 'capacity', scope: scopeFromCode(code) };
    case 500:
    case 502:
      return { kind: 'backend' };
    case 503: {
      const seconds = options.retryAfterSeconds;
      // Delta-seconds HTTP : entier positif ou nul. Borne produit à une journée ;
      // toute valeur anormale est ignorée, jamais convertie implicitement.
      return typeof seconds === 'number' && Number.isSafeInteger(seconds) && seconds >= 0 && seconds <= 86_400
        ? { kind: 'unavailable', retryAfterMs: seconds * 1000 }
        : { kind: 'unavailable' };
    }
    default:
      // 400, 405, 413, 415 : seuls les codes publiquement documentés
      // traversent la frontière. Un corps anormal peut contenir un secret.
      return { kind: 'rejected', reason: code !== null && REJECTION_CODES.has(code) ? code : 'unknown' };
  }
}

function scopeFromCode(code: string | null): 'conversation' | 'attachment' | 'write' {
  if (code === 'attachment_limit') return 'attachment';
  if (code === 'write_limit') return 'write';
  return 'conversation';
}

/**
 * Traduit un échec de transport.
 *
 * Un abandon décidé par l'interface n'est pas une panne du système : le
 * distinguer évite d'afficher une erreur là où l'utilisateur a simplement
 * masqué une réponse.
 */
export function mapTransportError(error: unknown): EngineFailure {
  if (error instanceof DOMException && error.name === 'AbortError') return { kind: 'aborted' };
  if (typeof error === 'object' && error !== null && (error as { name?: string }).name === 'AbortError') {
    return { kind: 'aborted' };
  }
  return { kind: 'transport' };
}

/** Garde de lisibilité : un résultat métier n'est jamais une défaillance. */
export function isBusinessOutcome(value: EngineOutcome | EngineFailure): value is EngineOutcome {
  return value.kind === 'answer' || value.kind === 'abstention';
}
