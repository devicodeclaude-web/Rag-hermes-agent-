/**
 * v0.4.a — machine d'état de session : identité, réponses tardives,
 * transitions de conversation, et distinction masqué / potentiellement actif /
 * fermeture confirmée.
 *
 * Écrit avant l'implémentation. Aucun composant React n'est sollicité : cette
 * couche est volontairement sans interface, pour que l'identité artistique
 * v0.3.3 ne soit touchée par aucune ligne de cette tranche.
 *
 * Le transport est contrôlé à la main par les tests : aucune temporisation
 * réelle, donc aucun test dépendant de l'horloge.
 */
import { describe, expect, it } from 'vitest';
import { createEngineSession } from '../../src/engine/session';
import { createControllableTransport } from '../../src/engine/fixtures';
import { PRESENTATION_LEVELS, projectTurn } from '../../src/engine/presentation';
import { fixtureBody } from '../../src/engine/fixtures';

function sessionDeFixture() {
  const transport = createControllableTransport();
  const session = createEngineSession({ transport: transport.transport, mode: 'documents' });
  session.setIdentity('fixture-identite-a');
  return { transport, session };
}

describe('identité', () => {
  it("n'émet aucune requête tant qu'aucune identité n'est configurée", async () => {
    const transport = createControllableTransport();
    const session = createEngineSession({ transport: transport.transport, mode: 'documents' });
    const outcome = await session.ask('Question');
    expect(outcome).toEqual({ kind: 'no-identity' });
    expect(transport.calls).toHaveLength(0);
  });

  it("purge l'état au changement d'identité", async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await premier;
    expect(session.state().contexts[0]!.turns).toHaveLength(1);

    session.setIdentity('fixture-identite-b');
    expect(session.state().contexts).toHaveLength(1);
    expect(session.state().contexts[0]!.turns).toHaveLength(0);
    expect(session.state().conversationId).toBeNull();
  });

  it("rejette la réponse tardive de l'identité précédente", async () => {
    const { transport, session } = sessionDeFixture();
    const enVol = session.ask('Question 1');
    session.setIdentity('fixture-identite-b');
    // La réponse revient APRÈS le changement d'identité.
    transport.settle(0, { status: 200, body: fixtureBody('answer') });

    expect(await enVol).toEqual({ kind: 'stale-identity' });
    expect(session.state().contexts[0]!.turns).toHaveLength(0);
  });

  it('invalide les opérations en cours au changement d\'identité', async () => {
    const { transport, session } = sessionDeFixture();
    void session.ask('Question 1');
    expect(transport.calls[0]!.signal.aborted).toBe(false);
    session.setIdentity('fixture-identite-b');
    expect(transport.calls[0]!.signal.aborted).toBe(true);
  });

  it('efface toute identité et invalide le transport au démontage', async () => {
    const { transport, session } = sessionDeFixture();
    const enVol = session.ask('Question 1');
    session.setIdentity(null);
    expect(transport.calls[0]!.signal.aborted).toBe(true);
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    expect(await enVol).toEqual({ kind: 'stale-identity' });
    expect(session.state().hasIdentity).toBe(false);
    expect(session.state().contexts[0]!.turns).toHaveLength(0);
    expect(await session.ask('Autre question')).toEqual({ kind: 'no-identity' });
    expect(transport.calls).toHaveLength(1);
  });

  it('ne laisse pas un lecteur modifier les résultats imbriqués dans state()', async () => {
    const { transport, session } = sessionDeFixture();
    const enVol = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await enVol;
    const snapshot = session.state();
    const result = snapshot.contexts[0]!.turns[0]!.result!;
    if (result.outcome.kind !== 'answer') throw new Error('fixture invalide');
    Reflect.set(result.outcome, 'text', 'altéré');
    Reflect.set(result.outcome.citations[0]!, 'quote', 'altéré');
    Reflect.apply(Array.prototype.push, result.outcome.citations, [{ quote: 'ajout parasite' }]);
    const actuel = session.state().contexts[0]!.turns[0]!.result!;
    if (actuel.outcome.kind !== 'answer') throw new Error('fixture invalide');
    expect(actuel.outcome.text).not.toBe('altéré');
    expect(actuel.outcome.citations[0]!.quote).not.toBe('altéré');
    expect(actuel.outcome.citations).toHaveLength(1);
  });

  it('ne laisse pas le résultat de ask() altérer un futur snapshot', async () => {
    const { transport, session } = sessionDeFixture();
    const enVol = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    const rendu = await enVol;
    if (rendu.kind !== 'turn' || rendu.turn.outcome.kind !== 'answer') throw new Error('fixture invalide');
    Reflect.set(rendu.turn.outcome.citations[0]!, 'quote', 'altéré');
    const actuel = session.state().contexts[0]!.turns[0]!.result!;
    if (actuel.outcome.kind !== 'answer') throw new Error('fixture invalide');
    expect(actuel.outcome.citations[0]!.quote).not.toBe('altéré');
  });

  it('ne conserve le jeton dans aucun état sérialisable', async () => {
    const { session } = sessionDeFixture();
    // L'état exposé sert au rendu ; il ne doit jamais transporter le secret,
    // sous peine de le retrouver dans une capture ou un rapport (ADR-03).
    expect(JSON.stringify(session.state())).not.toContain('fixture-identite-a');
  });
});

