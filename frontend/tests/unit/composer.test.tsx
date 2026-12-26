import { afterEach, beforeAll, describe, expect, it } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { App } from '../../src/App';

afterEach(cleanup);

/**
 * jsdom ne met pas en page : `scrollHeight` vaut 0 partout. On le simule en
 * fonction du nombre de lignes du texte, ce qui suffit à vérifier la LOGIQUE
 * d'agrandissement (lire la hauteur du contenu, la reporter, la plafonner).
 * Le rendu réel est vérifié par le test navigateur correspondant.
 */
const LINE_HEIGHT = 24;
const MAX_HEIGHT = 180;

beforeAll(() => {
  Object.defineProperty(HTMLTextAreaElement.prototype, 'scrollHeight', {
    configurable: true,
    get(this: HTMLTextAreaElement) {
      const lines = Math.max(1, this.value.split('\n').length);
      return lines * LINE_HEIGHT;
    },
  });
});

function textarea() {
  return screen.getByRole('textbox', { name: 'Votre question' }) as HTMLTextAreaElement;
}

describe('composer compact', () => {
  it('envoie par un bouton flèche de 44 px qui garde un nom accessible', () => {
    render(<App />);
    const send = screen.getByRole('button', { name: 'Envoyer la question' });
    // L'icône ne porte pas le nom : elle est décorative, le nom est sur le bouton.
    const icon = send.querySelector('svg');
    expect(icon).not.toBeNull();
    expect(icon!.getAttribute('aria-hidden')).toBe('true');
    expect(send.textContent?.trim()).toBe('');
    expect(send.classList.contains('composer__send')).toBe(true);
  });

  it('démarre sur une seule ligne et grandit avec le contenu', () => {
    render(<App />);
    const input = textarea();
    expect(input.rows).toBe(1);
    expect(input.style.height).toBe(`${LINE_HEIGHT}px`);

    fireEvent.change(input, { target: { value: 'une\ndeux\ntrois' } });
    expect(input.style.height).toBe(`${3 * LINE_HEIGHT}px`);
  });

  it('cesse de grandir au plafond, puis fait défiler', () => {
    render(<App />);
    const input = textarea();
    fireEvent.change(input, { target: { value: Array.from({ length: 40 }, (_, i) => `ligne ${i}`).join('\n') } });
    expect(input.style.height).toBe(`${MAX_HEIGHT}px`);
    expect(input.style.overflowY).toBe('auto');
  });

  it('revient à une ligne après envoi', () => {
    render(<App />);
    const input = textarea();
    fireEvent.change(input, { target: { value: 'une\ndeux\ntrois' } });
    expect(input.style.height).toBe(`${3 * LINE_HEIGHT}px`);
    fireEvent.click(screen.getByRole('button', { name: 'Envoyer la question' }));
    expect(input.value).toBe('');
    expect(input.style.height).toBe(`${LINE_HEIGHT}px`);
  });

  it('envoie avec Entrée et insère une ligne avec Maj+Entrée', () => {
    render(<App />);
    const input = textarea();
    fireEvent.change(input, { target: { value: 'Question au clavier' } });
    fireEvent.keyDown(input, { key: 'Enter', shiftKey: true });
    expect(input.value).toBe('Question au clavier');
    expect(screen.getByRole('status').textContent).toContain('Conversation vide');

    fireEvent.keyDown(input, { key: 'Enter' });
    expect(screen.getByRole('status').textContent).toContain('En attente');
  });
});
