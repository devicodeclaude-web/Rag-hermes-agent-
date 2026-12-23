import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AppHeader } from './components/AppHeader';
import { SideNav } from './components/SideNav';
import { SourcesPanel } from './components/SourcesPanel';
import { HomeScreen } from './screens/HomeScreen';
import { PlaceholderScreen } from './screens/PlaceholderScreen';
import { SCREENS, type ScreenId } from './screens/screens';
import { useEscapeKey } from './accessibility/useEscapeKey';
import { useAppliedTheme, type ThemePreference } from './hooks/useTheme';
import { tokens } from './design-system/tokens';
import {
  createMockConversationService,
  type ConversationAdapter,
  type DemoReply,
  type DemoScenario,
} from './services/mockConversation';
import './design-system/base.css';

const LOADING_DELAY_MS = tokens.motion.loadingHintMs;

export type TurnStatus = 'waiting' | 'loading' | 'complete' | 'abstained' | 'error';

export type Turn = {
  id: string;
  question: string;
  status: TurnStatus;
  reply: DemoReply | null;
  error: string;
};

type Props = {
  /**
   * Adaptateur injectable : cette tranche ne parle à aucun backend
   * (cf. docs/ui/API_CONTRACT.md), et les tests pilotent la temporisation.
   */
  service?: ConversationAdapter;
};