describe('réponses tardives et masquage', () => {
  it('masque une réponse sans prétendre annuler le calcul serveur', async () => {
    const { transport, session } = sessionDeFixture();
    const enVol = session.ask('Question 1');
    const tour = session.state().contexts[0]!.turns[0]!;
    expect(tour.server).toBe('running');

    session.maskTurn(tour.id);
    expect(session.state().contexts[0]!.turns[0]!.display).toBe('masked');
    expect(session.state().contexts[0]!.turns[0]!.server).toBe('possibly-active');

    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    expect(await enVol).toEqual({ kind: 'masked' });

    const apres = session.state().contexts[0]!.turns[0]!;
    expect(apres.display).toBe('masked');
    expect(apres.server).toBe('settled');
    expect(apres.result).toBeUndefined();
  });

  it('retire aussi une réponse déjà reçue lorsque son tour est masqué', async () => {
    const { transport, session } = sessionDeFixture();
    const enVol = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await enVol;
    const tour = session.state().contexts[0]!.turns[0]!;
    expect(tour.result?.outcome.kind).toBe('answer');
    session.maskTurn(tour.id);
    expect(session.state().contexts[0]!.turns[0]!.display).toBe('masked');
    expect(session.state().contexts[0]!.turns[0]!.result).toBeUndefined();
    expect(transport.calls).toHaveLength(1);
  });

  it('ne rejoue jamais un tour masqué', async () => {
    const { transport, session } = sessionDeFixture();
    const enVol = session.ask('Question 1');
    session.maskTurn(session.state().contexts[0]!.turns[0]!.id);
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await enVol;
    expect(transport.calls).toHaveLength(1);
  });

  it("ne rejoue jamais une opération dont l'issue serveur est incertaine", async () => {
    const { transport, session } = sessionDeFixture();
    const enVol = session.ask('Question 1');
    transport.fail(0, new TypeError('Failed to fetch'));
    expect(await enVol).toEqual({ kind: 'transport' });
    // Une panne de transport laisse l'issue serveur INCONNUE : le tour a pu
    // être traité. Un rejeu automatique consommerait un second tour sur les
    // huit disponibles sans que l'utilisateur l'ait demandé (ADR-04).
    expect(session.state().contexts[0]!.turns[0]!.server).toBe('possibly-active');
    expect(transport.calls).toHaveLength(1);
  });
});

