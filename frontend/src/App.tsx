import { useCallback, useEffect, useRef, useState } from 'react';
import { AppHeader } from './components/AppHeader';
import { SideNav } from './components/SideNav';
import { SourcesPanel } from './components/SourcesPanel';
import { HomeScreen, type Phase } from './screens/HomeScreen';
import { PlaceholderScreen } from './screens/PlaceholderScreen';
import { SCREENS, type ScreenId } from './screens/screens';
import { useAppliedTheme, useThemeTokens, type ThemePreference } from './hooks/useTheme';
import { createMockConversationService, type DemoReply, type DemoScenario } from './services/mockConversation';
import './design-system/base.css';

/** Adaptateur simulé : UI-001 ne parle à aucun backend (cf. docs/ui/API_CONTRACT.md). */
const service = createMockConversationService();
const LOADING_DELAY_MS = 140;

export function App() {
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

  const pending = useRef<AbortController | null>(null);
  const generation = useRef(0);
  const loadingTimer = useRef<number | null>(null);

  useThemeTokens();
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

  useEffect(() => {
    if (!navOpen) return;
    const handler = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setNavOpen(false);
    };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [navOpen]);

  function newDiscussion() {
    clearPending();
    setQuestion('');
    setAsked('');
    setReply(null);
    setError('');
    setSourcesOpen(false);
    setPhase('empty');
  }

  async function submit() {
    const trimmed = question.trim();
    if (!trimmed) return;
    clearPending();
    const controller = new AbortController();
    pending.current = controller;
    const run = generation.current;

    setAsked(trimmed);
    setQuestion('');
    setReply(null);
    setError('');
    setSourcesOpen(false);
    setPhase('waiting');
    const timer = window.setTimeout(() => {
      if (generation.current === run) setPhase('loading');
    }, LOADING_DELAY_MS);
    loadingTimer.current = timer;

    try {
      const result = await service.ask({ question: trimmed, scenario, signal: controller.signal });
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
    setScreen(id);
    setNavOpen(false);
  }

  const definition = SCREENS.find((item) => item.id === screen) ?? SCREENS[0]!;

  return (
    <div className={`app${sourcesOpen ? ' app--sources' : ''}`}>
      <AppHeader
        navOpen={navOpen}
        onToggleNav={() => setNavOpen((open) => !open)}
        theme={theme}
        onThemeChange={setTheme}
      />
      <div className="app__body">
        <div className={`app__nav${navOpen ? ' app__nav--open' : ''}`}>
          <SideNav current={screen} open={navOpen} onSelect={selectScreen} />
          <button type="button" className="button button--quiet app__new" onClick={newDiscussion}>
            Nouvelle discussion
          </button>
        </div>
        {navOpen && (
          <button
            type="button"
            className="app__scrim"
            aria-label="Fermer la navigation"
            onClick={() => setNavOpen(false)}
          />
        )}
        <main className="app__main">
          {screen === 'home' ? (
            <HomeScreen
              phase={phase}
              asked={asked}
              reply={reply}
              error={error}
              question={question}
              scenario={scenario}
              onQuestionChange={setQuestion}
              onScenarioChange={setScenario}
              onSubmit={submit}
              onOpenSources={() => setSourcesOpen(true)}
            />
          ) : (
            <PlaceholderScreen screen={definition} />
          )}
        </main>
        {sourcesOpen && reply?.kind === 'answer' && (
          <>
            <button
              type="button"
              className="sources__scrim"
              aria-label="Fermer le panneau de sources"
              onClick={() => setSourcesOpen(false)}
            />
            <SourcesPanel sources={reply.sources} onClose={() => setSourcesOpen(false)} />
          </>
        )}
      </div>
    </div>
  );
}
