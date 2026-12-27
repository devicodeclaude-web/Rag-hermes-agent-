import { afterEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { App } from '../../src/App';
import type { ConversationAdapter } from '../../src/services/mockConversation';

afterEach(cleanup);

it('projette la même réponse dans les trois niveaux sans rappeler l’adaptateur', async () => {
  const ask = vi.fn<ConversationAdapter['ask']>().mockResolvedValue({
    kind: 'answer', text: 'Réponse de démonstration [1].',
    sources: [{ id: 's1', title: 'Document fictif', excerpt: 'Extrait fictif', label: 'Source fictive',
      documentId: 'doc-demo-1', chunkId: 'fragment-demo-1' }],
    retrievalQuestion: 'Question recherchée fictive', requestedMode: 'auto', resolvedMode: 'documents',
  });
  render(<App service={{ ask }} />);
  fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Question A' } });
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' })));
  expect(screen.getByRole('radio', { name: 'Essentiel' })).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Source 1 : Document fictif' })).toBeTruthy();
  expect(screen.queryByText(/Mode résolu fictif/)).toBeNull();
  fireEvent.click(screen.getByRole('radio', { name: 'Professionnel' }));
  expect(screen.getByText('Mode résolu fictif : documents')).toBeTruthy();
  fireEvent.click(screen.getByRole('radio', { name: 'Expert' }));
  expect(screen.getByText('Mode demandé fictif : auto')).toBeTruthy();
  expect(screen.getByText(/doc-demo-1/)).toBeTruthy();
  expect(screen.getByText(/fragment-demo-1/)).toBeTruthy();
  expect(screen.getByText('Réponse de démonstration', { exact: false })).toBeTruthy();
  expect(screen.getByText('Question A')).toBeTruthy();
  expect(ask).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole('button', { name: 'Source 1 : Document fictif' }));
  expect(within(screen.getByRole('complementary', { name: 'Sources de démonstration' })).getByText('Extrait fictif')).toBeTruthy();
});

it('conserve plusieurs tours et marque explicitement les métadonnées absentes', async () => {
  const ask = vi.fn<ConversationAdapter['ask']>().mockResolvedValue({
    kind: 'answer', text: 'Texte fictif [1]',
    sources: [{ id: 's1', title: 'Source fictive', excerpt: 'extrait', label: 'Démonstration' }],
  });
  render(<App service={{ ask }} />);
  const send = async (value: string) => {
    fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value } });
    await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' })));
  };
  await send('Premier tour');
  await send('Second tour');
  fireEvent.click(screen.getByRole('radio', { name: 'Expert' }));
  expect(screen.getAllByRole('article')).toHaveLength(2);
  expect(screen.getByText('Premier tour')).toBeTruthy();
  expect(screen.getByText('Second tour')).toBeTruthy();
  expect(screen.getAllByText('Mode demandé fictif : inconnu')).toHaveLength(2);
  expect(screen.getAllByText(/document : inconnu · fragment : inconnu/)).toHaveLength(2);
  fireEvent.click(screen.getByRole('radio', { name: 'Essentiel' }));
  fireEvent.click(screen.getAllByText('Consulter la question recherchée')[0]!);
  expect(screen.getAllByText('Question recherchée : inconnue dans cette démonstration.')).toHaveLength(2);
  expect(ask).toHaveBeenCalledTimes(2);
});

it('conserve reformulation et modes connus dans une abstention à chaque niveau', async () => {
  const reply = {
    kind: 'abstention' as const,
    text: 'Abstention fictive : aucune source.',
    sources: [] as [],
    retrievalQuestion: 'Recherche fictive reformulée',
    requestedMode: 'auto' as const,
    resolvedMode: 'documents' as const,
  };
  const ask = vi.fn<ConversationAdapter['ask']>().mockResolvedValue(reply);
  render(<App service={{ ask }} />);
  fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Question sans réponse' } });
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' })));
  expect(screen.getByText('Abstention fictive : aucune source.')).toBeTruthy();
  fireEvent.click(screen.getByText('Consulter la question recherchée'));
  expect(screen.getByText('Recherche fictive reformulée')).toBeTruthy();
  fireEvent.click(screen.getByRole('radio', { name: 'Professionnel' }));
  expect(screen.getByText('Mode résolu fictif : documents')).toBeTruthy();
  fireEvent.click(screen.getByRole('radio', { name: 'Expert' }));
  expect(screen.getByText('Mode demandé fictif : auto')).toBeTruthy();
  expect(screen.queryByRole('complementary', { name: 'Sources de démonstration' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Reformuler cette question' }));
  expect((screen.getByRole('textbox', { name: 'Votre question' }) as HTMLTextAreaElement).value).toBe('Question sans réponse');
  expect(ask).toHaveBeenCalledTimes(1);
});

it('marque les informations absentes sans inventer des sources sur une abstention', async () => {
  const ask = vi.fn<ConversationAdapter['ask']>().mockResolvedValue({ kind: 'abstention', text: 'Abstention fictive.', sources: [] });
  render(<App service={{ ask }} />);
  fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Question' } });
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' })));
  fireEvent.click(screen.getByRole('radio', { name: 'Expert' }));
  expect(screen.getByText('Mode résolu fictif : inconnu')).toBeTruthy();
  expect(screen.getByText('Mode demandé fictif : inconnu')).toBeTruthy();
  expect(screen.getByText('Question recherchée fictive : inconnue')).toBeTruthy();
  expect(screen.queryByText('Sources documentaires de démonstration')).toBeNull();
  expect(ask).toHaveBeenCalledTimes(1);
});