describe('fermeture de conversation', () => {
  it.each([
    [409, { error: 'conversation_busy' }, { kind: 'busy' }],
    [404, { error: 'conversation_not_found' }, { kind: 'unknown-or-foreign' }],
    [502, { error: 'generation_failed' }, { kind: 'backend' }],
  ])('ne déduit ni ouverture ni fermeture d’un HTTP %i lors du close', async (status, body, failure) => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await premier;
    const fermeture = session.requestClose();
    transport.settle(1, { status, body });
    expect(await fermeture).toEqual(failure);
    expect(session.state().closure).toBe('uncertain');
    expect(session.state().contexts[0]).toMatchObject({ reconciliation: 'abandoned', closure: 'unconfirmed' });
    expect(await session.requestClose()).toEqual({ kind: 'refused', reason: 'conversation_busy' });
    expect(await session.ask('Autre question')).toEqual({ kind: 'busy' });
    expect(transport.calls).toHaveLength(2);
  });
  it("refuse la fermeture tant qu'un tour est actif, sans déclarer la session fermée", async () => {
    const { transport, session } = sessionDeFixture();
    void session.ask('Question 1');
    expect(await session.requestClose()).toEqual({ kind: 'refused', reason: 'conversation_busy' });
    expect(session.state().closure).toBe('open');
    // Aucune requête de fermeture n'a même été tentée.
    expect(transport.calls.filter((c) => c.request.intent === 'close')).toHaveLength(0);
  });

  it("refuse la fermeture tant qu'un tour masqué reste potentiellement actif", async () => {
    const { transport, session } = sessionDeFixture();
    const enVol = session.ask('Question 1');
    session.maskTurn(session.state().contexts[0]!.turns[0]!.id);
    expect(await session.requestClose()).toEqual({ kind: 'refused', reason: 'conversation_busy' });
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await enVol;
  });

  it('ne déclare la session fermée que sur confirmation du serveur', async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await premier;

    const fermeture = session.requestClose();
    expect(session.state().closure).toBe('closing');
    transport.settle(1, { status: 200, body: { closed: true } });
    expect(await fermeture).toEqual({ kind: 'closed' });
    expect(session.state().closure).toBe('closed');
  });

  it("n'envoie pas de fermeture sans identifiant de conversation serveur", async () => {
    const { transport, session } = sessionDeFixture();
    const fermeture = session.requestClose();
    if (transport.calls.length) transport.settle(0, { status: 400, body: { error: 'invalid_request' } });
    expect(await fermeture).toEqual({ kind: 'no-conversation' });
    expect(transport.calls).toHaveLength(0);
    expect(session.state().closure).toBe('open');
  });

  it.each([{ closed: false }, null])('refuse une confirmation 200 sans closed true (%j)', async (body) => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await premier;
    const fermeture = session.requestClose();
    transport.settle(1, { status: 200, body });
    expect(await fermeture).toEqual({ kind: 'protocol', field: 'closed' });
    expect(session.state().closure).toBe('uncertain');
    expect(session.state().contexts[0]!.closure).toBe('unconfirmed');
    expect(await session.ask('Question après réponse contradictoire')).toEqual({ kind: 'busy' });
  });

  it('refuse une seconde fermeture tant que la première attend le serveur', async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await premier;
    const fermeture = session.requestClose();
    const double = session.requestClose();
    if (transport.calls.length > 2) transport.settle(2, { status: 409, body: { error: 'conversation_busy' } });
    expect(await double).toEqual({ kind: 'refused', reason: 'conversation_busy' });
    expect(transport.calls).toHaveLength(2);
    transport.settle(1, { status: 200, body: { closed: true } });
    await fermeture;
  });

  it('refuse un nouveau tour pendant la fermeture', async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await premier;
    const fermeture = session.requestClose();
    const nouveau = session.ask('Question 2');
    if (transport.calls.length > 2) transport.settle(2, { status: 409, body: { error: 'conversation_busy' } });
    expect(await nouveau).toEqual({ kind: 'busy' });
    expect(transport.calls).toHaveLength(2);
    transport.settle(1, { status: 200, body: { closed: true } });
    await fermeture;
  });

  it('garde la fermeture incertaine après une perte de transport, sans rejouer ni envoyer', async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await premier;
    const fermeture = session.requestClose();
    transport.fail(1, new TypeError('réseau coupé'));
    expect(await fermeture).toEqual({ kind: 'transport' });
    expect(session.state().closure).toBe('uncertain');
    expect(session.state().contexts[0]!.closure).toBe('unconfirmed');
    expect(await session.ask('Question 2')).toEqual({ kind: 'busy' });
    expect(await session.requestClose()).toEqual({ kind: 'refused', reason: 'conversation_busy' });
    expect(transport.calls).toHaveLength(2);
  });

  it('isole une fermeture incertaine en ouvrant un autre mode sans prétendre clore l’ancien', async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await premier;
    const fermeture = session.requestClose();
    transport.fail(1, new TypeError('réseau coupé'));
    await fermeture;
    session.setRequestedMode('auto');
    expect(session.state().closure).toBe('open');
    expect(session.state().contexts[0]!.closure).toBe('unconfirmed');
    expect(session.state().contexts[0]!.state).toBe('previous');
    void session.ask('Nouvelle conversation');
    expect(transport.calls[2]!.request).toMatchObject({ conversationId: null, mode: 'auto' });
  });

  it("ignore la confirmation de fermeture d'une identité révoquée", async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await premier;

    const fermeture = session.requestClose();
    session.setIdentity('fixture-identite-b');
    expect(transport.calls[1]!.signal.aborted).toBe(true);
    transport.settle(1, { status: 200, body: { closed: true } });
    expect(await fermeture).toEqual({ kind: 'stale-identity' });
    expect(session.state().closure).toBe('open');
    expect(session.state().contexts[0]!.closure).toBe('unconfirmed');
  });

  it('ne déclare ni ouverte ni fermée la session si le serveur refuse', async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await premier;

    const fermeture = session.requestClose();
    transport.settle(1, { status: 409, body: { error: 'conversation_busy' } });
    expect(await fermeture).toEqual({ kind: 'busy' });
    expect(session.state().closure).toBe('uncertain');
  });
});

