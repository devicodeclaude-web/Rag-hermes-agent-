import { afterEach, describe, expect, it } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { App } from '../../src/App';
import type { ConversationAdapter, DemoReply } from '../../src/services/mockConversation';

afterEach(cleanup);

const TWO_SOURCES: DemoReply = {
  kind: 'answer',
  text: 'Premier élément fictif [1], second élément fictif [2].',
  sources: [
    { id: 's1', title: 'Document fictif A', excerpt: 'Extrait A.', label: 'Source fictive · aucune recherche réelle' },
    { id: 's2', title: 'Document fictif B', excerpt: 'Extrait B.', label: 'Source fictive · aucune recherche réelle' },
  ],
};

/** Adaptateur immédiat : la temporisation n'est pas le sujet de ces tests. */
function immediateAdapter(replies: DemoReply[]): ConversationAdapter {
  let call = 0;
  return {
    async ask() {
      const reply = replies[Math.min(call, replies.length - 1)]!;
      call += 1;
      return reply;
    },
  };
}

function ask(question: string) {
  fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: question } });
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
}

describe('conversation à plusieurs tours', () => {
  it('empile les tours au lieu de remplacer le précédent', async () => {
    render(<App service={immediateAdapter([TWO_SOURCES])} />);
    await act(async () => ask('Première question'));
    await waitFor(() => expect(screen.getByText('Première question')).toBeTruthy());
    await act(async () => ask('Deuxième question'));
    await waitFor(() => expect(screen.getByText('Deuxième question')).toBeTruthy());

    expect(screen.getByText('Première question')).toBeTruthy();
    expect(document.querySelectorAll('.turn')).toHaveLength(2);
    expect(screen.getAllByRole('article')).toHaveLength(2);
  });

  it('numérote les tours pour un lecteur d’écran', async () => {
    render(<App service={immediateAdapter([TWO_SOURCES])} />);
    await act(async () => ask('Première question'));
    await act(async () => ask('Deuxième question'));
    await waitFor(() => expect(screen.getByRole('article', { name: 'Échange 2 sur 2' })).toBeTruthy());
    expect(screen.getByRole('article', { name: 'Échange 1 sur 2' })).toBeTruthy();
  });

  it('« Nouvelle discussion » vide réellement le fil', async () => {
    render(<App service={immediateAdapter([TWO_SOURCES])} />);
    await act(async () => ask('Première question'));
    await waitFor(() => expect(document.querySelectorAll('.turn')).toHaveLength(1));
    fireEvent.click(screen.getByRole('button', { name: /Nouvelle discussion/ }));
    expect(document.querySelectorAll('.turn')).toHaveLength(0);
    expect(screen.getByRole('status').textContent).toContain('Conversation vide');
  });
});

describe('citations intégrées au texte', () => {
  it('rend chaque marqueur [n] comme un bouton qui ouvre la source correspondante', async () => {
    render(<App service={immediateAdapter([TWO_SOURCES])} />);
    await act(async () => ask('Question'));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Source 1 : Document fictif A' })).toBeTruthy());

    const second = screen.getByRole('button', { name: 'Source 2 : Document fictif B' });
    expect(second.textContent).toBe('2');
    fireEvent.click(second);

    const panel = screen.getByRole('complementary', { name: 'Sources de démonstration' });
    expect(within(panel).getByText('Document fictif B')).toBeTruthy();
    expect(within(panel).getByText('Document fictif A')).toBeTruthy();
  });

  it('ne laisse aucun marqueur brut dans le texte rendu', async () => {
    render(<App service={immediateAdapter([TWO_SOURCES])} />);
    await act(async () => ask('Question'));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Source 1 : Document fictif A' })).toBeTruthy());
    const answer = document.querySelector('.answer__body')!;
    expect(answer.textContent).not.toContain('[1]');
    expect(answer.textContent).toContain('Premier élément fictif');
  });

  it('rend le focus à la citation qui a ouvert le panneau', async () => {
    render(<App service={immediateAdapter([TWO_SOURCES])} />);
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
  it('propose de réessayer après une erreur, et le réessai fonctionne vraiment', async () => {
    let fail = true;
    const adapter: ConversationAdapter = {
      async ask() {
        if (fail) {
          fail = false;
          throw new Error('Erreur de démonstration : service injoignable.');
        }
        return TWO_SOURCES;
      },
    };
    render(<App service={adapter} />);
    await act(async () => ask('Question en panne'));
    await waitFor(() => expect(screen.getByRole('alert')).toBeTruthy());

    const retry = screen.getByRole('button', { name: 'Réessayer cette question' });
    await act(async () => {
      fireEvent.click(retry);
    });
    await waitFor(() => expect(screen.getByText(/Premier élément fictif/)).toBeTruthy());
    expect(screen.queryByRole('alert')).toBeNull();
    // Le réessai remplace le tour en échec : il n'en crée pas un second.
    expect(document.querySelectorAll('.turn')).toHaveLength(1);
  });

  it('propose de reformuler après une abstention, et le champ reprend le focus', async () => {
    const abstention: DemoReply = {
      kind: 'abstention',
      text: 'Abstention de démonstration : aucune source réelle n’a été consultée.',
      sources: [],
    };
    render(<App service={immediateAdapter([abstention])} />);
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
    render(<App service={immediateAdapter([TWO_SOURCES])} />);
    await act(async () => ask('Question'));
    await waitFor(() => expect(screen.getByText(/Premier élément fictif/)).toBeTruthy());
    expect(screen.queryByRole('button', { name: 'Réessayer cette question' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Reformuler cette question' })).toBeNull();
  });
});
