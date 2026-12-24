import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { createRef } from 'react';
import { Button } from '../../src/components/Button';

afterEach(cleanup);

describe('Button — primitive de présentation', () => {
  it('ne soumet pas un formulaire par défaut, mais le fait sur demande', () => {
    const submit = vi.fn((event: { preventDefault: () => void }) => event.preventDefault());
    render(<form onSubmit={submit}><Button>Secondaire</Button><Button type="submit" variant="primary">Envoyer</Button></form>);
    fireEvent.click(screen.getByRole('button', { name: 'Secondaire' }));
    expect(submit).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Envoyer' }));
    expect(submit).toHaveBeenCalledTimes(1);
  });

  it('compose les variantes et classes sans perdre les attributs ou le ref natifs', () => {
    const ref = createRef<HTMLButtonElement>();
    const onClick = vi.fn();
    render(<Button variant="quiet" className="sources__close" aria-label="Fermer" aria-expanded="true" ref={ref} onClick={onClick}>×</Button>);
    const button = screen.getByRole('button', { name: 'Fermer' });
    expect(button.className).toBe('button button--quiet sources__close');
    expect(button.getAttribute('type')).toBe('button');
    expect(button.getAttribute('aria-expanded')).toBe('true');
    expect(ref.current).toBe(button);
    fireEvent.click(button);
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it('signale une indisponibilité sans retirer le bouton du parcours clavier', () => {
    render(<Button aria-disabled="true">En cours</Button>);
    const button = screen.getByRole('button', { name: 'En cours' });
    expect(button.getAttribute('aria-disabled')).toBe('true');
    expect(button.hasAttribute('disabled')).toBe(false);
    button.focus();
    expect(document.activeElement).toBe(button);
  });
});
