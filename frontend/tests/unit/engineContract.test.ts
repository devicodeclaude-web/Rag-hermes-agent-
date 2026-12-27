/**
 * v0.4.a — validation du contrat d'adaptateur à L'EXÉCUTION.
 *
 * Ces tests sont écrits avant l'implémentation. Ils vérifient ce que le typage
 * TypeScript ne peut pas garantir : qu'un corps de réponse réellement reçu est
 * contrôlé champ par champ, et qu'un corps non conforme devient une erreur de
 * PROTOCOLE plutôt qu'une valeur par défaut silencieuse.
 *
 * Aucune requête réseau : toutes les entrées sont des fixtures littérales.
 */
import { describe, expect, it } from 'vitest';
import { parseTurn } from '../../src/engine/parseTurn';
import { FIXTURE_LABEL, fixtureBody } from '../../src/engine/fixtures';

const askedDocuments = { mode: 'documents' } as const;

describe('parseTurn — corps conforme', () => {
  it('accepte une réponse documentaire et rattache ses citations', () => {
    const result = parseTurn(fixtureBody('answer'), askedDocuments);
    expect(result.kind).toBe('turn');
    if (result.kind !== 'turn') return;

    expect(result.turn.conversationId).toBe('fixture-conversation-1');
    expect(result.turn.turnIndex).toBe(1);
    expect(result.turn.requestedMode).toBe('documents');
    expect(result.turn.resolvedMode).toBe('documents');
    expect(result.turn.outcome.kind).toBe('answer');
    if (result.turn.outcome.kind !== 'answer') return;
    expect(result.turn.outcome.citations).toHaveLength(1);
    expect(result.turn.outcome.citations[0]).toMatchObject({
      documentId: 'fixture-doc-1',
      chunkId: 'fixture-doc-1#0',
      linkable: true,
    });
  });

  it('accepte les sources web nulles renvoyées par le moteur documentaire', () => {
    const result = parseTurn({ ...fixtureBody('answer'), web_sources: null }, askedDocuments);
    expect(result.kind).toBe('turn');
    if (result.kind !== 'turn' || result.turn.outcome.kind !== 'answer') return;
    expect(result.turn.outcome.webSources).toEqual([]);
  });

  it('accepte une abstention et ne lui attache aucune citation', () => {
    const result = parseTurn(fixtureBody('abstention'), askedDocuments);
    expect(result.kind).toBe('turn');
    if (result.kind !== 'turn') return;
    expect(result.turn.outcome.kind).toBe('abstention');
    // L'invariant est porté par le TYPE : une abstention n'a pas de champ
    // `citations` du tout, donc aucun chemin de rendu ne peut en afficher.
    expect('citations' in result.turn.outcome).toBe(false);
  });

  it('rend la reformulation disponible quand elle diffère de la question posée', () => {
    const result = parseTurn(fixtureBody('reformulated'), askedDocuments);
    expect(result.kind).toBe('turn');
    if (result.kind !== 'turn') return;
    expect(result.turn.retrievalQuestion).toBe('fixture : question reformulée pour la recherche');
  });

  it('accepte `retrieval_question` nul sans le confondre avec une absence de champ', () => {
    const result = parseTurn(fixtureBody('answer'), askedDocuments);
    expect(result.kind).toBe('turn');
    if (result.kind !== 'turn') return;
    expect(result.turn.retrievalQuestion).toBeNull();
  });

  it('étiquette toutes les fixtures comme fictives', () => {
    expect(FIXTURE_LABEL).toMatch(/fictiv/i);
    const result = parseTurn(fixtureBody('answer'), askedDocuments);
    if (result.kind !== 'turn' || result.turn.outcome.kind !== 'answer') throw new Error('fixture invalide');
    expect(result.turn.outcome.citations[0]!.quote).toContain('Fixture');
  });
});

