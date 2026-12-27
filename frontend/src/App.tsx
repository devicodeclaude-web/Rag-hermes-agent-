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

  useEffect(() => clearPending, [clearPending]);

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
