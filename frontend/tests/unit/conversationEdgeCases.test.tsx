import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { App } from '../../src/App';
import type { ConversationAdapter, DemoReply } from '../../src/services/mockConversation';

afterEach(() => {
  cleanup();
  document.documentElement.removeAttribute('data-theme');
});

const ANSWER: DemoReply = {
  kind: 'answer',
  // Le marqueur [1] est ce qui rend la source atteignable depuis le texte.
  text: 'Réponse de démonstration : aucun document réel ni moteur RAG n’a été interrogé [1].',
  sources: [{ id: 'demo-1', title: 'Guide Hermes fictif', excerpt: 'Extrait fictif.', label: 'Source fictive · aucune recherche réelle' }],
};

/** Adaptateur piloté à la main : aucune temporisation réelle dans les tests. */
function deferredAdapter() {
  let resolve!: (reply: DemoReply) => void;
  let reject!: (reason: unknown) => void;
  const calls: { question: string; signal?: AbortSignal }[] = [];
  const adapter: ConversationAdapter = {
    ask({ question, signal }) {
      calls.push({ question, signal });
      return new Promise<DemoReply>((res, rej) => {
        resolve = res;
        reject = rej;
        signal?.addEventListener('abort', () => rej(new DOMException('annulé', 'AbortError')), { once: true });
      });
    },
  };
  return { adapter, calls, resolve: (r: DemoReply) => resolve(r), reject: (e: unknown) => reject(e) };
}

function ask(question: string) {
  fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: question } });
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
}

