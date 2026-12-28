import { useId, type RefObject } from 'react';
import { AnswerBody } from '../components/AnswerBody';
import { Button } from '../components/Button';
import { Composer } from '../components/Composer';
import { HermesMark } from '../components/HermesMark';
import { IconCompass, IconDocument, IconEdit, IconNote, IconRetry, IconSynthesis } from '../components/icons';
import type { Turn, TurnStatus } from '../App';
import { toViewReply, type ViewReply } from '../engine/viewModel';
import type { DemoScenario } from '../engine/demoTransport';
import { PRESENTATION_LEVELS, type PresentationLevel } from '../engine/presentation';

const STATUS_LABEL: Record<TurnStatus, string> = {
  waiting: 'En attente · simulation',
  loading: 'Chargement · simulation',
  complete: 'Réponse terminée · démonstration',
  abstained: 'Abstention · démonstration',
  error: 'Erreur · démonstration',
};

const EMPTY_LABEL = 'Conversation vide.';

type Props = {
  /**
   * Indisponibilité dérivée par `App`, et par lui seul : c'est la même valeur
   * qui refuse l'envoi et qui éteint le bouton. Deux dérivations avaient
   * divergé, et le bouton promettait une action qu'il refusait ensuite.
   */
  busy: boolean;
  sessionUncertain: boolean;
  presentationLevel: PresentationLevel;
  onPresentationLevelChange: (level: PresentationLevel) => void;
  turns: Turn[];
  /** Message d'aide (question vide, envoi pendant une requête) : pas une panne. */
  hint: string;
  question: string;
  scenario: DemoScenario;
  openSourcesTurnId: string | null;
  composerRef: RefObject<HTMLTextAreaElement | null>;
  onQuestionChange: (value: string) => void;
  onScenarioChange: (value: DemoScenario) => void;
  onSubmit: () => void;
  onOpenSources: (turnId: string, sourceId: string | null) => void;
  onRetry: (turnId: string) => void;
  onRephrase: (turnId: string) => void;
};

const SUGGESTIONS = [
  { label: 'Analyser un document', Icon: IconDocument },
  { label: 'Explorer mes connaissances', Icon: IconCompass },
  { label: 'Préparer une synthèse', Icon: IconSynthesis },
  { label: 'Rédiger une note', Icon: IconNote },
];

