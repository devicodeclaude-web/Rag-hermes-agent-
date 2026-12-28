import { describe, expect, it } from 'vitest';
import { parseTurn } from '../../src/engine/parseTurn';
import { fixtureBody } from '../../src/engine/fixtures';
import { toViewReply } from '../../src/engine/viewModel';

function validated(name: 'answer' | 'abstention' | 'reformulated') {
  const parsed = parseTurn(fixtureBody(name), { mode: 'documents' });
  if (parsed.kind !== 'turn') throw new Error('Fixture invalide');
  return parsed.turn;
}

describe('modèle de vue unique après validation et projection', () => {
  it('distingue null confirmé d’une reformulation et ne fabrique pas d’inconnu', () => {
    expect(toViewReply(validated('answer'), 'essentiel').retrieval).toEqual({ kind: 'none' });
    expect(toViewReply(validated('reformulated'), 'expert').retrieval).toEqual({
      kind: 'reformulated', value: 'fixture : question reformulée pour la recherche',
    });
    expect(parseTurn({ ...fixtureBody('answer'), retrieval_question: undefined }, { mode: 'documents' }))
      .toEqual({ kind: 'protocol', field: 'retrieval_question' });
  });

  it('conserve citations et provenance validées dans la même réponse à trois niveaux', () => {
    const turn = validated('answer');
    const replies = (['essentiel', 'professionnel', 'expert'] as const)
      .map((level) => toViewReply(turn, level));
    expect(replies.map((reply) => reply.text)).toEqual([turn.outcome.text, turn.outcome.text, turn.outcome.text]);
    expect(replies.map((reply) => reply.sources.length)).toEqual([1, 1, 1]);
    expect(replies[0]?.requestedMode).toBeNull();
    expect(replies[0]?.resolvedMode).toBeNull();
    expect(replies[1]?.resolvedMode).toBe('documents');
    expect(replies[2]?.requestedMode).toBe('documents');
    expect(replies[2]?.sources[0]).toMatchObject({
      title: 'fixture-doc-1', documentId: 'fixture-doc-1', chunkId: 'fixture-doc-1#0',
      sourceUri: 'https://exemple.test/fixture/document-1',
      excerpt: 'Fixture d’extrait : un passage inventé, cité pour éprouver le rendu.',
    });
  });

  it('ne fusionne pas deux sources dont les identifiants contiennent des séparateurs', () => {
    const parsed = parseTurn({ ...fixtureBody('answer'), response: {
      answer: 'Deux affirmations [1] [2].', abstained: false,
      citations: [
        { document_id: 'a:b', chunk_id: 'c', source_uri: 'https://exemple.test/1', quote: 'Premier.' },
        { document_id: 'a', chunk_id: 'b:c', source_uri: 'https://exemple.test/2', quote: 'Deuxième.' },
      ],
    } }, { mode: 'documents' });
    expect(parsed.kind).toBe('turn');
    if (parsed.kind !== 'turn') return;
    const sources = toViewReply(parsed.turn, 'expert').sources;
    expect(sources).toHaveLength(2);
    expect(sources[0]?.id).not.toBe(sources[1]?.id);
  });

  it('garde deux cartes distinctes quand les citations répètent document et fragment', () => {
    const parsed = parseTurn({ ...fixtureBody('answer'), response: {
      answer: 'Deux passages [1] [2].', abstained: false,
      citations: [
        { document_id: 'doc-1', chunk_id: 'frag-1', source_uri: 'https://exemple.test/1', quote: 'Premier.' },
        { document_id: 'doc-1', chunk_id: 'frag-1', source_uri: 'https://exemple.test/1', quote: 'Deuxième.' },
      ],
    } }, { mode: 'documents' });
    expect(parsed.kind).toBe('turn');
    if (parsed.kind !== 'turn') return;
    const sources = toViewReply(parsed.turn, 'expert').sources;
    expect(sources.map((source) => source.excerpt)).toEqual(['Premier.', 'Deuxième.']);
    expect(sources[0]?.id).not.toBe(sources[1]?.id);
  });

  it('n’attribue jamais de source à une abstention mais conserve ses modes', () => {
    const reply = toViewReply(validated('abstention'), 'expert');
    expect(reply).toMatchObject({ kind: 'abstention', sources: [], requestedMode: 'documents', resolvedMode: 'documents' });
  });
});