describe('cas limites de la conversation', () => {
  it('affiche d’abord la réponse, puis l’efface réellement après « Nouvelle discussion »', async () => {
    const { adapter, resolve } = deferredAdapter();
    render(<App service={adapter} />);

    // 1. Témoin positif : sans annulation, la réponse s'affiche bien.
    ask('Première question');
    await act(async () => resolve(ANSWER));
    await waitFor(() => expect(screen.getByText(/Réponse de démonstration/)).toBeTruthy());

    // 2. Un tour annulé ne peut plus rien écrire à l'écran.
    const warn = vi.spyOn(console, 'error').mockImplementation(() => {});
    ask('Deuxième question');
    fireEvent.click(screen.getByRole('button', { name: 'Nouvelle discussion' }));
    await act(async () => resolve(ANSWER));
    expect(screen.queryByText(/Réponse de démonstration/)).toBeNull();
    expect(screen.getByRole('status').textContent).toContain('Conversation vide');
    expect(warn).not.toHaveBeenCalled();
    warn.mockRestore();
  });

  /**
   * Changement de règle assumé avec le fil à plusieurs tours : annuler
   * silencieusement la question précédente la ferait disparaître du fil sous
   * les yeux de l'utilisateur. Un seul tour est donc en vol à la fois, et la
   * tentative d'envoi est refusée AVEC un message — jamais en silence.
   */
  it('refuse une seconde question pendant une requête en cours, sans annuler la première', async () => {
    const { adapter, calls, resolve } = deferredAdapter();
    render(<App service={adapter} />);
    ask('Question A');
    const first = calls[0]!.signal;
    ask('Question B');
    expect(first?.aborted).toBe(false);
    expect(calls).toHaveLength(1);
    expect(screen.getByRole('status').textContent).toContain('patientez');
    await act(async () => resolve(ANSWER));
    const questions = [...document.querySelectorAll('.turn__question')].map((node) => node.textContent);
    expect(questions).toEqual(['Question A']);
  });

  it('refuse le réessai d’un ancien tour pendant le chargement du nouveau sans l’orpheliner', async () => {
    const calls: { question: string; signal?: AbortSignal; resolve: (reply: DemoReply) => void; reject: (reason: unknown) => void }[] = [];
    const adapter: ConversationAdapter = {
      ask({ question, signal }) {
        return new Promise<DemoReply>((resolve, reject) => {
          calls.push({ question, signal, resolve, reject });
          signal?.addEventListener('abort', () => reject(new DOMException('annulé', 'AbortError')), { once: true });
        });
      },
    };
    render(<App service={adapter} />);
    ask('Ancienne question');
    await act(async () => calls[0]!.reject(new Error('Panne fictive')));
    expect(screen.getByRole('alert').textContent).toContain('Panne fictive');

    ask('Nouvelle question');
    expect(calls).toHaveLength(2);
    fireEvent.click(screen.getByRole('button', { name: 'Réessayer cette question' }));
    expect(calls).toHaveLength(2);
    expect(calls[1]!.signal?.aborted).toBe(false);
    expect(screen.getByRole('status').textContent).toContain('patientez');

    await act(async () => calls[1]!.resolve(ANSWER));
    const turns = [...document.querySelectorAll('.turn')];
    expect(turns).toHaveLength(2);
    expect(within(turns[1] as HTMLElement).getByText(/Réponse de démonstration/)).toBeTruthy();
    expect(within(turns[0] as HTMLElement).getByRole('alert').textContent).toContain('Panne fictive');

    fireEvent.click(screen.getByRole('button', { name: 'Réessayer cette question' }));
    expect(calls).toHaveLength(3);
    expect(turns[0]!.getAttribute('aria-busy')).toBe('true');
    expect(screen.getByRole('button', { name: 'Envoyer la question' }).getAttribute('aria-disabled')).toBe('true');
    expect(screen.getByRole('status').textContent).toContain('En attente');
    await act(async () => calls[2]!.resolve(ANSWER));
    expect(within(turns[0] as HTMLElement).getByText(/Réponse de démonstration/)).toBeTruthy();
  });

  it('Nouvelle discussion depuis Bibliothèque revient à l’accueil vide', () => {
    render(<App />);
    const nav = screen.getByRole('navigation', { name: 'Navigation principale' });
    fireEvent.click(within(nav).getByRole('button', { name: /Bibliothèque/ }));
    expect(screen.getByRole('heading', { name: 'Bibliothèque' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Nouvelle discussion' }));
    expect(screen.getByRole('status').textContent).toContain('Conversation vide');
    expect(screen.getByRole('textbox', { name: 'Votre question' })).toBeTruthy();
    expect(within(nav).getByRole('button', { name: /Accueil/ }).getAttribute('aria-current')).toBe('page');
  });

  it('refuse une question vide en expliquant pourquoi', () => {
    const { adapter, calls } = deferredAdapter();
    render(<App service={adapter} />);
    fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: '   ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
    expect(calls).toHaveLength(0);
    expect(screen.getByRole('status').textContent).toContain('Saisissez une question');
  });

  it('garde le bouton Envoyer focalisable pendant la requête', () => {
    const { adapter } = deferredAdapter();
    render(<App service={adapter} />);
    ask('Question');
    const send = screen.getByRole('button', { name: 'Envoyer la question' });
    expect(send.getAttribute('aria-disabled')).toBe('true');
    expect(send.hasAttribute('disabled')).toBe(false);
    send.focus();
    expect(document.activeElement).toBe(send);
  });

  it('ferme le panneau de sources quand une nouvelle question part', async () => {
    const { adapter, resolve } = deferredAdapter();
    render(<App service={adapter} />);
    ask('Question A');
    await act(async () => resolve(ANSWER));
    fireEvent.click(await screen.findByRole('button', { name: /^Source 1 :/ }));
    expect(screen.getByRole('complementary', { name: 'Sources de démonstration' })).toBeTruthy();
    ask('Question B');
    expect(screen.queryByRole('complementary', { name: 'Sources de démonstration' })).toBeNull();
  });

  it('ferme le panneau de sources en changeant d’écran', async () => {
    const { adapter, resolve } = deferredAdapter();
    render(<App service={adapter} />);
    ask('Question');
    await act(async () => resolve(ANSWER));
    fireEvent.click(await screen.findByRole('button', { name: /^Source 1 :/ }));
    const nav = screen.getByRole('navigation', { name: 'Navigation principale' });
    fireEvent.click(within(nav).getByRole('button', { name: /Bibliothèque/ }));
    expect(screen.queryByRole('complementary', { name: 'Sources de démonstration' })).toBeNull();
    expect(document.querySelector('.app--sources')).toBeNull();
  });

  it('rend le focus au déclencheur à la fermeture des sources', async () => {
    const { adapter, resolve } = deferredAdapter();
    render(<App service={adapter} />);
    ask('Question');
    await act(async () => resolve(ANSWER));
    const trigger = await screen.findByRole('button', { name: /^Source 1 :/ });
    trigger.focus();
    fireEvent.click(trigger);
    expect(document.activeElement).toBe(screen.getByRole('complementary', { name: 'Sources de démonstration' }));
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('complementary', { name: 'Sources de démonstration' })).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole('button', { name: /^Source 1 :/ }));
  });

  it('le déclencheur de sources annonce l’état du panneau', async () => {
    const { adapter, resolve } = deferredAdapter();
    render(<App service={adapter} />);
    ask('Question');
    await act(async () => resolve(ANSWER));
    const trigger = await screen.findByRole('button', { name: /^Source 1 :/ });
    expect(trigger.getAttribute('aria-expanded')).toBe('false');
    expect(trigger.getAttribute('aria-controls')).toBe('hermes-sources');
    fireEvent.click(trigger);
    expect(screen.getByRole('button', { name: /^Source 1 :/ }).getAttribute('aria-expanded')).toBe('true');
  });

  it('un changement de thème pendant la requête ne perturbe pas la réponse', async () => {
    const { adapter, resolve } = deferredAdapter();
    render(<App service={adapter} />);
    ask('Question');
    fireEvent.click(within(screen.getByRole('radiogroup', { name: 'Apparence' })).getByRole('radio', { name: 'Sombre' }));
    await act(async () => resolve(ANSWER));
    await waitFor(() => expect(screen.getByText(/Réponse de démonstration/)).toBeTruthy());
    expect(document.documentElement.dataset.theme).toBe('obsidian');
  });

  it('un démontage pendant la requête n’écrit plus dans un composant démonté', async () => {
    const { adapter, resolve, calls } = deferredAdapter();
    const warn = vi.spyOn(console, 'error').mockImplementation(() => {});
    const view = render(<App service={adapter} />);
    ask('Question');
    view.unmount();
    expect(calls[0]!.signal?.aborted).toBe(true);
    await act(async () => resolve(ANSWER));
    expect(warn).not.toHaveBeenCalled();
    warn.mockRestore();
  });

  it('une panne reste une erreur et n’est jamais présentée comme une abstention', async () => {
    const { adapter, reject } = deferredAdapter();
    render(<App service={adapter} />);
    ask('Question');
    await act(async () => {
      reject(new Error('Erreur de démonstration : backend injoignable.'));
      await Promise.resolve();
    });
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('Erreur de démonstration'));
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
