import { afterEach, expect, it } from 'vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { App } from '../../src/App';
import { createControllableTransport } from '../../src/engine/fixtures';

afterEach(cleanup);

function answerBody(turnIndex = 1, retrievalQuestion: string | null = 'Question recherchée fictive') {
  return {
    conversation_id: 'fixture-adaptive', mode: 'auto', turn_index: turnIndex,
    resolved_mode: 'documents', retrieval_question: retrievalQuestion,
    response: {
      answer: 'Réponse de démonstration [1].', abstained: false,
      citations: [{ document_id: 'doc-demo-1', chunk_id: 'fragment-demo-1',
        source_uri: 'https://exemple.test/document-1', quote: 'Extrait fictif' }],
    },
    web_sources: null,
  };
}

function abstentionBody(retrievalQuestion: string | null = 'Recherche fictive reformulée') {
  return {
    conversation_id: 'fixture-adaptive', mode: 'auto', turn_index: 1,
    resolved_mode: 'documents', retrieval_question: retrievalQuestion,
    response: { answer: 'Abstention fictive : aucune source.', abstained: true, citations: [] },
    web_sources: null,
  };
}

async function send(value: string) {
  fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value } });
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' })));
}

it('projette la même réponse dans les trois niveaux sans rappeler le transport', async () => {
  const controlled = createControllableTransport();
  render(<App transport={controlled.transport} />);
  await send('Question A');
  expect(controlled.calls).toHaveLength(1);
  expect(controlled.calls[0]!.request).toEqual({ intent: 'ask', conversationId: null, mode: 'auto', question: 'Question A' });
  await act(async () => controlled.settle(0, { status: 200, body: answerBody() }));
  expect(screen.getByRole('radio', { name: 'Essentiel' })).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Source 1 : doc-demo-1' })).toBeTruthy();
  fireEvent.click(screen.getByText('Consulter la question recherchée'));
  expect(screen.getByText('Question recherchée fictive')).toBeTruthy();
  expect(screen.queryByText(/Mode résolu fictif/)).toBeNull();
  fireEvent.click(screen.getByRole('radio', { name: 'Professionnel' }));
  expect(screen.getByText('Question recherchée fictive : Question recherchée fictive')).toBeTruthy();
  expect(screen.getByText('Mode résolu fictif : documents')).toBeTruthy();
  fireEvent.click(screen.getByRole('radio', { name: 'Expert' }));
  expect(screen.getByText('Mode demandé fictif : auto')).toBeTruthy();
  expect(screen.getByText(/document : doc-demo-1 · fragment : fragment-demo-1/i)).toBeTruthy();
  expect(screen.getByText('Réponse de démonstration', { exact: false })).toBeTruthy();
  expect(screen.getByText('Question A')).toBeTruthy();
  expect(controlled.calls).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: 'Source 1 : doc-demo-1' }));
  expect(within(screen.getByRole('complementary', { name: 'Sources de démonstration' })).getByText('Extrait fictif')).toBeTruthy();
  expect(controlled.calls).toHaveLength(1);
});

it('conserve plusieurs tours et confirme explicitement l’absence de reformulation', async () => {
  const controlled = createControllableTransport();
  render(<App transport={controlled.transport} />);
  await send('Premier tour');
  await act(async () => controlled.settle(0, { status: 200, body: answerBody(1, null) }));
  await send('Second tour');
  expect(controlled.calls[1]!.request.conversationId).toBe('fixture-adaptive');
  await act(async () => controlled.settle(1, { status: 200, body: answerBody(2, null) }));
  fireEvent.click(screen.getByRole('radio', { name: 'Expert' }));
  expect(screen.getAllByRole('article')).toHaveLength(2);
  expect(screen.getByText('Premier tour')).toBeTruthy();
  expect(screen.getByText('Second tour')).toBeTruthy();
  expect(screen.getAllByText('Mode demandé fictif : auto')).toHaveLength(2);
  expect(screen.getAllByText(/document : doc-demo-1 · fragment : fragment-demo-1/i)).toHaveLength(2);
  expect(screen.getAllByText('Question recherchée fictive : Aucune reformulation confirmée (fixture).')).toHaveLength(2);
  fireEvent.click(screen.getByRole('radio', { name: 'Essentiel' }));
  fireEvent.click(screen.getAllByText('Consulter la question recherchée')[0]!);
  expect(screen.getAllByText('Aucune reformulation confirmée (fixture).')).toHaveLength(2);
  expect(controlled.calls).toHaveLength(2);
});

it('conserve reformulation et modes connus dans une abstention à chaque niveau', async () => {
  const controlled = createControllableTransport();
  render(<App transport={controlled.transport} />);
  await send('Question sans réponse');
  await act(async () => controlled.settle(0, { status: 200, body: abstentionBody() }));
  expect(screen.getByText('Abstention fictive : aucune source.')).toBeTruthy();
  fireEvent.click(screen.getByText('Consulter la question recherchée'));
  expect(screen.getByText('Recherche fictive reformulée')).toBeTruthy();
  fireEvent.click(screen.getByRole('radio', { name: 'Professionnel' }));
  expect(screen.getByText('Question recherchée fictive : Recherche fictive reformulée')).toBeTruthy();
  expect(screen.getByText('Mode résolu fictif : documents')).toBeTruthy();
  fireEvent.click(screen.getByRole('radio', { name: 'Expert' }));
  expect(screen.getByText('Mode demandé fictif : auto')).toBeTruthy();
  expect(screen.queryByRole('complementary', { name: 'Sources de démonstration' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Reformuler cette question' }));
  expect((screen.getByRole('textbox', { name: 'Votre question' }) as HTMLTextAreaElement).value).toBe('Question sans réponse');
  expect(controlled.calls).toHaveLength(1);
});

it('ne transforme pas une absence de reformulation confirmée en métadonnée inconnue', async () => {
  const controlled = createControllableTransport();
  render(<App transport={controlled.transport} />);
  await send('Question');
  await act(async () => controlled.settle(0, { status: 200, body: abstentionBody(null) }));
  expect(screen.getByText('Abstention fictive : aucune source.')).toBeTruthy();
  fireEvent.click(screen.getByText('Consulter la question recherchée'));
  expect(screen.getByText('Aucune reformulation confirmée (fixture).')).toBeTruthy();
  fireEvent.click(screen.getByRole('radio', { name: 'Expert' }));
  expect(screen.getByText('Mode résolu fictif : documents')).toBeTruthy();
  expect(screen.getByText('Mode demandé fictif : auto')).toBeTruthy();
  expect(screen.queryByText('Sources documentaires de démonstration')).toBeNull();
  expect(controlled.calls).toHaveLength(1);
});

it('traite un champ retrieval_question absent comme une erreur de protocole, pas « inconnu »', async () => {
  const controlled = createControllableTransport();
  render(<App transport={controlled.transport} />);
  await send('Question malformée');
  const { retrieval_question: _missing, ...body } = abstentionBody();
  await act(async () => controlled.settle(0, { status: 200, body }));
  expect(screen.getByRole('alert').textContent).toContain('protocol');
  expect(screen.queryByRole('button', { name: 'Réessayer cette question' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Envoyer la question' }).getAttribute('aria-disabled')).toBe('true');
  expect(screen.queryByText('Abstention fictive : aucune source.')).toBeNull();
  expect(screen.queryByText(/inconnue dans cette démonstration/)).toBeNull();
  expect(controlled.calls).toHaveLength(1);
});