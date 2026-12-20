import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { App } from '../../src/App';

afterEach(cleanup);

describe('Hermes UI-001', () => {
  it('annonce sans ambiguïté le prototype et ses fonctions accessibles', () => {
    render(<App />);
    expect(screen.getByRole('heading', { name: /Que souhaitez-vous explorer aujourd’hui/ })).toBeTruthy();
    expect(screen.getByText('Démonstration · aucun moteur connecté')).toBeTruthy();
    expect(screen.getByRole('textbox', { name: 'Votre question' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Envoyer' })).toBeTruthy();
  });

  it('affiche la question et une réponse fictive avec son accès aux sources', async () => {
    render(<App />);
    fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Ma question ?' } });
    fireEvent.click(screen.getByRole('button', { name: 'Envoyer' }));
    await waitFor(() => expect(screen.getByText('Ma question ?', { selector: 'p' })).toBeTruthy());
    await waitFor(() => expect(screen.getByText(/Réponse de démonstration/)).toBeTruthy());
    expect(screen.getByRole('button', { name: /Voir la source fictive/ })).toBeTruthy();
  });

  it('bascule les thèmes explicites sans persister de préférence', () => {
    render(<App />);
    const appearance = screen.getByRole('combobox', { name: 'Apparence' });
    fireEvent.change(appearance, { target: { value: 'porcelain' } });
    expect(document.documentElement.dataset.theme).toBe('porcelain');
    fireEvent.change(appearance, { target: { value: 'obsidian' } });
    expect(document.documentElement.dataset.theme).toBe('obsidian');
  });

  it('affiche une abstention de démonstration sans source', async () => {
    render(<App />);
    fireEvent.change(screen.getByRole('combobox', { name: 'Scénario de démonstration' }), { target: { value: 'abstention' } });
    fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Question' } });
    fireEvent.click(screen.getByRole('button', { name: 'Envoyer' }));
    await waitFor(() => expect(screen.getByText(/Abstention de démonstration/)).toBeTruthy());
    expect(screen.queryByRole('button', { name: /Voir la source fictive/ })).toBeNull();
  });

  it('signale une erreur distincte de l’abstention', async () => {
    render(<App />);
    fireEvent.change(screen.getByRole('combobox', { name: 'Scénario de démonstration' }), { target: { value: 'error' } });
    fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Question' } });
    fireEvent.click(screen.getByRole('button', { name: 'Envoyer' }));
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('Erreur de démonstration'));
    expect(screen.queryByText(/Abstention de démonstration/)).toBeNull();
  });

  it('distingue attente, chargement et réponse terminée', async () => {
    render(<App />);
    fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Question' } });
    fireEvent.click(screen.getByRole('button', { name: 'Envoyer' }));
    expect(screen.getByRole('status').textContent).toContain('En attente');
    await waitFor(() => expect(screen.getByRole('status').textContent).toContain('Chargement'));
    await waitFor(() => expect(screen.getByRole('status').textContent).toContain('Réponse terminée'));
  });

  it('ouvre le panneau de source uniquement pour la réponse fictive', async () => {
    render(<App />);
    fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Question' } });
    fireEvent.click(screen.getByRole('button', { name: 'Envoyer' }));
    const sourceButton = await screen.findByRole('button', { name: /Voir la source fictive/ });
    fireEvent.click(sourceButton);
    expect(screen.getByRole('complementary', { name: 'Sources de démonstration' }).textContent).toContain('Guide Hermes fictif');
  });

  it('une nouvelle discussion annule la réponse en cours et efface le tour', async () => {
    render(<App />);
    fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Question' } });
    fireEvent.click(screen.getByRole('button', { name: 'Envoyer' }));
    fireEvent.click(screen.getByRole('button', { name: 'Nouvelle discussion' }));
    await new Promise((resolve) => setTimeout(resolve, 600));
    expect(screen.getByRole('status').textContent).toContain('Conversation vide');
    expect(screen.queryByText(/Réponse de démonstration/)).toBeNull();
  });
});
