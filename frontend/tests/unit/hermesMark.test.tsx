import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render } from '@testing-library/react';
import { HermesMark, MARK_RAY_COUNT } from '../../src/components/HermesMark';

afterEach(cleanup);

/**
 * Le symbole est une RECONSTRUCTION locale, pas l'actif d'origine : il doit donc
 * être entièrement décrit par du SVG committé, sans aucune ressource distante.
 */
describe('symbole Hermes (reconstruction locale)', () => {
  it('dessine huit rayons, deux anneaux et un disque central', () => {
    const { container } = render(<HermesMark />);
    const svg = container.querySelector('svg');
    expect(svg).not.toBeNull();
    expect(svg!.querySelectorAll('.mark__ray')).toHaveLength(MARK_RAY_COUNT);
    expect(MARK_RAY_COUNT).toBe(8);
    expect(svg!.querySelectorAll('.mark__ring')).toHaveLength(2);
    expect(svg!.querySelectorAll('.mark__core')).toHaveLength(1);
  });

  it('ne charge aucune ressource distante : ni image, ni href externe', () => {
    const { container } = render(<HermesMark />);
    expect(container.querySelector('img')).toBeNull();
    expect(container.innerHTML).not.toMatch(/https?:/);
    expect(container.querySelector('image, use')).toBeNull();
  });

  it('reste décoratif par défaut et nommé quand on lui donne un libellé', () => {
    const { container, rerender } = render(<HermesMark />);
    const svg = () => container.querySelector('svg')!;
    expect(svg().getAttribute('aria-hidden')).toBe('true');
    expect(svg().getAttribute('role')).toBeNull();

    rerender(<HermesMark label="Hermes" />);
    expect(svg().getAttribute('aria-hidden')).toBeNull();
    expect(svg().getAttribute('role')).toBe('img');
    expect(svg().querySelector('title')!.textContent).toBe('Hermes');
  });

  it('n’anime rien par défaut et porte un marqueur explicite quand il est animé', () => {
    const { container, rerender } = render(<HermesMark />);
    const svg = () => container.querySelector('svg')!;
    expect(svg().classList.contains('mark--animated')).toBe(false);
    rerender(<HermesMark animated />);
    expect(svg().classList.contains('mark--animated')).toBe(true);
  });
});
