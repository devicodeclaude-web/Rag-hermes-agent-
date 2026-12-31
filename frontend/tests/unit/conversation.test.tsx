import { afterEach, describe, expect, it } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { App } from '../../src/App';
import { createControllableTransport, type EngineTransport } from '../../src/engine/fixtures';

afterEach(cleanup);

function twoSourcesBody(turnIndex: number, conversationId = 'fixture-conversation-citations') {
  return {
    conversation_id: conversationId,
    mode: 'auto',
    turn_index: turnIndex,
    resolved_mode: 'documents',
    retrieval_question: null,
    response: {
      answer: 'Premier élément fictif [1], second élément fictif [2].',
      abstained: false,
      citations: [
        { document_id: 'Document fictif A', chunk_id: 'fragment-A', source_uri: 'https://exemple.test/a', quote: 'Extrait A.' },
        { document_id: 'Document fictif B', chunk_id: 'fragment-B', source_uri: 'https://exemple.test/b', quote: 'Extrait B.' },
      ],
    },
    web_sources: null,
  };
}

/** Transport local : les corps sont ceux du protocole, pas des DemoReply. */
function immediateTransport(): EngineTransport {
  let turnIndex = 0;
  return async () => ({ status: 200, body: twoSourcesBody(++turnIndex) });
}

function ask(question: string) {
  fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: question } });
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
}

describe('conversation à plusieurs tours', () => {
  it('empile les tours au lieu de remplacer le précédent', async () => {
    render(<App transport={immediateTransport()} />);
    await act(async () => ask('Première question'));
    await waitFor(() => expect(screen.getByText('Première question')).toBeTruthy());
    await act(async () => ask('Deuxième question'));
    await waitFor(() => expect(screen.getByText('Deuxième question')).toBeTruthy());

    expect(screen.getByText('Première question')).toBeTruthy();
    expect(document.querySelectorAll('.turn')).toHaveLength(2);
    expect(screen.getAllByRole('article')).toHaveLength(2);
    expect(screen.getAllByRole('button', { name: 'Source 1 : Document fictif A' })).toHaveLength(2);
  });

  it('numérote les tours pour un lecteur d’écran', async () => {
    render(<App transport={immediateTransport()} />);
    await act(async () => ask('Première question'));
    await act(async () => ask('Deuxième question'));
    await waitFor(() => expect(screen.getByRole('article', { name: 'Échange 2 sur 2' })).toBeTruthy());
    expect(screen.getByRole('article', { name: 'Échange 1 sur 2' })).toBeTruthy();
  });

  it('« Nouvelle discussion » vide réellement le fil', async () => {
    render(<App transport={immediateTransport()} />);
    await act(async () => ask('Première question'));
    await waitFor(() => expect(document.querySelectorAll('.turn')).toHaveLength(1));
    fireEvent.click(screen.getByRole('button', { name: /Nouvelle discussion/ }));
    expect(document.querySelectorAll('.turn')).toHaveLength(0);
    expect(screen.getByRole('status').textContent).toContain('Conversation vide');
  });
});

