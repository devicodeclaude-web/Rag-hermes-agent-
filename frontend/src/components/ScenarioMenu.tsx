import { useEffect, useId, useRef, useState } from 'react';
import { useEscapeKey } from '../accessibility/useEscapeKey';
import { IconSliders } from './icons';
import { Button } from './Button';
import type { DemoScenario } from '../services/mockConversation';

export const SCENARIO_LABELS: Record<DemoScenario, string> = {
  answer: 'Réponse fictive',
  abstention: 'Abstention fictive',
  error: 'Erreur fictive',
};

const SCENARIO_HINTS: Record<DemoScenario, string> = {
  answer: 'Réponse rédigée d’avance, avec sources fictives citées.',
  abstention: 'Refus de répondre, sans aucune source.',
  error: 'Panne simulée du service : état d’erreur, jamais une abstention.',
};

const ORDER: DemoScenario[] = ['answer', 'abstention', 'error'];

type Props = {
  value: DemoScenario;
  onChange: (value: DemoScenario) => void;
};

/**
 * Réglage de simulation replié derrière un bouton.
 *
 * Ce n'est volontairement PAS un `role="menu"` : le contenu est un groupe de
 * boutons radio natifs, donc un simple panneau révélé (`aria-expanded` +
 * `aria-controls`). Annoncer un menu obligerait à réimplémenter la navigation
 * par flèches ; les radios natives la fournissent déjà, correctement.
 *
 * Replier le réglage ne replie PAS l'avertissement : « Réponses simulées ·
 * aucune requête réseau » reste affiché sous le composer en toutes
 * circonstances.
 */
export function ScenarioMenu({ value, onChange }: Props) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement | null>(null);
  const panel = useRef<HTMLFieldSetElement | null>(null);
  const group = useId();

  const close = () => {
    setOpen(false);
    trigger.current?.focus();
  };
  useEscapeKey(open, close);

  /** Un clic hors du panneau le referme, sans voler le focus à la cible cliquée. */
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as Node;
      if (panel.current?.contains(target) || trigger.current?.contains(target)) return;
      setOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    return () => document.removeEventListener('mousedown', onPointerDown);
  }, [open]);

  return (
    <div className="scenario">
      <Button
        ref={trigger}
        variant="quiet"
        className="scenario__trigger"
        aria-expanded={open}
        aria-controls="hermes-scenario-menu"
        onClick={() => (open ? close() : setOpen(true))}
      >
        <IconSliders />
        <span className="visually-hidden">Scénario de démonstration :</span>
        <span className="scenario__value">{SCENARIO_LABELS[value]}</span>
      </Button>
      {open && (
        <fieldset
          id="hermes-scenario-menu"
          ref={panel}
          className="scenario__panel"
          role="radiogroup"
          aria-label="Scénario de démonstration"
        >
          {ORDER.map((option) => {
            const id = `${group}-${option}`;
            return (
              <span className="scenario__option" key={option}>
                {/*
                  Le nom accessible est le SEUL libellé court ; l'explication
                  passe par aria-describedby. Sans cela, le nom de l'option
                  serait « Abstention fictive Refus de répondre, sans aucune
                  source. », imprononçable en liste.
                */}
                <input
                  type="radio"
                  id={id}
                  name={`${group}-scenario`}
                  value={option}
                  checked={value === option}
                  aria-labelledby={`${id}-label`}
                  aria-describedby={`${id}-hint`}
                  onChange={() => {
                    onChange(option);
                    close();
                  }}
                />
                <label htmlFor={id}>
                  <span className="scenario__option-label" id={`${id}-label`}>{SCENARIO_LABELS[option]}</span>
                  <span className="scenario__option-hint" id={`${id}-hint`}>{SCENARIO_HINTS[option]}</span>
                </label>
              </span>
            );
          })}
        </fieldset>
      )}
    </div>
  );
}
