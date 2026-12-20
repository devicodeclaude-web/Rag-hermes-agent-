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
          <button type="submit" className="button button--primary" disabled={busy}>
            Envoyer
          </button>
        </div>
      </div>
      <p className="composer__legend">
        Votre intelligence. Vos connaissances. Votre liberté. — réponses simulées, aucune requête réseau.
      </p>
    </form>
  );
}
