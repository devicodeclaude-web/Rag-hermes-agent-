import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { App } from '../../src/App';

afterEach(cleanup);

describe('coque applicative UI-001', () => {
  it('expose les repères d’accessibilité : bannière, navigation, contenu', () => {
    render(<App />);
    expect(screen.getByRole('banner')).toBeTruthy();
    expect(screen.getByRole('navigation', { name: 'Navigation principale' })).toBeTruthy();
    expect(screen.getByRole('main')).toBeTruthy();
  });

  it('marque la page courante et signale les écrans encore en démonstration', () => {
    const { container } = render(<App />);
    const nav = screen.getByRole('navigation', { name: 'Navigation principale' });
    expect(within(nav).getByRole('button', { name: /Accueil/ }).getAttribute('aria-current')).toBe('page');
    const library = within(nav).getByRole('button', { name: /Bibliothèque/ });
    fireEvent.click(library);
    expect(library.getAttribute('aria-current')).toBe('page');
    expect(container.textContent).toContain('Écran de démonstration : aucune donnée réelle.');
  });

  it('ouvre et ferme la navigation mobile en annonçant son état', () => {
    render(<App />);
    const toggle = screen.getByRole('button', { name: 'Afficher la navigation' });
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    fireEvent.click(toggle);
    expect(screen.getByRole('button', { name: 'Masquer la navigation' }).getAttribute('aria-expanded')).toBe('true');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.getByRole('button', { name: 'Afficher la navigation' }).getAttribute('aria-expanded')).toBe('false');
  });
});
