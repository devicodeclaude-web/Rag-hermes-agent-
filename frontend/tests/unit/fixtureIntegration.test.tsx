import { afterEach, expect, it } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { App } from '../../src/App';
import { createDemoFixtureTransport } from '../../src/engine/demoTransport';
import { createControllableTransport, fixtureBody } from '../../src/engine/fixtures';

afterEach(cleanup);

it('affiche la réponse validée par la session via projectTurn aux trois niveaux', async () => {
  const demo = createDemoFixtureTransport(0);
  render(<App transport={demo.transport} />);
  fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Question de fixture' } });
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' })));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Source 1 : document-demo-1' })).toBeTruthy());
  fireEvent.click(screen.getByText('Consulter la question recherchée'));
  expect(screen.getByText('Comment rattacher une affirmation à un passage ? (fixture)')).toBeTruthy();
  fireEvent.click(screen.getByRole('radio', { name: 'Professionnel' }));
  expect(screen.getByText('Mode résolu fictif : documents')).toBeTruthy();
  fireEvent.click(screen.getByRole('radio', { name: 'Expert' }));
  expect(screen.getByText('Mode demandé fictif : auto')).toBeTruthy();
  expect(screen.getByText(/https:\/\/exemple\.test\/demo\/1/)).toBeTruthy();
  expect(demo.calls()).toBe(1);
});

it('ne propose pas de rejouer une issue de transport incertaine', async () => {
  const controlled = createControllableTransport();
  render(<App transport={controlled.transport} />);
  fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Question incertaine' } });
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
  expect(controlled.calls).toHaveLength(1);
  await act(async () => controlled.fail(0, new Error('transport perdu')));
  expect(screen.getByRole('alert').textContent).toContain('incertaine');
  expect(screen.queryByRole('button', { name: 'Réessayer cette question' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Envoyer la question' }).getAttribute('aria-disabled')).toBe('true');
  fireEvent.click(screen.getByRole('button', { name: 'Reformuler cette question' }));
  expect(screen.getByRole('textbox', { name: 'Votre question' })).toHaveProperty('value', 'Question incertaine');
  expect(controlled.calls).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: 'Nouvelle discussion' }));
  expect(screen.getByRole('button', { name: 'Envoyer la question' }).getAttribute('aria-disabled')).toBe('false');
  fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Question neuve' } });
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
  expect(controlled.calls).toHaveLength(2);
});

it('gèle l’interface après un 502 : aucun nouveau tour ni rejeu avant nouvelle discussion explicite', async () => {
  const controlled = createControllableTransport();
  render(<App transport={controlled.transport} />);
  fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Premier échec' } });
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
  await act(async () => controlled.settle(0, { status: 502, body: { error: 'generation_failed' } }));
  expect(screen.queryByRole('button', { name: 'Réessayer cette question' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Envoyer la question' }).getAttribute('aria-disabled')).toBe('true');
  fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Issue incertaine' } });
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
  expect(controlled.calls).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: 'Nouvelle discussion' }));
  fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Question indépendante' } });
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
  expect(controlled.calls).toHaveLength(2);
  expect(controlled.calls[1]!.request).toMatchObject({ question: 'Question indépendante', conversationId: null });
});

it('ne propose aucun rejeu après un AbortError inattendu du transport', async () => {
  const controlled = createControllableTransport();
  render(<App transport={controlled.transport} />);
  fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Question interrompue' } });
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
  await act(async () => controlled.fail(0, new DOMException('Interruption fictive', 'AbortError')));
  expect(screen.getByRole('alert')).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Réessayer cette question' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Envoyer la question' }).getAttribute('aria-disabled')).toBe('true');
  expect(controlled.calls).toHaveLength(1);
});

it('n’affiche jamais le détail d’une exception imprévue du transport fictif', async () => {
  const body = fixtureBody('answer');
  Object.defineProperty(body, 'conversation_id', { get() { throw new Error('détail interne fictif'); } });
  render(<App transport={async () => ({ status: 200, body })} />);
  fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Question' } });
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
  await waitFor(() => expect(screen.getByRole('alert')).toBeTruthy());
  expect(screen.getByRole('alert').textContent).not.toContain('détail interne fictif');
});

it('annonce un 404 sans distinguer conversation inconnue et conversation étrangère', async () => {
  const controlled = createControllableTransport();
  render(<App transport={controlled.transport} />);
  fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Question neutre' } });
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
  await act(async () => controlled.settle(0, { status: 404, body: { error: 'conversation_not_found' } }));
  expect(screen.getByRole('alert').textContent).toContain('non accessible');
  expect(screen.getByRole('alert').textContent).not.toContain('conversation_not_found');
  expect(screen.getByRole('alert').textContent).not.toContain('n’existe pas');
  expect(screen.queryByRole('button', { name: 'Réessayer cette question' })).toBeNull();
  expect(controlled.calls).toHaveLength(1);
});