describe('transitions de conversation', () => {
  it('n’ouvre un contexte de même mode que sur action explicite après perte du premier ID', async () => {
    const { transport, session } = sessionDeFixture();
    const perdu = session.ask('Question 1');
    transport.fail(0, new TypeError('réponse perdue après commit possible'));
    expect(await perdu).toEqual({ kind: 'transport' });
    expect(session.state().conversationId).toBeNull();
    expect(session.state().contexts[0]!.reconciliation).toBe('abandoned');
    expect(await session.ask('Question 1')).toEqual({ kind: 'busy' });
    expect(await session.requestClose()).toEqual({ kind: 'refused', reason: 'conversation_busy' });
    session.setRequestedMode('documents'); // Le même mode n'est pas une nouvelle discussion.
    expect(transport.calls).toHaveLength(1);
    expect(session.state().contexts).toHaveLength(1);

    session.startNewContext();
    expect(session.state().contexts[0]).toMatchObject({ state: 'previous', reconciliation: 'abandoned', closure: 'unconfirmed' });
    expect(session.state().contexts[1]).toMatchObject({ state: 'current', reconciliation: 'ready', closure: 'unconfirmed' });
    const nouveau = session.ask('Question indépendante');
    expect(transport.calls[1]!.request).toMatchObject({ intent: 'ask', mode: 'documents', conversationId: null });
    transport.settle(1, { status: 200, body: fixtureBody('answer') });
    expect(await nouveau).toMatchObject({ kind: 'turn', turn: { turnIndex: 1 } });
  });

  it('ne laisse pas une réponse tardive de l’ancien contexte geler la nouvelle discussion', async () => {
    const { transport, session } = sessionDeFixture();
    const ancien = session.ask('Ancienne question');
    session.startNewContext();
    const nouveau = session.ask('Question indépendante');
    transport.settle(0, { status: 200, body: { conversation_id: 'id-ancien-inexploitable' } });
    expect(await ancien).toMatchObject({ kind: 'protocol' });
    expect(session.state().contexts[0]!.reconciliation).toBe('abandoned');
    expect(session.state().contexts[1]!.reconciliation).toBe('ready');
    transport.settle(1, { status: 200, body: fixtureBody('answer') });
    expect(await nouveau).toMatchObject({ kind: 'turn' });
    expect(session.state().conversationId).toBe('fixture-conversation-1');
    expect(transport.calls).toHaveLength(2);
  });
  it("ne change rien quand le mode demandé est déjà le mode courant", async () => {
    const { session } = sessionDeFixture();
    const avant = session.state().contexts[0]!.id;
    session.setRequestedMode('documents');
    expect(session.state().contexts).toHaveLength(1);
    expect(session.state().contexts[0]!.id).toBe(avant);
  });

  it('ouvre une nouvelle conversation quand le mode moteur change', async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await premier;
    expect(session.state().conversationId).toBe('fixture-conversation-1');

    session.setRequestedMode('auto');

    const etat = session.state();
    expect(etat.conversationId).toBeNull();
    expect(etat.requestedMode).toBe('auto');
    expect(etat.contexts).toHaveLength(2);
  });

  it('conserve les anciens tours en les marquant comme contexte antérieur', async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await premier;

    session.setRequestedMode('auto');
    const [ancien, courant] = session.state().contexts;
    expect(ancien!.state).toBe('previous');
    expect(ancien!.mode).toBe('documents');
    expect(ancien!.turns).toHaveLength(1);
    expect(courant!.state).toBe('current');
    expect(courant!.turns).toHaveLength(0);
  });

  it("ne transfère pas l'ancien contexte dans la nouvelle conversation", async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await premier;

    session.setRequestedMode('auto');
    void session.ask('Question 2');

    const requete = transport.calls[1]!.request;
    expect(requete.conversationId).toBeNull();
    expect(requete.mode).toBe('auto');
    expect(JSON.stringify(requete)).not.toContain('Question 1');
  });

  it('termine un ancien tour dans son contexte sans contaminer le nouveau mode', async () => {
    const { transport, session } = sessionDeFixture();
    const ancienTour = session.ask('Question documentaire');
    session.setRequestedMode('auto');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });

    expect(await ancienTour).toMatchObject({ kind: 'turn', turn: { requestedMode: 'documents' } });
    expect(session.state().contexts[0]!.turns[0]!.result?.requestedMode).toBe('documents');
    expect(session.state().contexts[1]!.turns).toHaveLength(0);
    expect(session.state().conversationId).toBeNull();

    void session.ask('Question auto');
    expect(transport.calls[1]!.request).toMatchObject({ conversationId: null, mode: 'auto' });
  });

  it("ne déclare pas fermée la conversation abandonnée lors d'un changement de mode", async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await premier;

    session.setRequestedMode('auto');
    // Le serveur n'a rien confirmé : prétendre que l'ancienne conversation est
    // close serait une affirmation non vérifiée (ADR-05).
    expect(session.state().contexts[0]!.closure).toBe('unconfirmed');
  });
});

