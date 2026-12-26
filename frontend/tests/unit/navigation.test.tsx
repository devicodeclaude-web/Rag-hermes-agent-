import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { App } from '../../src/App';

afterEach(cleanup);

describe('navigation latérale', () => {
  it('place « Nouvelle discussion » en tête de la navigation', () => {
    render(<App />);
    const drawer = document.querySelector('#hermes-nav-drawer')!;
    const buttons = [...drawer.querySelectorAll('button')];
    expect(buttons[0]?.textContent).toContain('Nouvelle discussion');
    // L'action la plus fréquente est la première, pas reléguée sous six écrans
    // de démonstration : elle précède donc tous les éléments de navigation.
    const nav = screen.getByRole('navigation', { name: 'Navigation principale' });
    expect(drawer.compareDocumentPosition(nav) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(buttons[0]!.compareDocumentPosition(nav) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('donne une icône décorative à chaque entrée, le texte restant le sens', () => {
    render(<App />);
    const nav = screen.getByRole('navigation', { name: 'Navigation principale' });
    const items = within(nav).getAllByRole('button');
    expect(items).toHaveLength(6);
    for (const item of items) {
      const icon = item.querySelector('svg');
      expect(icon, `icône manquante sur ${item.textContent}`).not.toBeNull();
      expect(icon!.getAttribute('aria-hidden')).toBe('true');
      expect(item.textContent?.trim().length).toBeGreaterThan(0);
    }
  });

  it('donne aussi une icône à « Nouvelle discussion »', () => {
    render(<App />);
    const button = screen.getByRole('button', { name: /Nouvelle discussion/ });
    expect(button.querySelector('svg')?.getAttribute('aria-hidden')).toBe('true');
  });
});

describe('suggestions d’accueil', () => {
  it('propose quatre suggestions, chacune avec icône et libellé', () => {
    render(<App />);
    const list = screen.getByRole('list', { name: 'Suggestions de démonstration' });
    const items = within(list).getAllByRole('button');
    expect(items).toHaveLength(4);
    for (const item of items) {
      expect(item.querySelector('svg')?.getAttribute('aria-hidden')).toBe('true');
      expect(item.textContent?.trim().length).toBeGreaterThan(0);
    }
  });

  it('une suggestion remplit le champ sans envoyer à la place de l’utilisateur', () => {
    render(<App />);
    const list = screen.getByRole('list', { name: 'Suggestions de démonstration' });
    const first = within(list).getAllByRole('button')[0]!;
    fireEvent.click(first);
    const input = screen.getByRole('textbox', { name: 'Votre question' }) as HTMLTextAreaElement;
    expect(input.value.length).toBeGreaterThan(0);
    expect(screen.getByRole('status').textContent).toContain('Conversation vide');
  });
});
