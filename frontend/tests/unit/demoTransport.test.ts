import { describe, expect, it } from 'vitest';
import { createEngineSession } from '../../src/engine/session';
import { projectTurn } from '../../src/engine/presentation';
import { createDemoFixtureTransport } from '../../src/engine/demoTransport';
import { demoAnswerBody } from '../../src/engine/demoBodies';

describe('transport fictif traversant la vraie chaîne de validation', () => {
  it('valide une réponse puis projette trois lectures sans nouvelle requête', async () => {
    const demo = createDemoFixtureTransport(0);
    const session = createEngineSession({ transport: demo.transport, mode: 'auto' });
    session.setIdentity('identite-fictive-locale');
    const reply = await session.ask('Question de démonstration');
    expect(reply.kind).toBe('turn');
    if (reply.kind !== 'turn') return;
    expect(reply.turn.requestedMode).toBe('auto');
    expect(reply.turn.outcome.kind).toBe('answer');
    expect(reply.turn.retrievalQuestion).toContain('fixture');
    const projections = ['essentiel', 'professionnel', 'expert'] as const;
    const views = projections.map((level) => projectTurn(reply.turn, level));
    expect(views.map((view) => view.answer)).toEqual([reply.turn.outcome.text, reply.turn.outcome.text, reply.turn.outcome.text]);
    expect(views.map((view) => view.requestedMode)).toEqual([null, null, 'auto']);
    expect(demo.calls()).toBe(1);
  });

  it('enchaîne les rangs confirmés et sépare une nouvelle session de démonstration', async () => {
    const demo = createDemoFixtureTransport(0);
    const session = createEngineSession({ transport: demo.transport, mode: 'auto' });
    session.setIdentity('identite-fictive-locale');
    const one = await session.ask('Une');
    const two = await session.ask('Deux');
    expect(one.kind).toBe('turn');
    expect(two.kind).toBe('turn');
    if (one.kind !== 'turn' || two.kind !== 'turn') return;
    expect([one.turn.turnIndex, two.turn.turnIndex]).toEqual([1, 2]);
    expect(two.turn.conversationId).toBe(one.turn.conversationId);
    session.setRequestedMode('documents');
    const three = await session.ask('Trois');
    expect(three.kind).toBe('turn');
    if (three.kind !== 'turn') return;
    expect(three.turn.turnIndex).toBe(1);
    expect(three.turn.conversationId).not.toBe(one.turn.conversationId);
    expect(session.state().contexts[0]?.state).toBe('previous');
  });

  it('alterne réponse courte, longue multisource et multilingue dans un fil confirmé', async () => {
    const demo = createDemoFixtureTransport(0);
    const session = createEngineSession({ transport: demo.transport, mode: 'auto' });
    session.setIdentity('identite-fictive-locale');
    const outcomes = [await session.ask('Une'), await session.ask('Deux'), await session.ask('Trois')];
    expect(outcomes.every((outcome) => outcome.kind === 'turn')).toBe(true);
    if (outcomes[0]?.kind !== 'turn' || outcomes[1]?.kind !== 'turn' || outcomes[2]?.kind !== 'turn') return;
    const turns = [outcomes[0].turn, outcomes[1].turn, outcomes[2].turn];
    expect(turns.map((turn) => turn.turnIndex)).toEqual([1, 2, 3]);
    expect(turns[0]?.outcome.text).toContain('Réponse de démonstration');
    expect(turns[1]?.outcome.text).toContain('Réponse longue de démonstration');
    expect(turns[2]?.outcome.text).toContain('Auf Deutsch');
    expect(turns[1]?.outcome.kind).toBe('answer');
    if (turns[1]?.outcome.kind === 'answer') expect(turns[1].outcome.citations).toHaveLength(3);
  });

  it('reconstruit les citations entre deux lectures fictives sans fuite mutable', () => {
    const first = demoAnswerBody(2);
    first.citations[0]!.quote = 'Extrait muté localement';
    first.citations.push({ document_id: 'ajout', chunk_id: 'ajout', source_uri: 'https://exemple.test/ajout', quote: 'Ajout' });
    const second = demoAnswerBody(2);
    expect(second.citations).toHaveLength(3);
    expect(second.citations[0]?.quote).not.toBe('Extrait muté localement');
  });

  it('rend une abstention sans citation et gèle le contexte après une erreur backend', async () => {
    const demo = createDemoFixtureTransport(0);
    const session = createEngineSession({ transport: demo.transport, mode: 'documents' });
    session.setIdentity('identite-fictive-locale');
    demo.setScenario('abstention');
    const abstained = await session.ask('Sans preuve');
    expect(abstained.kind).toBe('turn');
    if (abstained.kind !== 'turn') return;
    expect(projectTurn(abstained.turn, 'expert')).toMatchObject({ abstained: true, citations: [] });
    demo.setScenario('error');
    expect((await session.ask('Erreur voulue')).kind).toBe('backend');
    demo.setScenario('answer');
    expect((await session.ask('Réessai')).kind).toBe('busy');
    expect(demo.calls()).toBe(2);
    session.startNewContext();
    expect((await session.ask('Nouvelle discussion')).kind).toBe('turn');
    expect(demo.calls()).toBe(3);
  });
});
