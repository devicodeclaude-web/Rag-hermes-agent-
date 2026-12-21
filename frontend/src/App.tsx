import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AppHeader } from './components/AppHeader';
import { SideNav } from './components/SideNav';
import { SourcesPanel } from './components/SourcesPanel';
import { HomeScreen, type Phase } from './screens/HomeScreen';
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

type Props = {
  /**
   * Adaptateur injectable : UI-001 ne parle à aucun backend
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
  const [asked, setAsked] = useState('');
  const [reply, setReply] = useState<DemoReply | null>(null);
  const [error, setError] = useState('');
  const [phase, setPhase] = useState<Phase>('empty');
  const [sourcesOpen, setSourcesOpen] = useState(false);
  const [hint, setHint] = useState('');

  const pending = useRef<AbortController | null>(null);
  const generation = useRef(0);
  const loadingTimer = useRef<number | null>(null);
  const sourcesTrigger = useRef<HTMLElement | null>(null);
  const navToggle = useRef<HTMLButtonElement | null>(null);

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

  /** Ferme le panneau et rend le focus au bouton qui l'avait ouvert. */
  const closeSources = useCallback(() => {
    setSourcesOpen(false);
    sourcesTrigger.current?.focus();
    sourcesTrigger.current = null;
  }, []);

  const openSources = useCallback(() => {
    sourcesTrigger.current = document.activeElement as HTMLElement | null;
    setSourcesOpen(true);
  }, []);

  function newDiscussion() {
    clearPending();
    closeNav();
    setQuestion('');
    setAsked('');
    setReply(null);
    setError('');
    setHint('');
    setSourcesOpen(false);
    setPhase('empty');
  }

  async function submit() {
    const trimmed = question.trim();
    if (!trimmed) {
      // Jamais de commande muette : l'utilisateur doit savoir pourquoi rien ne
      // se passe, y compris au lecteur d'écran via la région live existante.
      setHint('Saisissez une question avant d’envoyer.');
      return;
    }
    clearPending();
    const controller = new AbortController();
    pending.current = controller;
    const run = generation.current;

    setAsked(trimmed);
    setQuestion('');
    setReply(null);
    setError('');
    setHint('');
    setSourcesOpen(false);
    setPhase('waiting');
    const timer = window.setTimeout(() => {
      if (generation.current === run) setPhase('loading');
    }, LOADING_DELAY_MS);
    loadingTimer.current = timer;

    try {
      const result = await adapter.ask({ question: trimmed, scenario, signal: controller.signal });
      if (generation.current !== run) return;
      setReply(result);
      setPhase(result.kind === 'answer' ? 'complete' : 'abstained');
    } catch (reason) {
      if (generation.current !== run || controller.signal.aborted) return;
      // Une panne reste une panne : jamais présentée comme une abstention.
      setError(reason instanceof Error ? reason.message : 'Erreur de démonstration.');
      setPhase('error');
    } finally {
      window.clearTimeout(timer);
      if (loadingTimer.current === timer) loadingTimer.current = null;
      if (pending.current === controller) pending.current = null;
    }
  }

  function selectScreen(id: ScreenId) {
    // Le panneau de sources appartient à la conversation : il ne doit pas
    // survivre à un changement d'écran, ni garder la grille à trois colonnes.
    setSourcesOpen(false);
    sourcesTrigger.current = null;
    setScreen(id);
    closeNav();
  }

  const definition = SCREENS.find((item) => item.id === screen) ?? SCREENS[0]!;
  const sourcesVisible = sourcesOpen && screen === 'home' && reply?.kind === 'answer';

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
          <SideNav current={screen} onSelect={selectScreen} />
          <button type="button" className="button button--quiet app__new" onClick={newDiscussion}>
            Nouvelle discussion
          </button>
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
              phase={phase}
              asked={asked}
              reply={reply}
              error={error}
              hint={hint}
              question={question}
              scenario={scenario}
              sourcesOpen={sourcesVisible}
              onQuestionChange={setQuestion}
              onScenarioChange={setScenario}
              onSubmit={submit}
              onOpenSources={openSources}
            />
          ) : (
            <PlaceholderScreen screen={definition} />
          )}
        </main>
        {sourcesVisible && reply?.kind === 'answer' && (
          <>
            <button
              type="button"
              className="sources__scrim"
              aria-label="Fermer le panneau de sources"
              onClick={closeSources}
            />
            <SourcesPanel sources={reply.sources} onClose={closeSources} />
          </>
        )}
      </div>
    </div>
  );
}
