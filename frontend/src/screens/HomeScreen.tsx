import { Composer } from '../components/Composer';
import type { DemoReply, DemoScenario } from '../services/mockConversation';

export type Phase = 'empty' | 'waiting' | 'loading' | 'complete' | 'abstained' | 'error';

const PHASE_LABEL: Record<Phase, string> = {
  empty: 'Conversation vide.',
  waiting: 'En attente · simulation',
  loading: 'Chargement · simulation',
  complete: 'Réponse terminée · démonstration',
  abstained: 'Abstention · démonstration',
  error: 'Erreur · démonstration',
};

type Props = {
  phase: Phase;
  asked: string;
  reply: DemoReply | null;
  error: string;
  /** Message d'aide (question vide), distinct d'une panne. */
  hint: string;
  question: string;
  scenario: DemoScenario;
  sourcesOpen: boolean;
  onQuestionChange: (value: string) => void;
  onScenarioChange: (value: DemoScenario) => void;
  onSubmit: () => void;
  onOpenSources: () => void;
};

const SUGGESTIONS = ['Analyser un document', 'Explorer mes connaissances', 'Préparer une synthèse', 'Rédiger une note'];

export function HomeScreen({
  phase,
  asked,
  reply,
  error,
  hint,
  question,
  scenario,
  sourcesOpen,
  onQuestionChange,
  onScenarioChange,
  onSubmit,
  onOpenSources,
}: Props) {
  const busy = phase === 'waiting' || phase === 'loading';
  const started = Boolean(asked);

  return (
    <div className="home">
      <div className="home__scroll">
        {!started && (
          <section className="welcome">
            <p className="welcome__eyebrow">VOTRE INTELLIGENCE PERSONNELLE</p>
            <h1>Que souhaitez-vous explorer aujourd’hui ?</h1>
            <p className="welcome__lead">Toutes vos connaissances, à portée de question.</p>
            <ul className="welcome__tiles">
              {SUGGESTIONS.map((label) => (
                <li key={label}>
                  <button type="button" className="tile" onClick={() => onQuestionChange(label)}>
                    {label}
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}

        {started && <h1 className="visually-hidden">Que souhaitez-vous explorer aujourd’hui ?</h1>}

        <p className="turn__phase" role="status" aria-live="polite">
          {hint || PHASE_LABEL[phase]}
        </p>

        {started && (
          <article className="turn" aria-busy={busy}>
            <p className="turn__question">{asked}</p>
            {busy && (
              <div className="turn__skeleton" aria-hidden="true">
                <span /><span /><span />
              </div>
            )}
            {error && <p className="turn__error" role="alert">{error}</p>}
            {reply && (
              <div className={`turn__answer turn__answer--${reply.kind}`}>
                <p className="turn__author"><span aria-hidden="true">✳</span> Hermes · simulation</p>
                <p>{reply.text}</p>
                {reply.kind === 'answer' && (
                  <button
                    type="button"
                    className="button button--quiet"
                    aria-expanded={sourcesOpen}
                    aria-controls="hermes-sources"
                    onClick={onOpenSources}
                  >
                    Voir la source fictive
                  </button>
                )}
              </div>
            )}
          </article>
        )}
      </div>

      <Composer
        question={question}
        onQuestionChange={onQuestionChange}
        scenario={scenario}
        onScenarioChange={onScenarioChange}
        onSubmit={onSubmit}
        busy={busy}
      />
    </div>
  );
}