describe('niveaux de présentation — ADR-05', () => {
  it("n'émet aucune requête lors d'un changement de niveau", async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('reformulated') });
    await premier;
    const tour = session.state().contexts[0]!.turns[0]!.result!;

    const avant = transport.calls.length;
    PRESENTATION_LEVELS.forEach((niveau) => projectTurn(tour, niveau));
    expect(transport.calls).toHaveLength(avant);
  });

  it('projette la même réponse sans jamais la modifier', async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await premier;
    const tour = session.state().contexts[0]!.turns[0]!.result!;

    const projections = PRESENTATION_LEVELS.map((niveau) => projectTurn(tour, niveau));
    projections.forEach((projection) => {
      expect(projection.answer).toBe(tour.outcome.kind === 'answer' ? tour.outcome.text : '');
    });
  });

  it('révèle le mode demandé seulement à Expert, depuis le tour validé', async () => {
    const { transport, session } = sessionDeFixture();
    const pending = session.ask('Question de fixture');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await pending;
    const turn = session.state().contexts[0]!.turns[0]!.result!;
    expect(projectTurn(turn, 'essentiel').requestedMode).toBeNull();
    expect(projectTurn(turn, 'professionnel').requestedMode).toBeNull();
    expect(projectTurn(turn, 'expert').requestedMode).toBe('documents');
  });

  it('rend la reformulation consultable dans les trois niveaux', async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('reformulated') });
    await premier;
    const tour = session.state().contexts[0]!.turns[0]!.result!;

    PRESENTATION_LEVELS.forEach((niveau) => {
      expect(projectTurn(tour, niveau).retrievalQuestion).toBe(
        'fixture : question reformulée pour la recherche',
      );
    });
  });

  it("n'expose de score de confiance à aucun niveau", async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await premier;
    const tour = session.state().contexts[0]!.turns[0]!.result!;

    PRESENTATION_LEVELS.forEach((niveau) => {
      const projection = JSON.stringify(projectTurn(tour, niveau));
      expect(projection).not.toMatch(/score|confiance|confidence|rank/i);
    });
  });
});