export function App({ service }: Props = {}) {
  const adapter = useMemo(() => service ?? createMockConversationService(), [service]);

  const [screen, setScreen] = useState<ScreenId>('home');
  const [navOpen, setNavOpen] = useState(false);
  const [theme, setTheme] = useState<ThemePreference>('system');
  const [question, setQuestion] = useState('');
  const [scenario, setScenario] = useState<DemoScenario>('answer');
  const [turns, setTurns] = useState<Turn[]>([]);
  const [sourcesTurnId, setSourcesTurnId] = useState<string | null>(null);
  const [focusedSourceId, setFocusedSourceId] = useState<string | null>(null);
  const [hint, setHint] = useState('');

  const pending = useRef<AbortController | null>(null);
  const generation = useRef(0);
  const nextTurnId = useRef(0);
  const loadingTimer = useRef<number | null>(null);
  const sourcesTrigger = useRef<HTMLElement | null>(null);
  const navToggle = useRef<HTMLButtonElement | null>(null);
  const composerInput = useRef<HTMLTextAreaElement | null>(null);

  useAppliedTheme(theme);

  /** Invalide tout tour en vol : aucune réponse périmée ne peut revenir à l'écran. */
  const clearPending = useCallback(() => {
    generation.current += 1;
    pending.current?.abort();
    pending.current = null;
    if (loadingTimer.current !== null) {
      window.clearTimeout(loadingTimer.current);
      loadingTimer.current = null;
    }
  }, []);

  useEffect(() => clearPending, [clearPending]);

  const closeNav = useCallback(() => {
    setNavOpen(false);
    if (navOpen) navToggle.current?.focus();
  }, [navOpen]);
  useEscapeKey(navOpen, closeNav);

  /** Ferme le panneau et rend le focus au contrôle qui l'avait ouvert. */
  const closeSources = useCallback(() => {
    setSourcesTurnId(null);
    setFocusedSourceId(null);
    sourcesTrigger.current?.focus();
    sourcesTrigger.current = null;
  }, []);

  const openSources = useCallback((turnId: string, sourceId: string | null) => {
    sourcesTrigger.current = document.activeElement as HTMLElement | null;
    setSourcesTurnId(turnId);
    setFocusedSourceId(sourceId);
  }, []);

  const patchTurn = useCallback((id: string, update: Partial<Turn>) => {
    setTurns((list) => list.map((turn) => (turn.id === id ? { ...turn, ...update } : turn)));
  }, []);

  const busy = turns.some((turn) => turn.status === 'waiting' || turn.status === 'loading');

  /** Lance (ou relance) un tour identifié, sans jamais en créer un doublon. */
  async function run(turnId: string, text: string) {
    clearPending();
    const controller = new AbortController();
    pending.current = controller;
    const generationAtStart = generation.current;
    const alive = () => generation.current === generationAtStart && !controller.signal.aborted;

    patchTurn(turnId, { status: 'waiting', reply: null, error: '' });
    const timer = window.setTimeout(() => {
      if (alive()) patchTurn(turnId, { status: 'loading' });
    }, LOADING_DELAY_MS);
    loadingTimer.current = timer;

    try {
      const turnIndex = turns.findIndex((turn) => turn.id === turnId);
      const result = await adapter.ask({
        question: text,
        scenario,
        turn: turnIndex < 0 ? turns.length : turnIndex,
        signal: controller.signal,
      });
      if (!alive()) return;
      patchTurn(turnId, {
        reply: result,
        status: result.kind === 'answer' ? 'complete' : 'abstained',
        error: '',
      });
    } catch (reason) {
      if (!alive()) return;
      // Une panne reste une panne : jamais présentée comme une abstention.
      patchTurn(turnId, {
        status: 'error',
        reply: null,
        error: reason instanceof Error ? reason.message : 'Erreur de démonstration.',
      });
    } finally {
      window.clearTimeout(timer);
      if (loadingTimer.current === timer) loadingTimer.current = null;
      if (pending.current === controller) pending.current = null;
    }
  }

  function newDiscussion() {
    clearPending();
    closeNav();
    setScreen('home');
    setQuestion('');
    setTurns([]);
    setHint('');
    setSourcesTurnId(null);
    setFocusedSourceId(null);
    sourcesTrigger.current = null;
  }

  function submit() {
    const trimmed = question.trim();
    if (!trimmed) {
      // Jamais de commande muette : l'utilisateur doit savoir pourquoi rien ne
      // se passe, y compris au lecteur d'écran via la région live existante.
      setHint('Saisissez une question avant d’envoyer.');
      return;
    }
    // React n'a pas encore publié `turns` lors de deux submit dans la même
    // tâche : le ref de la requête est le verrou synchrone de réentrance.
    if (busy || pending.current) {
      setHint('Une réponse simulée est en cours : patientez avant d’envoyer.');
      return;
    }
    nextTurnId.current += 1;
    const id = `tour-${nextTurnId.current}`;
    setTurns((list) => [...list, { id, question: trimmed, status: 'waiting', reply: null, error: '' }]);
    setQuestion('');
    setHint('');
    setSourcesTurnId(null);
    setFocusedSourceId(null);
    void run(id, trimmed);
  }

  /** Réessai réel : la même question repart, et remplace le tour en échec. */
  function retry(turnId: string) {
    const turn = turns.find((item) => item.id === turnId);
    if (!turn) return;
    if (pending.current) {
      setHint('Une réponse simulée est en cours : patientez avant de réessayer.');
      return;
    }
    setHint('');
    void run(turnId, turn.question);
  }

  /** Reformulation réelle : la question revient dans le champ, qui prend le focus. */
  function rephrase(turnId: string) {
    const turn = turns.find((item) => item.id === turnId);
    if (!turn) return;
    setQuestion(turn.question);
    setHint('');
    composerInput.current?.focus();
  }

  function selectScreen(id: ScreenId) {
    // Le panneau de sources appartient à la conversation : il ne doit pas
    // survivre à un changement d'écran, ni garder la grille à trois colonnes.
    setSourcesTurnId(null);
    setFocusedSourceId(null);
    sourcesTrigger.current = null;
    setScreen(id);
    closeNav();
  }

  const definition = SCREENS.find((item) => item.id === screen) ?? SCREENS[0]!;
  const sourcesTurn = turns.find((turn) => turn.id === sourcesTurnId) ?? null;
  const sources = sourcesTurn?.reply?.kind === 'answer' ? sourcesTurn.reply.sources : [];
  const sourcesVisible = screen === 'home' && sources.length > 0;

  return (
    <div className={`app${sourcesVisible ? ' app--sources' : ''}`}>
      <AppHeader
        navOpen={navOpen}
        navToggleRef={navToggle}
        onToggleNav={() => setNavOpen((open) => !open)}
        theme={theme}
        onThemeChange={setTheme}
      />
      <div className="app__body">
        <div id="hermes-nav-drawer" className={`app__nav${navOpen ? ' app__nav--open' : ''}`}>
          <SideNav current={screen} onSelect={selectScreen} onNewDiscussion={newDiscussion} />
        </div>
        {navOpen && (
          <button
            type="button"
            className="app__scrim"
            aria-label="Fermer la navigation"
            onClick={closeNav}
          />
        )}
        <main className="app__main">
          {screen === 'home' ? (
            <HomeScreen
              turns={turns}
              hint={hint}
              question={question}
              scenario={scenario}
              openSourcesTurnId={sourcesTurnId}
              composerRef={composerInput}
              onQuestionChange={setQuestion}
              onScenarioChange={setScenario}
              onSubmit={submit}
              onOpenSources={openSources}
              onRetry={retry}
              onRephrase={rephrase}
            />
          ) : (
            <PlaceholderScreen screen={definition} />
          )}
        </main>
        {sourcesVisible && (
          <>
            <button
              type="button"
              className="sources__scrim"
              aria-label="Fermer le panneau de sources"
              onClick={closeSources}
            />
            <SourcesPanel sources={sources} highlightId={focusedSourceId} onClose={closeSources} />
          </>
        )}
      </div>
    </div>
  );
}
