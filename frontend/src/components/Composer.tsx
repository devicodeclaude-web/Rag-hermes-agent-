import { useLayoutEffect, useRef } from 'react';
import { IconSend } from './icons';
import { ScenarioMenu } from './ScenarioMenu';
import { Button } from './Button';
import { tokens } from '../design-system/tokens';
import type { DemoScenario } from '../services/mockConversation';

/**
 * Plafond d'agrandissement : au-delà, la zone de saisie défilerait au lieu de
 * repousser la conversation hors de l'écran. Valeur prise dans les jetons, pas
 * réécrite ici.
 */
const MAX_HEIGHT = tokens.size.composerInputMaxHeight;

type Props = {
  question: string;
  onQuestionChange: (value: string) => void;
  scenario: DemoScenario;
  onScenarioChange: (value: DemoScenario) => void;
  onSubmit: () => void;
  busy: boolean;
  /** Permet à l'écran de rendre le focus au champ (action « Reformuler »). */
  inputRef?: React.RefObject<HTMLTextAreaElement | null>;
};

export function Composer({
  question,
  onQuestionChange,
  scenario,
  onScenarioChange,
  onSubmit,
  busy,
  inputRef,
}: Props) {
  const local = useRef<HTMLTextAreaElement | null>(null);

  /**
   * Agrandissement piloté en JavaScript plutôt que par `field-sizing: content`,
   * encore absent de plusieurs navigateurs : une ligne au repos, puis la
   * hauteur du contenu, plafonnée. `useLayoutEffect` évite le saut visible
   * d'une frame entre l'ancienne et la nouvelle hauteur.
   */
  useLayoutEffect(() => {
    const element = local.current;
    if (!element) return;
    element.style.height = 'auto';
    const needed = element.scrollHeight;
    element.style.height = `${Math.min(needed, MAX_HEIGHT)}px`;
    element.style.overflowY = needed > MAX_HEIGHT ? 'auto' : 'hidden';
  }, [question]);

  return (
    <form
      className="composer"
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit();
      }}
    >
      <div className="composer__box">
        <label className="visually-hidden" htmlFor="question">Votre question</label>
        <textarea
          id="question"
          ref={(node) => {
            local.current = node;
            if (inputRef) inputRef.current = node;
          }}
          className="composer__input"
          rows={1}
          maxLength={4000}
          placeholder="Demandez-moi ce que vous voulez…"
          value={question}
          onChange={(event) => onQuestionChange(event.target.value)}
          onKeyDown={(event) => {
            // Entrée envoie, Maj+Entrée insère une ligne : convention attendue
            // d'un composer de conversation. La composition IME est respectée.
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              onSubmit();
            }
          }}
        />
        <div className="composer__controls">
          <ScenarioMenu value={scenario} onChange={onScenarioChange} />
          {/*
            aria-disabled plutôt que disabled : un bouton désactivé alors qu'il
            porte le focus le renverrait sur <body>, et l'utilisateur clavier
            perdrait sa place. Le clic reste donc actif mais sans effet.
          */}
          <Button
            type="submit"
            variant="primary"
            iconOnly
            className="composer__send"
            aria-label="Envoyer la question"
            aria-disabled={busy}
          >
            <IconSend />
          </Button>
        </div>
      </div>
      <p className="composer__legend">Réponses simulées · aucune requête réseau</p>
    </form>
  );
}