describe('parseTurn — données absentes, malformées, inconnues', () => {
  const rejets: [string, unknown, string][] = [
    ['corps nul', null, 'body'],
    ['corps non objet', 'une chaîne', 'body'],
    ['tableau à la racine', [], 'body'],
    ['identifiant de conversation absent', { ...fixtureBody('answer'), conversation_id: undefined }, 'conversation_id'],
    ['identifiant de conversation vide', { ...fixtureBody('answer'), conversation_id: '   ' }, 'conversation_id'],
    ['rang de tour non entier', { ...fixtureBody('answer'), turn_index: 1.5 }, 'turn_index'],
    ['rang de tour négatif', { ...fixtureBody('answer'), turn_index: -1 }, 'turn_index'],
    ['rang de tour textuel', { ...fixtureBody('answer'), turn_index: '0' }, 'turn_index'],
    ['mode inconnu', { ...fixtureBody('answer'), mode: 'telepathie' }, 'mode'],
    ['mode résolu inconnu', { ...fixtureBody('answer'), resolved_mode: 'telepathie' }, 'resolved_mode'],
    ['mode résolu absent', { ...fixtureBody('answer'), resolved_mode: undefined }, 'resolved_mode'],
    ['reformulation absente', { ...fixtureBody('answer'), retrieval_question: undefined }, 'retrieval_question'],
    ['reformulation non textuelle', { ...fixtureBody('answer'), retrieval_question: 42 }, 'retrieval_question'],
    ['réponse absente', { ...fixtureBody('answer'), response: undefined }, 'response'],
    ['texte de réponse non textuel', { ...fixtureBody('answer'), response: { answer: 7, abstained: false, citations: [] } }, 'response.answer'],
    ['abstention non booléenne', { ...fixtureBody('answer'), response: { answer: 'x', abstained: 'oui', citations: [] } }, 'response.abstained'],
    ['citations non tableau', { ...fixtureBody('answer'), response: { answer: 'x', abstained: false, citations: {} } }, 'response.citations'],
    ['sources web non tableau', { ...fixtureBody('answer'), web_sources: 'aucune' }, 'web_sources'],
  ];

  it.each(rejets)('rejette %s en erreur de protocole', (_nom, corps, champ) => {
    const result = parseTurn(corps, askedDocuments);
    expect(result.kind).toBe('protocol');
    if (result.kind !== 'protocol') return;
    expect(result.field).toBe(champ);
  });

  it('rejette le rang zéro : le premier tour réel commence à un', () => {
    const result = parseTurn({ ...fixtureBody('answer'), turn_index: 0 }, askedDocuments);
    expect(result).toEqual({ kind: 'protocol', field: 'turn_index' });
  });

  it('rejette une citation dont un champ manque, sans en inventer la valeur', () => {
    const corps = {
      ...fixtureBody('answer'),
      response: {
        answer: 'Texte [1]',
        abstained: false,
        citations: [{ document_id: 'd', chunk_id: 'c', source_uri: 'https://exemple.test/a' }],
      },
    };
    const result = parseTurn(corps, askedDocuments);
    expect(result.kind).toBe('protocol');
    if (result.kind !== 'protocol') return;
    expect(result.field).toBe('response.citations[0].quote');
  });

  it("n'accepte aucun champ supplémentaire comme un score de confiance", () => {
    const corps = {
      ...fixtureBody('answer'),
      response: {
        answer: 'Texte [1]',
        abstained: false,
        citations: [
          { document_id: 'd', chunk_id: 'c', source_uri: 'https://exemple.test/a', quote: 'q', score: 0.98 },
        ],
      },
    };
    const result = parseTurn(corps, askedDocuments);
    expect(result.kind).toBe('turn');
    if (result.kind !== 'turn' || result.turn.outcome.kind !== 'answer') return;
    // Le champ parasite est ignoré, jamais recopié : rien ne doit permettre à
    // l'interface d'afficher un score que le moteur ne garantit pas.
    expect(JSON.stringify(result.turn.outcome.citations[0])).not.toContain('0.98');
    expect(Object.keys(result.turn.outcome.citations[0]!).sort()).toEqual([
      'chunkId',
      'documentId',
      'linkable',
      'quote',
      'sourceUri',
    ]);
  });
});

describe('parseTurn — données contradictoires', () => {
  it('rejette une abstention porteuse de citations', () => {
    const result = parseTurn(fixtureBody('contradictory-abstention'), askedDocuments);
    expect(result.kind).toBe('protocol');
    if (result.kind !== 'protocol') return;
    expect(result.field).toBe('response.citations');
  });

  it('rejette un mode de réponse différent du mode demandé', () => {
    // §3.2 : le mode est immuable pour la durée d'une conversation. Un serveur
    // qui en renvoie un autre contredit son propre contrat.
    const result = parseTurn({ ...fixtureBody('answer'), mode: 'auto' }, askedDocuments);
    expect(result.kind).toBe('protocol');
    if (result.kind !== 'protocol') return;
    expect(result.field).toBe('mode');
  });

  it('rejette une résolution interdite pour le mode demandé', () => {
    // `documents` ne se résout qu'en `documents` ; prétendre l'avoir résolu en
    // `general` serait un repli silencieux vers un mode non exposé (ADR-02).
    const result = parseTurn({ ...fixtureBody('answer'), resolved_mode: 'general' }, askedDocuments);
    expect(result.kind).toBe('protocol');
    if (result.kind !== 'protocol') return;
    expect(result.field).toBe('resolved_mode');
  });

  it('rejette des citations documentaires attribuées à un repli général', () => {
    const corps = { ...fixtureBody('answer'), mode: 'auto', resolved_mode: 'general' };
    expect(parseTurn(corps, { mode: 'auto' })).toEqual({ kind: 'protocol', field: 'response.citations' });
  });

  it('accepte le repli documenté de `auto` vers `general`', () => {
    const source = fixtureBody('answer');
    const corps = {
      ...source,
      mode: 'auto',
      resolved_mode: 'general',
      response: { answer: 'Fixture générale sans source documentaire.', abstained: false, citations: [] },
    };
    const result = parseTurn(corps, { mode: 'auto' });
    expect(result.kind).toBe('turn');
    if (result.kind !== 'turn') return;
    expect(result.turn.resolvedMode).toBe('general');
    if (result.turn.outcome.kind === 'answer') expect(result.turn.outcome.citations).toEqual([]);
  });

  it('rejette une conversation différente de celle attendue', () => {
    const result = parseTurn(fixtureBody('answer'), {
      mode: 'documents',
      conversationId: 'fixture-conversation-autre',
    });
    expect(result.kind).toBe('protocol');
    if (result.kind !== 'protocol') return;
    expect(result.field).toBe('conversation_id');
  });
});

