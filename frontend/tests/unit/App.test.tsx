import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { App } from '../../src/App';

afterEach(cleanup);

/** Le scénario de simulation vit désormais dans un menu replié. */
function chooseScenario(label: string) {
  fireEvent.click(screen.getByRole('button', { name: /Scénario de démonstration/ }));
  const group = screen.getByRole('radiogroup', { name: /Scénario de démonstration/ });
  fireEvent.click(within(group).getByRole('radio', { name: label }));
}

describe('Hermes UI-001', () => {
  it('annonce sans ambiguïté le prototype et ses fonctions accessibles', () => {
    render(<App />);
    expect(screen.getByRole('heading', { name: /Que souhaitez-vous explorer aujourd’hui/ })).toBeTruthy();
    expect(screen.getByText('Démonstration · aucun moteur connecté')).toBeTruthy();
    expect(screen.getByRole('textbox', { name: 'Votre question' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Envoyer la question' })).toBeTruthy();
  });

  it('affiche la question et une réponse fictive avec son accès aux sources', async () => {
    render(<App />);
    fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Ma question ?' } });
    fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
    await waitFor(() => expect(screen.getByText('Ma question ?', { selector: 'p' })).toBeTruthy());
    await waitFor(() => expect(screen.getByText(/Réponse de démonstration/)).toBeTruthy());
    expect(screen.getByRole('button', { name: /^Source 1 :/ })).toBeTruthy();
  });

  it('bascule les thèmes explicites sans persister de préférence', () => {
    render(<App />);
    const appearance = screen.getByRole('radiogroup', { name: 'Apparence' });
    fireEvent.click(within(appearance).getByRole('radio', { name: 'Clair' }));
    expect(document.documentElement.dataset.theme).toBe('porcelain');
    fireEvent.click(within(appearance).getByRole('radio', { name: 'Sombre' }));
    expect(document.documentElement.dataset.theme).toBe('obsidian');
  });

  it('affiche une abstention de démonstration sans source', async () => {
    render(<App />);
    chooseScenario('Abstention fictive');
    fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Question' } });
    fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
    await waitFor(() => expect(screen.getByText(/Abstention de démonstration/)).toBeTruthy());
    expect(screen.queryByRole('button', { name: /^Source \d+ :/ })).toBeNull();
  });

  it('signale une erreur distincte de l’abstention', async () => {
    render(<App />);
    chooseScenario('Erreur fictive');
    fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Question' } });
    fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('Erreur de démonstration'));
    expect(screen.queryByText(/Abstention de démonstration/)).toBeNull();
  });

  it('distingue attente, chargement et réponse terminée', async () => {
    render(<App />);
    fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Question' } });
    fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
    expect(screen.getByRole('status').textContent).toContain('En attente');
    await waitFor(() => expect(screen.getByRole('status').textContent).toContain('Chargement'));
    await waitFor(() => expect(screen.getByRole('status').textContent).toContain('Réponse terminée'));
  });

  it('ouvre le panneau de source uniquement pour la réponse fictive', async () => {
    render(<App />);
    fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Question' } });
    fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
    const sourceButton = await screen.findByRole('button', { name: /^Source 1 :/ });
    fireEvent.click(sourceButton);
    expect(screen.getByRole('complementary', { name: 'Sources de démonstration' }).textContent).toContain('Guide Hermes fictif');
  });

  it('une nouvelle discussion annule la réponse en cours et efface le tour', async () => {
    render(<App />);
    fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Question' } });
    fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
    fireEvent.click(screen.getByRole('button', { name: 'Nouvelle discussion' }));
    await new Promise((resolve) => setTimeout(resolve, 600));
    expect(screen.getByRole('status').textContent).toContain('Conversation vide');
    expect(screen.queryByText(/Réponse de démonstration/)).toBeNull();
  });
});
