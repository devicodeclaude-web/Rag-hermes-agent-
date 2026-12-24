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

describe('Button — cas de l’icône seule', () => {
  it('porte sa propre classe carrée, composée avec la variante', () => {
    render(<Button iconOnly variant="quiet" aria-label="Fermer les sources">×</Button>);
    const button = screen.getByRole('button', { name: 'Fermer les sources' });
    expect(button.className).toBe('button button--quiet button--icon');
  });

  it('garde un nom accessible alors qu’aucun texte n’est lisible', () => {
    render(<Button iconOnly aria-label="Envoyer la question"><svg aria-hidden="true" /></Button>);
    const button = screen.getByRole('button', { name: 'Envoyer la question' });
    // Le nom ne vient PAS du contenu : l'icône est décorative.
    expect(button.textContent?.trim()).toBe('');
  });

  it('refuse à la compilation une icône seule sans nom accessible', () => {
    // Un bouton icône sans nom est muet pour un lecteur d'écran. La contrainte
    // est portée par le TYPE : `tsc --noEmit` échoue si l'erreur attendue
    // n'existe pas, donc cette ligne est un vrai test, pas un commentaire.
    // @ts-expect-error — `aria-label` est obligatoire quand `iconOnly` est vrai.
    render(<Button iconOnly>×</Button>);
  });
});