describe('parseTurn — citations et URI sont des données non fiables', () => {
  const dangereux = ['javascript:alert(1)', 'data:text/html;base64,PHNjcmlwdD4=', 'file:///etc/passwd', 'vbscript:x'];

  it.each(dangereux)('ne rend jamais %s activable', (uri) => {
    const corps = {
      ...fixtureBody('answer'),
      response: {
        answer: 'Texte [1]',
        abstained: false,
        citations: [{ document_id: 'd', chunk_id: 'c', source_uri: uri, quote: 'q' }],
      },
    };
    const result = parseTurn(corps, askedDocuments);
    // Une URI hostile n'est pas une panne : c'est une donnée à ne pas activer.
    expect(result.kind).toBe('turn');
    if (result.kind !== 'turn' || result.turn.outcome.kind !== 'answer') return;
    const citation = result.turn.outcome.citations[0]!;
    expect(citation.linkable).toBe(false);
    // La valeur reste consultable comme TEXTE, jamais effacée en silence.
    expect(citation.sourceUri).toBe(uri);
  });

  it('autorise http et https, et seulement eux', () => {
    const corps = {
      ...fixtureBody('answer'),
      response: {
        answer: 'Texte [1] [2]',
        abstained: false,
        citations: [
          { document_id: 'd', chunk_id: 'c1', source_uri: 'https://exemple.test/a', quote: 'q' },
          { document_id: 'd', chunk_id: 'c2', source_uri: 'http://127.0.0.1:8000/b', quote: 'q' },
        ],
      },
    };
    const result = parseTurn(corps, askedDocuments);
    if (result.kind !== 'turn' || result.turn.outcome.kind !== 'answer') throw new Error('fixture invalide');
    expect(result.turn.outcome.citations.map((c) => c.linkable)).toEqual([true, true]);
  });

  it('ne laisse pas passer une URI web hostile sous une réponse documentaire', () => {
    const corps = {
      ...fixtureBody('answer'),
      web_sources: [{ title: 'Fixture', url: 'javascript:void(0)' }],
    };
    expect(parseTurn(corps, askedDocuments)).toEqual({ kind: 'protocol', field: 'web_sources' });
  });

  it.each([
    ['documents', 'documents'],
    ['auto', 'general'],
  ] as const)('rejette des sources web avec mode %s résolu %s', (mode, resolvedMode) => {
    const body = {
      ...fixtureBody('answer'),
      mode,
      resolved_mode: resolvedMode,
      response: { answer: 'Fixture de réponse', abstained: false, citations: [] },
      web_sources: [{ title: 'Source fictive', url: 'https://exemple.test/web' }],
    };
    expect(parseTurn(body, { mode })).toEqual({ kind: 'protocol', field: 'web_sources' });
  });

  it('ne traite pas un extrait comme du balisage', () => {
    const corps = {
      ...fixtureBody('answer'),
      response: {
        answer: 'Texte [1]',
        abstained: false,
        citations: [
          { document_id: 'd', chunk_id: 'c', source_uri: 'https://exemple.test/a', quote: '<img src=x onerror=alert(1)>' },
        ],
      },
    };
    const result = parseTurn(corps, askedDocuments);
    if (result.kind !== 'turn' || result.turn.outcome.kind !== 'answer') throw new Error('fixture invalide');
    // L'extrait traverse l'adaptateur TEL QUEL, comme une chaîne : c'est au
    // rendu de ne jamais l'interpréter. L'adaptateur ne doit ni l'assainir en
    // silence (ce qui masquerait le problème) ni le déclarer sûr.
    expect(result.turn.outcome.citations[0]!.quote).toBe('<img src=x onerror=alert(1)>');
  });
});
