import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { App } from '../../src/App';

afterEach(cleanup);

const TRIGGER = /Scénario de démonstration/;

/**
 * Le menu déroulant occupait en permanence la moitié de la barre du composer
 * pour un réglage rare. Il devient un menu dédié, replié par défaut — mais
 * l'avertissement « réponses simulées » reste visible EN PERMANENCE : cacher le
 * réglage ne doit jamais revenir à cacher le fait que rien n'est réel.
 */
describe('menu des scénarios de démonstration', () => {
  it('remplace le menu déroulant par un bouton replié qui annonce le scénario courant', () => {
    render(<App />);
    expect(screen.queryByRole('combobox', { name: TRIGGER })).toBeNull();
    const trigger = screen.getByRole('button', { name: TRIGGER });
    expect(trigger.getAttribute('aria-expanded')).toBe('false');
    expect(trigger.getAttribute('aria-controls')).toBe('hermes-scenario-menu');
    expect(trigger.textContent).toContain('Réponse fictive');
    expect(screen.queryByRole('radiogroup', { name: TRIGGER })).toBeNull();
  });

  it('garde l’avertissement de simulation visible, menu ouvert comme fermé', () => {
    render(<App />);
    expect(screen.getByText(/Réponses simulées · aucune requête réseau/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: TRIGGER }));
    expect(screen.getByText(/Réponses simulées · aucune requête réseau/)).toBeTruthy();
    expect(screen.getByText('Démonstration · aucun moteur connecté')).toBeTruthy();
  });

  it('choisit un scénario, referme le menu et rend le focus au bouton', async () => {
    render(<App />);
    const trigger = screen.getByRole('button', { name: TRIGGER });
    trigger.focus();
    fireEvent.click(trigger);
    const group = screen.getByRole('radiogroup', { name: TRIGGER });
    fireEvent.click(within(group).getByRole('radio', { name: 'Abstention fictive' }));

    expect(screen.queryByRole('radiogroup', { name: TRIGGER })).toBeNull();
    const reopened = screen.getByRole('button', { name: TRIGGER });
    expect(reopened.textContent).toContain('Abstention fictive');
    expect(document.activeElement).toBe(reopened);

    fireEvent.change(screen.getByRole('textbox', { name: 'Votre question' }), { target: { value: 'Question' } });
    fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
    expect(await screen.findByText(/Abstention de démonstration/)).toBeTruthy();
  });

  it('se referme par Échap en rendant le focus au bouton', () => {
    render(<App />);
    const trigger = screen.getByRole('button', { name: TRIGGER });
    trigger.focus();
    fireEvent.click(trigger);
    expect(screen.getByRole('radiogroup', { name: TRIGGER })).toBeTruthy();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('radiogroup', { name: TRIGGER })).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole('button', { name: TRIGGER }));
  });
});
