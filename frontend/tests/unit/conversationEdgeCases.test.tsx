import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { App } from '../../src/App';
import { createControllableTransport, fixtureBody } from '../../src/engine/fixtures';

afterEach(() => {
  cleanup();
  document.documentElement.removeAttribute('data-theme');
});

/** Corps brut conforme à la requête auto de l'App, avec rang confirmé par le serveur. */
function answerBody(turnIndex = 1) {
  return { ...fixtureBody('answer'), mode: 'auto', turn_index: turnIndex };
}

function ask(question: string) {
  fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: question } });
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
}

describe('cas limites de la conversation', () => {
  it('affiche d’abord la réponse, puis l’efface réellement après « Nouvelle discussion »', async () => {
    const controlled = createControllableTransport();
    render(<App transport={controlled.transport} />);

    // 1. Témoin positif : sans annulation, la réponse s'affiche bien.
    ask('Première question');
    expect(controlled.calls[0]!.request).toMatchObject({ intent: 'ask', question: 'Première question', conversationId: null, mode: 'auto' });
    await act(async () => controlled.settle(0, { status: 200, body: answerBody() }));
    await waitFor(() => expect(screen.getByText(/Fixture de réponse/)).toBeTruthy());

    // 2. Un tour annulé ne peut plus rien écrire à l'écran.
    const warn = vi.spyOn(console, 'error').mockImplementation(() => {});
    ask('Deuxième question');
    expect(controlled.calls[1]!.request).toMatchObject({ intent: 'ask', question: 'Deuxième question', conversationId: 'fixture-conversation-1' });
    fireEvent.click(screen.getByRole('button', { name: 'Nouvelle discussion' }));
    expect(controlled.calls[1]!.signal.aborted).toBe(true);
    await act(async () => controlled.settle(1, { status: 200, body: answerBody(2) }));
    expect(screen.queryByText(/Fixture de réponse/)).toBeNull();
    expect(screen.getByRole('status').textContent).toContain('Conversation vide');
    expect(warn).not.toHaveBeenCalled();
    warn.mockRestore();

    // La nouvelle session repart sans identifiant, même après la livraison tardive.
    ask('Question après remise à zéro');
    expect(controlled.calls[2]!.request).toMatchObject({ question: 'Question après remise à zéro', conversationId: null });
    await act(async () => controlled.settle(2, { status: 200, body: answerBody() }));
    expect(screen.getByText(/Fixture de réponse/)).toBeTruthy();
    expect([...document.querySelectorAll('.turn__question')].map((node) => node.textContent))
      .toEqual(['Question après remise à zéro']);
  });

  /**
   * Changement de règle assumé avec le fil à plusieurs tours : annuler
   * silencieusement la question précédente la ferait disparaître du fil sous
   * les yeux de l'utilisateur. Un seul tour est donc en vol à la fois, et la
   * tentative d'envoi est refusée AVEC un message — jamais en silence.
   */
  it('refuse une seconde question pendant une requête en cours, sans annuler la première', async () => {
    const controlled = createControllableTransport();
    render(<App transport={controlled.transport} />);
    ask('Question A');
    const first = controlled.calls[0]!.signal;
    ask('Question B');
    expect(first.aborted).toBe(false);
    expect(controlled.calls).toHaveLength(1);
    expect(controlled.calls[0]!.request.question).toBe('Question A');
    expect(screen.getByRole('status').textContent).toContain('patientez');
    await act(async () => controlled.settle(0, { status: 200, body: answerBody() }));
    const questions = [...document.querySelectorAll('.turn__question')].map((node) => node.textContent);
    expect(questions).toEqual(['Question A']);
    expect(screen.getByText(/Fixture de réponse/)).toBeTruthy();
  });

  it('refuse le réessai d’un ancien tour pendant le chargement du nouveau sans l’orpheliner', async () => {
    const controlled = createControllableTransport();
    render(<App transport={controlled.transport} />);
    ask('Ancienne question');
    await act(async () => controlled.settle(0, { status: 502, body: { error: 'generation_failed' } }));
    expect(screen.getByRole('alert').textContent).toContain('backend');

    ask('Nouvelle question');
    expect(controlled.calls).toHaveLength(2);
    expect(controlled.calls[1]!.request).toMatchObject({ question: 'Nouvelle question', conversationId: null });
    fireEvent.click(screen.getByRole('button', { name: 'Réessayer cette question' }));
    expect(controlled.calls).toHaveLength(2);
    expect(controlled.calls[1]!.signal.aborted).toBe(false);
    expect(screen.getByRole('status').textContent).toContain('patientez');

    await act(async () => controlled.settle(1, { status: 200, body: answerBody() }));
    const turns = [...document.querySelectorAll('.turn')];
    expect(turns).toHaveLength(2);
    expect(within(turns[1] as HTMLElement).getByText(/Fixture de réponse/)).toBeTruthy();
    expect(within(turns[0] as HTMLElement).getByRole('alert').textContent).toContain('backend');

    fireEvent.click(screen.getByRole('button', { name: 'Réessayer cette question' }));
    expect(controlled.calls).toHaveLength(3);
    expect(controlled.calls[2]!.request).toMatchObject({ question: 'Ancienne question', conversationId: 'fixture-conversation-1' });
    expect(turns[0]!.getAttribute('aria-busy')).toBe('true');
    expect(screen.getByRole('button', { name: 'Envoyer la question' }).getAttribute('aria-disabled')).toBe('true');
    expect(screen.getByRole('status').textContent).toContain('En attente');
    await act(async () => controlled.settle(2, { status: 200, body: answerBody(2) }));
    expect(within(turns[0] as HTMLElement).getByText(/Fixture de réponse/)).toBeTruthy();
  });

  it('Nouvelle discussion depuis Bibliothèque revient à l’accueil vide', () => {
    const controlled = createControllableTransport();
    render(<App transport={controlled.transport} />);
    const nav = screen.getByRole('navigation', { name: 'Navigation principale' });
    fireEvent.click(within(nav).getByRole('button', { name: /Bibliothèque/ }));
    expect(screen.getByRole('heading', { name: 'Bibliothèque' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Nouvelle discussion' }));
    expect(screen.getByRole('status').textContent).toContain('Conversation vide');
    expect(screen.getByRole('textbox', { name: 'Votre question' })).toBeTruthy();
    expect(within(nav).getByRole('button', { name: /Accueil/ }).getAttribute('aria-current')).toBe('page');
    expect(controlled.calls).toHaveLength(0);
  });

  it('refuse une question vide en expliquant pourquoi', () => {
    const controlled = createControllableTransport();
    render(<App transport={controlled.transport} />);
    fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: '   ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
    expect(controlled.calls).toHaveLength(0);
    expect(screen.getByRole('status').textContent).toContain('Saisissez une question');
  });

  it('garde le bouton Envoyer focalisable pendant la requête', () => {
    const controlled = createControllableTransport();
    render(<App transport={controlled.transport} />);
    ask('Question');
    expect(controlled.calls).toHaveLength(1);
    const send = screen.getByRole('button', { name: 'Envoyer la question' });
    expect(send.getAttribute('aria-disabled')).toBe('true');
    expect(send.hasAttribute('disabled')).toBe(false);
    send.focus();
    expect(document.activeElement).toBe(send);
  });

  it('ferme le panneau de sources quand une nouvelle question part', async () => {
    const controlled = createControllableTransport();
    render(<App transport={controlled.transport} />);
    ask('Question A');
    await act(async () => controlled.settle(0, { status: 200, body: answerBody() }));
    fireEvent.click(await screen.findByRole('button', { name: /^Source 1 :/ }));
    expect(screen.getByRole('complementary', { name: 'Sources de démonstration' })).toBeTruthy();
    ask('Question B');
    expect(controlled.calls[1]!.request).toMatchObject({ question: 'Question B', conversationId: 'fixture-conversation-1' });
    expect(screen.queryByRole('complementary', { name: 'Sources de démonstration' })).toBeNull();
  });

  it('ferme le panneau de sources en changeant d’écran', async () => {
    const controlled = createControllableTransport();
    render(<App transport={controlled.transport} />);
    ask('Question');
    await act(async () => controlled.settle(0, { status: 200, body: answerBody() }));
    fireEvent.click(await screen.findByRole('button', { name: /^Source 1 :/ }));
    const nav = screen.getByRole('navigation', { name: 'Navigation principale' });
    fireEvent.click(within(nav).getByRole('button', { name: /Bibliothèque/ }));
    expect(screen.queryByRole('complementary', { name: 'Sources de démonstration' })).toBeNull();
    expect(document.querySelector('.app--sources')).toBeNull();
  });

  it('rend le focus au déclencheur à la fermeture des sources', async () => {
    const controlled = createControllableTransport();
    render(<App transport={controlled.transport} />);
    ask('Question');
    await act(async () => controlled.settle(0, { status: 200, body: answerBody() }));
    const trigger = await screen.findByRole('button', { name: /^Source 1 :/ });
    trigger.focus();
    fireEvent.click(trigger);
    expect(document.activeElement).toBe(screen.getByRole('complementary', { name: 'Sources de démonstration' }));
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('complementary', { name: 'Sources de démonstration' })).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole('button', { name: /^Source 1 :/ }));
  });

  it('le déclencheur de sources annonce l’état du panneau', async () => {
    const controlled = createControllableTransport();
    render(<App transport={controlled.transport} />);
    ask('Question');
    await act(async () => controlled.settle(0, { status: 200, body: answerBody() }));
    const trigger = await screen.findByRole('button', { name: /^Source 1 :/ });
    expect(trigger.getAttribute('aria-expanded')).toBe('false');
    expect(trigger.getAttribute('aria-controls')).toBe('hermes-sources');
    fireEvent.click(trigger);
    expect(screen.getByRole('button', { name: /^Source 1 :/ }).getAttribute('aria-expanded')).toBe('true');
  });

  it('un changement de thème pendant la requête ne perturbe pas la réponse', async () => {
    const controlled = createControllableTransport();
    render(<App transport={controlled.transport} />);
    ask('Question');
    fireEvent.click(within(screen.getByRole('radiogroup', { name: 'Apparence' })).getByRole('radio', { name: 'Sombre' }));
    await act(async () => controlled.settle(0, { status: 200, body: answerBody() }));
    await waitFor(() => expect(screen.getByText(/Fixture de réponse/)).toBeTruthy());
    expect(document.documentElement.dataset.theme).toBe('obsidian');
  });

  it('un démontage pendant la requête n’écrit plus dans un composant démonté', async () => {
    const controlled = createControllableTransport();
    const warn = vi.spyOn(console, 'error').mockImplementation(() => {});
    const view = render(<App transport={controlled.transport} />);
    ask('Question');
    view.unmount();
    const abortedAfterUnmount = controlled.calls[0]!.signal.aborted;
    await act(async () => controlled.settle(0, { status: 200, body: answerBody() }));
    try {
      expect(warn).not.toHaveBeenCalled();
    } finally {
      warn.mockRestore();
    }
    expect(abortedAfterUnmount).toBe(true);
  });

  it('une panne reste une erreur et n’est jamais présentée comme une abstention', async () => {
    const controlled = createControllableTransport();
    render(<App transport={controlled.transport} />);
    ask('Question');
    await act(async () => controlled.settle(0, { status: 502, body: { error: 'generation_failed' } }));
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('Erreur de démonstration : backend'));
    // Portée restreinte au tour de conversation : le menu du composer contient
    // légitimement une option « Abstention fictive ».
    const turn = document.querySelector('.turn')!;
    expect(within(turn as HTMLElement).queryByText(/Abstention/)).toBeNull();
    // `.abstention` est la classe RÉELLE du bloc d'abstention (HomeScreen).
    // L'assertion visait auparavant `.turn__answer--abstention`, absente de tout
    // src/ : elle était vraie quoi qu'il arrive au code.
    expect(turn.querySelector('.abstention')).toBeNull();
    // Témoin positif : le bloc de panne, lui, est bien présent dans ce tour.
    expect(turn.querySelector('.failure')).not.toBeNull();
    expect(screen.getByRole('status').textContent).toContain('Erreur');
  });
});