describe('citations intégrées au texte', () => {
  it('rend chaque marqueur [n] comme un bouton qui ouvre la source correspondante', async () => {
    render(<App transport={immediateTransport()} />);
    await act(async () => ask('Question'));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Source 1 : Document fictif A' })).toBeTruthy());

    const second = screen.getByRole('button', { name: 'Source 2 : Document fictif B' });
    expect(second.textContent).toBe('2');
    fireEvent.click(second);

    const panel = screen.getByRole('complementary', { name: 'Sources de démonstration' });
    expect(within(panel).getByText('Document fictif B')).toBeTruthy();
    expect(within(panel).getByText('Document fictif A')).toBeTruthy();
    expect(within(panel).getByText('Extrait B.')).toBeTruthy();
    expect(within(panel).getByText('https://exemple.test/b')).toBeTruthy();
  });

  it('cible uniquement la seconde carte même si document et fragment se répètent', async () => {
    const body = twoSourcesBody(1);
    body.response.citations[1]!.document_id = body.response.citations[0]!.document_id;
    body.response.citations[1]!.chunk_id = body.response.citations[0]!.chunk_id;
    render(<App transport={async () => ({ status: 200, body })} />);
    await act(async () => ask('Deux citations du même passage'));
    const citations = await screen.findAllByRole('button', { name: 'Source 2 : Document fictif A' });
    expect(citations).toHaveLength(1);
    fireEvent.click(citations[0]!);
    const panel = screen.getByRole('complementary', { name: 'Sources de démonstration' });
    expect(within(panel).getAllByText('Document fictif A')).toHaveLength(2);
    expect(panel.querySelectorAll('.sources__card--current')).toHaveLength(1);
    expect(panel.querySelector('.sources__card--current blockquote')?.textContent).toBe('Extrait B.');
  });

  it('ne laisse aucun marqueur brut dans le texte rendu', async () => {
    render(<App transport={immediateTransport()} />);
    await act(async () => ask('Question'));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Source 1 : Document fictif A' })).toBeTruthy());
    const answer = document.querySelector('.answer__body')!;
    expect(answer.textContent).not.toContain('[1]');
    expect(answer.textContent).toContain('Premier élément fictif');
  });

  it('rend le focus à la citation qui a ouvert le panneau', async () => {
    render(<App transport={immediateTransport()} />);
    await act(async () => ask('Question'));
    const citation = await screen.findByRole('button', { name: 'Source 1 : Document fictif A' });
    citation.focus();
    fireEvent.click(citation);
    expect(screen.getByRole('complementary', { name: 'Sources de démonstration' })).toBeTruthy();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Source 1 : Document fictif A' }));
  });
});

describe('états de récupération honnêtes', () => {
  it('distingue la panne de génération de l’abstention et ne relance pas dans le contexte gelé', async () => {
    const controlled = createControllableTransport();
    render(<App transport={controlled.transport} />);
    ask('Question en panne');
    expect(controlled.calls).toHaveLength(1);
    await act(async () => controlled.settle(0, { status: 502, body: { error: 'generation_failed' } }));
    expect(screen.getByRole('alert')).toBeTruthy();
    expect(screen.queryByText(/Abstention de démonstration/)).toBeNull();

    expect(screen.queryByRole('button', { name: 'Réessayer cette question' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Envoyer la question' }).getAttribute('aria-disabled')).toBe('true');
    expect(controlled.calls).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: 'Nouvelle discussion' }));
    ask('Question indépendante');
    expect(controlled.calls[1]!.request).toMatchObject({ question: 'Question indépendante', conversationId: null });
    await act(async () => controlled.settle(1, { status: 200, body: twoSourcesBody(1) }));
    await waitFor(() => expect(screen.getByText(/Premier élément fictif/)).toBeTruthy());
  });

  it('propose de reformuler après une abstention, et le champ reprend le focus', async () => {
    const transport: EngineTransport = async () => ({ status: 200, body: {
      conversation_id: 'fixture-abstention', mode: 'auto', turn_index: 1,
      resolved_mode: 'documents', retrieval_question: null,
      response: { answer: 'Abstention de démonstration : aucune source réelle n’a été consultée.', abstained: true, citations: [] },
      web_sources: null,
    } });
    render(<App transport={transport} />);
    await act(async () => ask('Question sans preuve'));
    await waitFor(() => expect(screen.getByText(/Abstention de démonstration/)).toBeTruthy());

    expect(screen.queryByRole('alert')).toBeNull();
    const rephrase = screen.getByRole('button', { name: 'Reformuler cette question' });
    fireEvent.click(rephrase);

    const input = screen.getByRole('textbox', { name: 'Votre question' }) as HTMLTextAreaElement;
    expect(input.value).toBe('Question sans preuve');
    expect(document.activeElement).toBe(input);
  });

  it('n’offre aucune action décorative sur une réponse aboutie', async () => {
    render(<App transport={immediateTransport()} />);
    await act(async () => ask('Question'));
    await waitFor(() => expect(screen.getByText(/Premier élément fictif/)).toBeTruthy());
    expect(screen.queryByRole('button', { name: 'Réessayer cette question' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Reformuler cette question' })).toBeNull();
  });
});