describe('erreurs du moteur dans la session', () => {
  it.each([
    [404, { error: 'conversation_not_found' }, { kind: 'unknown-or-foreign' }],
    [409, { error: 'conversation_busy' }, { kind: 'busy' }],
    [502, { error: 'generation_failed' }, { kind: 'backend' }],
    [401, { error: 'unauthorized' }, { kind: 'unauthorized' }],
  ])('abandonne après HTTP %i sans révéler le motif du 404 ni relancer le transport', async (status, body, failure) => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await premier;
    const second = session.ask('Question 2');
    transport.settle(1, { status, body });
    expect(await second).toEqual(failure);
    expect(session.state().contexts[0]!.reconciliation).toBe('abandoned');
    expect(session.state().contexts[0]!.closure).toBe('unconfirmed');
    expect(await session.ask('Question 2')).toEqual({ kind: 'busy' });
    expect(await session.requestClose()).toEqual({ kind: 'refused', reason: 'conversation_busy' });
    expect(transport.calls).toHaveLength(2);
  });
  it('gèle le contexte après un 200 non conforme sans nouvel ask ni close, même si le premier ID est perdu', async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: { conversation_id: 'fixture-id-perdu' } });
    expect(await premier).toMatchObject({ kind: 'protocol' });
    expect(session.state().conversationId).toBeNull();
    expect(session.state().contexts[0]!.reconciliation).toBe('abandoned');
    expect(session.state().contexts[0]!.closure).toBe('unconfirmed');
    expect(await session.ask('Question 1')).toEqual({ kind: 'busy' });
    expect(await session.requestClose()).toEqual({ kind: 'refused', reason: 'conversation_busy' });
    expect(transport.calls).toHaveLength(1);
  });
  it("n'enregistre aucun résultat quand le corps est non conforme", async () => {
    const { transport, session } = sessionDeFixture();
    const enVol = session.ask('Question 1');
    transport.settle(0, { status: 200, body: { conversation_id: 'x' } });
    expect(await enVol).toMatchObject({ kind: 'protocol' });
    const tour = session.state().contexts[0]!.turns[0]!;
    expect(tour.result).toBeUndefined();
    expect(tour.failure).toMatchObject({ kind: 'protocol' });
    // Un 200 a bien été rendu : le serveur a traité le tour.
    expect(tour.server).toBe('settled');
  });

  it('refuse un deuxième tour simultané au lieu de créer deux conversations concurrentes', async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    const second = session.ask('Question 2');
    const nombreAppels = transport.calls.length;
    if (nombreAppels > 1) transport.settle(1, { status: 409, body: { error: 'conversation_busy' } });
    expect(await second).toEqual({ kind: 'busy' });
    expect(transport.calls).toHaveLength(1);
    expect(session.state().contexts[0]!.turns).toHaveLength(1);
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await premier;
  });

  it('refuse un deuxième rang identique après un tour confirmé', async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await premier;
    const second = session.ask('Question 2');
    transport.settle(1, { status: 200, body: fixtureBody('answer') });
    expect(await second).toEqual({ kind: 'protocol', field: 'turn_index' });
    expect(session.state().contexts[0]!.turns[1]!.result).toBeUndefined();
  });

  it('refuse un premier rang supérieur à un pour une nouvelle conversation', async () => {
    const { transport, session } = sessionDeFixture();
    const enVol = session.ask('Question 1');
    transport.settle(0, { status: 200, body: { ...fixtureBody('answer'), turn_index: 2 } });
    expect(await enVol).toEqual({ kind: 'protocol', field: 'turn_index' });
    expect(session.state().conversationId).toBeNull();
  });

  it('compte un tour confirmé même si sa réponse est masquée', async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    session.maskTurn(session.state().contexts[0]!.turns[0]!.id);
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    expect(await premier).toEqual({ kind: 'masked' });
    const second = session.ask('Question 2');
    transport.settle(1, { status: 200, body: { ...fixtureBody('answer'), turn_index: 2 } });
    expect(await second).toMatchObject({ kind: 'turn', turn: { turnIndex: 2 } });
  });

  it('ne déduit pas le rang d’une réponse 200 devenue inexploitable et bloque un troisième tour', async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await premier;
    const deuxième = session.ask('Question 2');
    transport.settle(1, { status: 200, body: { conversation_id: 'fixture-conversation-1' } });
    expect(await deuxième).toMatchObject({ kind: 'protocol' });
    const troisième = session.ask('Question 3');
    expect(await troisième).toEqual({ kind: 'busy' });
    expect(transport.calls).toHaveLength(2);
    expect(session.state().contexts[0]!.reconciliation).toBe('abandoned');
  });

  it('conserve la nature exacte de la panne sur le tour concerné', async () => {
    const { transport, session } = sessionDeFixture();
    const enVol = session.ask('Question 1');
    transport.settle(0, { status: 502, body: { error: 'generation_failed' } });
    expect(await enVol).toEqual({ kind: 'backend' });
    expect(session.state().contexts[0]!.turns[0]!.failure).toEqual({ kind: 'backend' });
  });

  it("mémorise l'identifiant de conversation rendu par le premier tour", async () => {
    const { transport, session } = sessionDeFixture();
    const premier = session.ask('Question 1');
    expect(transport.calls[0]!.request.conversationId).toBeNull();
    transport.settle(0, { status: 200, body: fixtureBody('answer') });
    await premier;

    void session.ask('Question 2');
    expect(transport.calls[1]!.request.conversationId).toBe('fixture-conversation-1');
  });
});
