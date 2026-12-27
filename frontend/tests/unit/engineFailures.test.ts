/**
 * v0.4.a — séparation stricte des trois natures de défaillance.
 *
 * Écrit avant l'implémentation. L'enjeu : qu'aucun chemin de code ne puisse
 * confondre un résultat métier (abstention), une panne du moteur et une panne
 * de transport. La séparation est portée par le TYPE, pas par une convention
 * de nommage.
 */
import { describe, expect, it } from 'vitest';
import { mapHttpFailure, mapTransportError, isBusinessOutcome } from '../../src/engine/failures';
import { parseTurn } from '../../src/engine/parseTurn';
import { fixtureBody, createControllableTransport } from '../../src/engine/fixtures';
import { createEngineSession } from '../../src/engine/session';

describe('taxonomie des statuts du moteur', () => {
  const cas: [number, string, Record<string, unknown>][] = [
    [400, 'rejected', { error: 'invalid_request' }],
    [400, 'rejected', { error: 'invalid_host' }],
    [400, 'rejected', { error: 'invalid_attachment' }],
    [401, 'unauthorized', { error: 'unauthorized' }],
    [403, 'forbidden', { error: 'forbidden' }],
    [404, 'unknown-or-foreign', { error: 'not_found' }],
    [405, 'rejected', { error: 'method_not_allowed' }],
    [409, 'busy', { error: 'conversation_busy' }],
    [409, 'busy', { error: 'write_already_resolved' }],
    [413, 'rejected', { error: 'payload_too_large' }],
    [415, 'rejected', { error: 'unsupported_media_type' }],
    [429, 'capacity', { error: 'conversation_limit' }],
    [500, 'backend', { error: 'internal_error' }],
    [502, 'backend', { error: 'generation_failed' }],
    [502, 'backend', { error: 'backend_error' }],
    [503, 'unavailable', { error: 'document_write_busy' }],
    [503, 'unavailable', { error: 'canonical_index_unavailable' }],
  ];

  it.each(cas)('traduit %i %s', (statut, attendu, corps) => {
    expect(mapHttpFailure(statut, corps).kind).toBe(attendu);
  });

  it('ne recopie pas un code d’erreur imprévu pouvant contenir un secret', async () => {
    const marqueur = 'fixture-secret-ne-jamais-afficher';
    expect(mapHttpFailure(400, { error: marqueur })).toEqual({ kind: 'rejected', reason: 'unknown' });
    const transport = createControllableTransport();
    const session = createEngineSession({ transport: transport.transport, mode: 'documents' });
    session.setIdentity('fixture-identite-sans-secret');
    const enVol = session.ask('Question de fixture');
    transport.settle(0, { status: 400, body: { error: marqueur } });
    await enVol;
    expect(JSON.stringify(session.state())).not.toContain(marqueur);
  });

  it('conserve le motif déclaré par le serveur sans le réécrire', () => {
    const failure = mapHttpFailure(400, { error: 'invalid_host' });
    expect(failure).toEqual({ kind: 'rejected', reason: 'invalid_host' });
  });

  it("distingue les trois portées d'un dépassement de budget", () => {
    expect(mapHttpFailure(429, { error: 'conversation_limit' })).toEqual({ kind: 'capacity', scope: 'conversation' });
    expect(mapHttpFailure(429, { error: 'attachment_limit' })).toEqual({ kind: 'capacity', scope: 'attachment' });
    expect(mapHttpFailure(429, { error: 'write_limit' })).toEqual({ kind: 'capacity', scope: 'write' });
  });

  it("relaie le délai d'attente d'une indisponibilité quand le serveur en fournit un", () => {
    expect(mapHttpFailure(503, { error: 'document_write_busy' }, { retryAfterSeconds: 1 })).toEqual({
      kind: 'unavailable',
      retryAfterMs: 1000,
    });
  });

  it.each([NaN, Infinity, -1, 0.5, '5', 86_401])(
    'ignore une valeur Retry-After invalide (%s) sans inventer de délai', (raw) => {
      expect(mapHttpFailure(503, { error: 'document_write_busy' }, { retryAfterSeconds: raw })).toEqual({
        kind: 'unavailable',
      });
    },
  );

  it.each([0, 86_400])('accepte une valeur Retry-After bornée (%i)', (seconds) => {
    expect(mapHttpFailure(503, { error: 'document_write_busy' }, { retryAfterSeconds: seconds })).toEqual({
      kind: 'unavailable', retryAfterMs: seconds * 1000,
    });
  });

  it("n'invente aucun délai quand le serveur n'en fournit pas", () => {
    expect(mapHttpFailure(503, { error: 'canonical_index_unavailable' })).toEqual({ kind: 'unavailable' });
  });

  it('traite un statut non documenté comme une violation de protocole', () => {
    // Un 204 ou un 418 ne sont dans aucune branche de `http_api.py` : les
    // ranger dans « panne serveur » masquerait une dérive du contrat.
    expect(mapHttpFailure(204, {}).kind).toBe('protocol');
    expect(mapHttpFailure(418, {}).kind).toBe('protocol');
  });

  it("n'exige pas de corps d'erreur exploitable pour classer le statut", () => {
    // Le moteur peut rendre un corps vide ou non JSON ; le statut suffit.
    expect(mapHttpFailure(401, null).kind).toBe('unauthorized');
    expect(mapHttpFailure(500, 'Internal Server Error').kind).toBe('backend');
  });
});

describe('neutralité du 404', () => {
  it('ne distingue pas un identifiant inconnu d\'un identifiant appartenant à autrui', () => {
    const failure = mapHttpFailure(404, { error: 'not_found' });
    expect(failure).toEqual({ kind: 'unknown-or-foreign' });
    // Aucun champ ne doit permettre de deviner laquelle des deux situations
    // s'est produite : la différence révélerait l'existence d'un identifiant
    // d'autrui (§3.6).
    expect(Object.keys(failure)).toEqual(['kind']);
  });
});

describe('les trois natures de défaillance restent disjointes', () => {
  it('range une abstention du côté des résultats métier', () => {
    const result = parseTurn(fixtureBody('abstention'), { mode: 'documents' });
    if (result.kind !== 'turn') throw new Error('fixture invalide');
    expect(isBusinessOutcome(result.turn.outcome)).toBe(true);
    expect(result.turn.outcome.kind).toBe('abstention');
  });

  it("ne range pas une fenêtre de candidats vide du côté des abstentions", () => {
    // §3.4 : le moteur lève GenerationError → 502. C'est une panne de
    // pipeline, et la confondre avec une abstention mentirait à l'utilisateur
    // sur l'état réel du système.
    const failure = mapHttpFailure(502, { error: 'generation_failed' });
    expect(failure.kind).toBe('backend');
    expect(failure.kind).not.toBe('abstention');
  });

  it('range une panne de transport dans sa propre catégorie', () => {
    const failure = mapTransportError(new TypeError('Failed to fetch'));
    expect(failure).toEqual({ kind: 'transport' });
  });

  it("ne confond pas une annulation locale avec une panne de transport", () => {
    const abort = new DOMException('abandon', 'AbortError');
    expect(mapTransportError(abort)).toEqual({ kind: 'aborted' });
  });

  it('les trois natures ne partagent aucun discriminant', () => {
    const metier = 'abstention';
    const pipeline = mapHttpFailure(502, { error: 'generation_failed' }).kind;
    const transport = mapTransportError(new TypeError('Failed to fetch')).kind;
    expect(new Set([metier, pipeline, transport]).size).toBe(3);
  });
});
