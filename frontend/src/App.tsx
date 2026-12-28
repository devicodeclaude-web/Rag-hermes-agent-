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
import type { PresentationLevel } from './engine/presentation';
import type { TurnResult } from './engine/contract';
import type { EngineTransport } from './engine/fixtures';
import { createEngineSession } from './engine/session';
import { createDemoFixtureTransport, type DemoScenario } from './engine/demoTransport';
import { toViewReply } from './engine/viewModel';
import './design-system/base.css';

const LOADING_DELAY_MS = tokens.motion.loadingHintMs;

export type TurnStatus = 'waiting' | 'loading' | 'complete' | 'abstained' | 'error';

export type Turn = {
  id: string;
  question: string;
  status: TurnStatus;
  result: TurnResult | null;
  error: string;
  retryable: boolean;
};

type Props = {
  /** Transport uniquement simulé dans cette tranche ; jamais un backend. */
  transport?: EngineTransport;
};

export function App({ transport }: Props = {}) {
  const demo = useMemo(() => createDemoFixtureTransport(), []);
  const engine = useMemo(() => createEngineSession({ transport: transport ?? demo.transport, mode: 'auto' }), [demo, transport]);

  const [screen, setScreen] = useState<ScreenId>('home');
  const [navOpen, setNavOpen] = useState(false);
  const [navExpanded, setNavExpanded] = useState(false);
  const [theme, setTheme] = useState<ThemePreference>('system');
  const [question, setQuestion] = useState('');
  const [scenario, setScenario] = useState<DemoScenario>('answer');
  const [presentationLevel, setPresentationLevel] = useState<PresentationLevel>('essentiel');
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
  const navDrawer = useRef<HTMLDivElement | null>(null);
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

  useEffect(() => {
    engine.setIdentity('identite-fictive-locale');
    return () => {
      clearPending();
      engine.setIdentity(null);
    };
  }, [clearPending, engine]);

  const closeNav = useCallback(() => {
    setNavOpen(false);
    if (navOpen) navToggle.current?.focus();
  }, [navOpen]);
  useEscapeKey(navOpen, closeNav);

  // Le tiroir prend le focus à l'ouverture : un lecteur d'écran annonce la
  // région apparue, et la tabulation repart de l'intérieur plutôt que du
  // dernier élément de l'en-tête.
  useEffect(() => {
    if (navOpen) navDrawer.current?.focus();
  }, [navOpen]);

  /**
   * Confine la tabulation au tiroir ouvert, sur mobile uniquement.
   *
   * Le voile masque le contenu sans le retirer de l'ordre de tabulation : sans
   * ce confinement, Tab atteignait les tuiles et le composer invisibles derrière
   * lui (mesuré). L'écoute est posée sur le DOCUMENT et non sur le tiroir : un
   * gestionnaire porté par le tiroir ne voit rien tant que le focus est ailleurs,
   * et ne pourrait donc pas RAPATRIER un focus resté dans l'en-tête.
   *
   * Le cycle est recalculé à chaque frappe sur les éléments réellement affichés :
   * figer une liste laisserait sortir tout contrôle ajouté plus tard.
   */
  useEffect(() => {
    if (!navOpen) return;
    function confiner(event: globalThis.KeyboardEvent) {
      if (event.key !== 'Tab') return;
      if (!window.matchMedia(`(max-width: ${tokens.layout.mobileBreakpointPx}px)`).matches) return;
      const drawer = navDrawer.current;
      if (!drawer) return;
      const cibles = [...drawer.querySelectorAll<HTMLElement>('button, [href], input, select, textarea')]
        .filter((node) => node.offsetParent !== null);
      if (cibles.length === 0) return;
      const premier = cibles[0]!;
      const dernier = cibles[cibles.length - 1]!;
      const courant = document.activeElement;
      const dedans = courant instanceof Node && drawer.contains(courant);
      if (!dedans) {
        // Focus égaré hors du modal : on le ramène au lieu de le laisser filer.
        event.preventDefault();
        (event.shiftKey ? dernier : premier).focus();
      } else if (event.shiftKey && (courant === premier || courant === drawer)) {
        event.preventDefault();
        dernier.focus();
      } else if (!event.shiftKey && courant === dernier) {
        event.preventDefault();
        premier.focus();
      }
    }
    document.addEventListener('keydown', confiner);
    return () => document.removeEventListener('keydown', confiner);
  }, [navOpen]);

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

  /**
   * Dérivation UNIQUE de l'indisponibilité, descendue dans l'écran.
   *
   * Elle était calculée deux fois, sur deux ensembles différents : ici tous les
   * tours, et dans HomeScreen le dernier seulement. Le second pilotait
   * `aria-disabled` du bouton d'envoi tandis que le premier refusait l'envoi —
   * donc, en relançant un tour antérieur, le bouton s'éclairait au survol puis
   * refusait l'action, ce que le design system interdit explicitement.
   */
  const sessionUncertain = turns.some((turn) => turn.status === 'error' && !turn.retryable);
  const busy = sessionUncertain || turns.some((turn) => turn.status === 'waiting' || turn.status === 'loading');

  /** Lance (ou relance) un tour identifié, sans jamais en créer un doublon. */
  async function run(turnId: string, text: string) {
    clearPending();
    const controller = new AbortController();
    pending.current = controller;
    const generationAtStart = generation.current;
    const alive = () => generation.current === generationAtStart && !controller.signal.aborted;

    patchTurn(turnId, { status: 'waiting', result: null, error: '', retryable: false });
    const timer = window.setTimeout(() => {
      if (alive()) patchTurn(turnId, { status: 'loading' });
    }, LOADING_DELAY_MS);
    loadingTimer.current = timer;

    try {
      demo.setScenario(scenario);
      const outcome = await engine.ask(text);
      if (!alive()) return;
      if (outcome.kind === 'turn') {
        patchTurn(turnId, { result: outcome.turn,
          status: outcome.turn.outcome.kind === 'answer' ? 'complete' : 'abstained', error: '', retryable: false });
      } else if (outcome.kind !== 'stale-identity' && outcome.kind !== 'masked') {
        // Une réponse 200 invalide peut avoir consommé un tour, comme une perte
        // de transport (y compris un AbortError non déclenché par l'interface).
        const uncertain = outcome.kind === 'transport' || outcome.kind === 'aborted' || outcome.kind === 'protocol';
        patchTurn(turnId, { status: 'error', result: null, retryable: !uncertain,
          error: uncertain
            ? outcome.kind === 'protocol'
              ? 'Réponse de démonstration invalide (protocol). Issue de session incertaine ; ouvrez une nouvelle discussion.'
              : 'Issue de session incertaine (transport simulé). Aucun rejeu possible ici ; ouvrez une nouvelle discussion.'
            : `Erreur de démonstration : ${outcome.kind}. Aucun moteur réel sollicité.` });
      }
    } catch {
      if (!alive()) return;
      patchTurn(turnId, { status: 'error', result: null, retryable: false,
        error: 'Erreur de démonstration imprévue. Aucun moteur réel sollicité.' });
    } finally {
      window.clearTimeout(timer);
      if (loadingTimer.current === timer) loadingTimer.current = null;
      if (pending.current === controller) pending.current = null;
    }
  }

  function newDiscussion() {
    clearPending();
    engine.setIdentity('identite-fictive-locale');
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
    if (sessionUncertain) {
      setHint('Issue incertaine : ouvrez une nouvelle discussion avant d’envoyer.');
      return;
    }
    if (busy || pending.current) {
      setHint('Une réponse simulée est en cours : patientez avant d’envoyer.');
      return;
    }
    nextTurnId.current += 1;
    const id = `tour-${nextTurnId.current}`;
    setTurns((list) => [...list, { id, question: trimmed, status: 'waiting', result: null, error: '', retryable: false }]);
    setQuestion('');
    setHint('');
    setSourcesTurnId(null);
    setFocusedSourceId(null);
    void run(id, trimmed);
  }

  /** Réessai réel : la même question repart, et remplace le tour en échec. */
  function retry(turnId: string) {
    const turn = turns.find((item) => item.id === turnId);
    if (!turn || !turn.retryable) return;
    if (sessionUncertain) {
      setHint('Issue incertaine : ouvrez une nouvelle discussion avant de réessayer.');
      return;
    }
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
  const sourcesReply = sourcesTurn?.result ? toViewReply(sourcesTurn.result, presentationLevel) : null;
  const sources = sourcesReply?.kind === 'answer' ? sourcesReply.sources : [];
  const sourcesVisible = screen === 'home' && sources.length > 0;

  return (
    <div className={`app${sourcesVisible ? ' app--sources' : ''}${navExpanded ? ' app--nav-expanded' : ''}`}>
      <AppHeader
        navOpen={navOpen}
        navToggleRef={navToggle}
        onToggleNav={() => setNavOpen((open) => !open)}
        theme={theme}
        onThemeChange={setTheme}
      />
      <div className="app__body">
        {/*
          Sous le point de bascule mobile, ce tiroir est un MODAL : il a un voile
          et Échap, il doit donc aussi confiner le focus. Sans confinement, la
          tabulation traversait le voile pour atteindre les tuiles et le
          composer, masqués derrière lui — mesuré. `role`/`aria-modal` ne sont
          posés QUE sur mobile : au-dessus du point de bascule, la colonne est
          une navigation permanente, et l'annoncer comme un dialogue serait faux.
        */}
        <div
          id="hermes-nav-drawer"
          ref={navDrawer}
          tabIndex={navOpen ? -1 : undefined}
          className={`app__nav${navOpen ? ' app__nav--open' : ''}`}
          role={navOpen ? 'dialog' : undefined}
          aria-modal={navOpen ? true : undefined}
          aria-label={navOpen ? 'Navigation principale' : undefined}
        >
          <SideNav current={screen} onSelect={selectScreen} onNewDiscussion={newDiscussion}
            compactExpanded={navExpanded} onToggleCompact={() => setNavExpanded((value) => !value)} />
        </div>
        {navOpen && (
          /*
            Le voile n'est plus un <button> : il occupait un arrêt de tabulation
            au milieu du tiroir, pour une action qu'Échap et la bascule d'en-tête
            offrent déjà au clavier. Un div non focalisable ferme donc à la
            souris sans polluer l'ordre de tabulation.
          */
          <div className="app__scrim" aria-hidden="true" onClick={closeNav} />
        )}
        <main className="app__main">
          {screen === 'home' ? (
            <HomeScreen
              busy={busy}
              sessionUncertain={sessionUncertain}
              presentationLevel={presentationLevel}
              onPresentationLevelChange={setPresentationLevel}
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
            <div className="sources__scrim" aria-hidden="true" onClick={closeSources} />
            <SourcesPanel sources={sources} highlightId={focusedSourceId} onClose={closeSources} />
          </>
        )}
      </div>
    </div>
  );
}
