import type { DemoScenario } from '../services/mockConversation';

type Props = {
  question: string;
  onQuestionChange: (value: string) => void;
  scenario: DemoScenario;
  onScenarioChange: (value: DemoScenario) => void;
  onSubmit: () => void;
  busy: boolean;
};

export function Composer({ question, onQuestionChange, scenario, onScenarioChange, onSubmit, busy }: Props) {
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
          className="composer__input"
          rows={2}
          maxLength={4000}
          placeholder="Demandez-moi ce que vous voulez…"
          value={question}
          onChange={(event) => onQuestionChange(event.target.value)}
        />
        <div className="composer__controls">
          <span className="field field--inline">
            <label htmlFor="scenario">Scénario de démonstration</label>
            <select
              id="scenario"
              value={scenario}
              onChange={(event) => onScenarioChange(event.target.value as DemoScenario)}
            >
              <option value="answer">Réponse fictive</option>
              <option value="abstention">Abstention fictive</option>
              <option value="error">Erreur fictive</option>
            </select>
          </span>
          {/*
            aria-disabled plutôt que disabled : un bouton désactivé alors qu'il
            porte le focus le renverrait sur <body>, et l'utilisateur clavier
            perdrait sa place. Le clic reste donc actif mais sans effet.
          */}
          <button type="submit" className="button button--primary" aria-disabled={busy}>
            Envoyer
          </button>
        </div>
      </div>
      {/*
        Le slogan appartient à l'écran d'accueil : sous le composer, il ne doit
        rester que l'avertissement, pour qu'un message de statut ne soit jamais
        dilué dans une phrase de marque.
      */}
      <p className="composer__legend">Réponses simulées · aucune requête réseau</p>
    </form>
  );
}
