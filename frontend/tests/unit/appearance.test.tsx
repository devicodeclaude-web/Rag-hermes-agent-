import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { App } from '../../src/App';

afterEach(() => {
  cleanup();
  document.documentElement.removeAttribute('data-theme');
});

/**
 * Le menu déroulant « Apparence » coûtait trop de largeur en en-tête mobile et
 * tronquait ses propres libellés. Il devient un groupe de trois options
 * natives : navigation par flèches et état coché fournis par le navigateur,
 * sans réimplémentation approximative d'un `role="radiogroup"` maison.
 */
describe('contrôle d’apparence à trois options', () => {
  it('expose un groupe nommé de trois options, sans menu déroulant', () => {
    render(<App />);
    expect(screen.queryByRole('combobox', { name: 'Apparence' })).toBeNull();
    const group = screen.getByRole('radiogroup', { name: 'Apparence' });
    const options = within(group).getAllByRole('radio');
    expect(options.map((item) => item.getAttribute('value'))).toEqual(['system', 'porcelain', 'obsidian']);
  });

  it('applique le thème choisi et reflète l’option cochée', () => {
    render(<App />);
    const group = screen.getByRole('radiogroup', { name: 'Apparence' });
    const dark = within(group).getByRole('radio', { name: 'Sombre' });
    const light = within(group).getByRole('radio', { name: 'Clair' });

    fireEvent.click(dark);
    expect(document.documentElement.dataset.theme).toBe('obsidian');
    expect((dark as HTMLInputElement).checked).toBe(true);

    fireEvent.click(light);
    expect(document.documentElement.dataset.theme).toBe('porcelain');
    expect((light as HTMLInputElement).checked).toBe(true);
    expect((dark as HTMLInputElement).checked).toBe(false);
  });

  it('revient au suivi du système', () => {
    render(<App />);
    const group = screen.getByRole('radiogroup', { name: 'Apparence' });
    fireEvent.click(within(group).getByRole('radio', { name: 'Sombre' }));
    expect(document.documentElement.dataset.theme).toBe('obsidian');
    fireEvent.click(within(group).getByRole('radio', { name: 'Système' }));
    // jsdom : matchMedia sans correspondance ⇒ thème clair résolu.
    expect(document.documentElement.dataset.theme).toBe('porcelain');
    expect((within(group).getByRole('radio', { name: 'Système' }) as HTMLInputElement).checked).toBe(true);
  });

  it('chaque option porte une icône décorative, jamais le seul porteur du sens', () => {
    render(<App />);
    const group = screen.getByRole('radiogroup', { name: 'Apparence' });
    for (const name of ['Système', 'Clair', 'Sombre']) {
      const option = within(group).getByRole('radio', { name });
      const label = group.querySelector(`label[for="${option.id}"]`);
      expect(label, `libellé manquant pour ${name}`).not.toBeNull();
      expect(label!.querySelector('svg')?.getAttribute('aria-hidden')).toBe('true');
    }
  });
});