function TurnMetadata({ reply, level, onOpenSources }: {
  reply: ViewReply;
  level: PresentationLevel;
  onOpenSources: (sourceId: string) => void;
}) {
  const sources = reply.kind === 'answer' ? reply.sources : [];
  const retrieval = reply.retrieval.kind === 'reformulated' ? reply.retrieval.value
    : reply.retrieval.kind === 'none' ? 'Aucune reformulation confirmée (fixture).'
      : 'inconnue';
  if (level === 'essentiel') {
    return (
      <details className="presentation__details">
        <summary>Consulter la question recherchée</summary>
        <p>{reply.retrieval.kind === 'unknown'
          ? 'Question recherchée : inconnue dans cette démonstration.' : retrieval}</p>
      </details>
    );
  }
  return (
    <div className="presentation__metadata">
      <p>Question recherchée fictive : {retrieval}</p>
      <p>Mode résolu fictif : {reply.resolvedMode ?? 'inconnu'}</p>
      {sources.length > 0 && (
        <button className="button button--quiet" type="button" onClick={() => onOpenSources(sources[0]!.id)}>
          Sources documentaires de démonstration
        </button>
      )}
      {level === 'expert' && (
        <div className="presentation__provenance">
          <p>Mode demandé fictif : {reply.requestedMode ?? 'inconnu'}</p>
          <p>Limites : démonstration sur fixtures, sans vérification par un serveur réel. Aucun score ni rang disponible.</p>
          {sources.length > 0 && (
            <ul aria-label="Provenance fictive">
              {sources.map((source) => (
                <li key={source.id}>Document : {source.documentId} · fragment : {source.chunkId} · origine : {source.sourceUri}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

export function HomeScreen({
  busy,
  sessionUncertain,
  presentationLevel,
  onPresentationLevelChange,
  turns,
  hint,
  question,
  scenario,
  openSourcesTurnId,
  composerRef,
  onQuestionChange,
  onScenarioChange,
  onSubmit,
  onOpenSources,
  onRetry,
  onRephrase,
}: Props) {
  const levelGroupId = useId();
  const last = turns[turns.length - 1];
  const active = turns.find((turn) => turn.status === 'waiting' || turn.status === 'loading');
  const started = turns.length > 0;

  return (
    <div className="home">
      <div className="home__scroll">
        {!started && (
          <section className="welcome">
            {/*
              Le symbole animé n'apparaît qu'ici, sur un écran au repos, et une
              seule fois : une marque qui bouge au-dessus d'un texte en train
              d'être lu serait une distraction, pas une signature.
            */}
            <HermesMark className="welcome__mark" animated />
            <p className="welcome__eyebrow">VOTRE INTELLIGENCE PERSONNELLE</p>
            <h1>Que souhaitez-vous explorer aujourd’hui ?</h1>
            <p className="welcome__lead">Toutes vos connaissances, à portée de question.</p>
            <ul className="welcome__tiles" aria-label="Suggestions de démonstration">
              {SUGGESTIONS.map(({ label, Icon }) => (
                <li key={label}>
                  <button type="button" className="tile" onClick={() => onQuestionChange(label)}>
                    <Icon className="tile__icon" />
                    <span>{label}</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}

        {started && <h1 className="visually-hidden">Que souhaitez-vous explorer aujourd’hui ?</h1>}

        {started && (
          <fieldset className="presentation" aria-label="Niveau de présentation">
            <legend className="presentation__legend">Lecture de démonstration · même réponse</legend>
            <div className="presentation__options">
              {PRESENTATION_LEVELS.map((level) => (
                <span className="presentation__option" key={level}>
                  <input id={`${levelGroupId}-${level}`} type="radio" name={`${levelGroupId}-level`}
                    value={level} checked={presentationLevel === level}
                    onChange={() => onPresentationLevelChange(level)} />
                  <label htmlFor={`${levelGroupId}-${level}`}>{level[0]!.toUpperCase() + level.slice(1)}</label>
                </span>
              ))}
            </div>
          </fieldset>
        )}

        <p className="turn__phase" role="status" aria-live="polite">
          {hint || (active ? STATUS_LABEL[active.status] : last ? STATUS_LABEL[last.status] : EMPTY_LABEL)}
        </p>

        {turns.map((turn, index) => {
          const reply = turn.result ? toViewReply(turn.result, presentationLevel) : null;
          return (
          <article
            key={turn.id}
            className="turn"
            aria-label={`Échange ${index + 1} sur ${turns.length}`}
            aria-busy={turn.status === 'waiting' || turn.status === 'loading'}
          >
            <p className="turn__question">{turn.question}</p>

            {(turn.status === 'waiting' || turn.status === 'loading') && (
              <div className="turn__skeleton" aria-hidden="true">
                <span /><span /><span />
              </div>
            )}

            {turn.status === 'error' && (
              <div className="failure" role="alert">
                <p className="failure__tag">Erreur</p>
                <p className="failure__text">{turn.error}</p>
                {/* Réessayer n'est offert que si la session n'a pas d'issue incertaine.
                    Reformuler remet la question dans le champ sans nouvelle requête. */}
                <p className="failure__actions">
                  {turn.retryable && !sessionUncertain && (
                    <Button aria-label="Réessayer cette question" onClick={() => onRetry(turn.id)}>
                      <IconRetry />
                      <span>Réessayer</span>
                    </Button>
                  )}
                  <Button variant="quiet" aria-label="Reformuler cette question" onClick={() => onRephrase(turn.id)}>
                    <IconEdit />
                    <span>Reformuler</span>
                  </Button>
                </p>
              </div>
            )}

            {reply?.kind === 'abstention' && (
              <div className="abstention">
                <p className="abstention__tag">Abstention</p>
                <p className="abstention__text">{reply.text}</p>
                <p className="abstention__actions">
                  <Button aria-label="Reformuler cette question" onClick={() => onRephrase(turn.id)}>
                    <IconEdit />
                    <span>Reformuler</span>
                  </Button>
                </p>
              </div>
            )}

            {reply?.kind === 'answer' && (
              <AnswerBody
                text={reply.text}
                sources={reply.sources}
                sourcesOpen={openSourcesTurnId === turn.id}
                onOpenSource={(sourceId) => onOpenSources(turn.id, sourceId)}
              />
            )}
            {reply && (
              <TurnMetadata reply={reply} level={presentationLevel}
                onOpenSources={(sourceId) => onOpenSources(turn.id, sourceId)} />
            )}
          </article>
          );
        })}
      </div>

      <Composer
        question={question}
        onQuestionChange={onQuestionChange}
        scenario={scenario}
        onScenarioChange={onScenarioChange}
        onSubmit={onSubmit}
        busy={busy}
        inputRef={composerRef}
      />
    </div>
  );
}
