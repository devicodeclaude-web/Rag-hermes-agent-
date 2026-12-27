/**
 * Adaptateur de conversation — frontière de données unique du frontend.
 *
 * Cette tranche ne fournit qu'une implémentation simulée. Un futur adaptateur
 * HTTP implémentera la même interface ; aucun composant ne connaît le
 * transport.
 *
 * Toutes les réponses ci-dessous sont des FIXTURES : elles ne proviennent
 * d'aucun document, d'aucune recherche et d'aucun modèle. Les « sources » sont
 * des objets inventés, étiquetés comme tels à l'écran.
 */
import { tokens } from '../design-system/tokens';

export type DemoScenario = 'answer' | 'abstention' | 'error';

export type DemoSource = {
  id: string;
  title: string;
  excerpt: string;
  label: string;
  documentId?: string;
  chunkId?: string;
};

type DemoMetadata = {
  /** Métadonnées de fixture ; absentes = inconnues, jamais déduites. */
  retrievalQuestion?: string;
  requestedMode?: 'documents' | 'auto';
  resolvedMode?: 'documents' | 'general';
};

export type DemoReply = DemoMetadata & (
  | { kind: 'answer'; text: string; sources: DemoSource[] }
  | { kind: 'abstention'; text: string; sources: [] }
);

export interface ConversationAdapter {
  ask(input: {
    question: string;
    scenario: DemoScenario;
    /** Rang du tour : fait varier la fixture pour éprouver la mise en page. */
    turn?: number;
    signal?: AbortSignal;
  }): Promise<DemoReply>;
}

const FICTION_LABEL = 'Source fictive · aucune recherche réelle';

function source(id: string, title: string, excerpt: string): DemoSource {
  return { id, title, excerpt, label: FICTION_LABEL,
    documentId: `document-${id}`, chunkId: `fragment-${id}` };
}

/**
 * Trois fixtures de réponse, choisies à tour de rôle. Elles existent pour
 * éprouver la mise en page sur des cas qu'une phrase unique ne révèle jamais :
 * réponse longue à plusieurs paragraphes, texte multilingue (accents, tréma,
 * idéogrammes, guillemets), et citations multiples dans une même phrase.
 */
const ANSWERS: Extract<DemoReply, { kind: 'answer' }>[] = [
  {
    kind: 'answer',
    retrievalQuestion: 'Comment rattacher une affirmation à un passage ? (fixture)',
    requestedMode: 'auto', resolvedMode: 'documents',
    text:
      'Réponse de démonstration : aucun document réel ni moteur RAG n’a été interrogé. ' +
      'Un assistant documentaire rattacherait ici chaque affirmation à un passage précis [1].',
    sources: [
      source('demo-1', 'Guide Hermes fictif', 'Un assistant documentaire associe les réponses aux passages pertinents de ses documents.'),
    ],
  },
  {
    kind: 'answer', requestedMode: 'documents', resolvedMode: 'documents',
    text:
      'Réponse longue de démonstration, en plusieurs paragraphes, pour éprouver la mise en page d’un texte dense.\n\n' +
      'Premier point : la citation s’insère dans la phrase, à l’endroit exact de l’affirmation qu’elle appuie [1], ' +
      'et non reléguée en bas de bloc où plus personne ne fait le lien.\n\n' +
      'Deuxième point : lorsqu’une phrase s’appuie sur deux passages distincts [2] [3], les deux marqueurs se suivent ' +
      'sans ponctuation inventée entre eux, et chacun ouvre sa propre source.\n\n' +
      'Troisième point : ce paragraphe existe uniquement pour que la colonne de lecture soit évaluée sur une hauteur ' +
      'réaliste, avec des retours à la ligne, des mots longs comme « contre-interrogatoire » et une ponctuation française ' +
      'complète — tirets cadratins compris.',
    sources: [
      source('demo-long-1', 'Note fictive sur la citation en ligne', 'Une citation placée dans la phrase reste rattachée à l’affirmation qu’elle appuie.'),
      source('demo-long-2', 'Mémo fictif sur les sources multiples', 'Deux passages distincts peuvent soutenir une même phrase.'),
      source('demo-long-3', 'Fiche fictive de mise en page', 'Une colonne de lecture se juge sur une hauteur réaliste.'),
    ],
  },
  {
    kind: 'answer', requestedMode: 'auto', resolvedMode: 'documents',
    text:
      'Réponse multilingue de démonstration. En français d’abord, avec œ, ç, ï et « guillemets ».\n\n' +
      'In English: a retrieval assistant must keep the citation attached to the claim it supports [1].\n\n' +
      'Auf Deutsch: Gränzüberschreitende Begriffe prüfen die Silbentrennung — „Dokumentenverwaltung“ [2].\n\n' +
      '日本語でも同じです：引用は主張のすぐ隣に置かれます。' +
      '\n\nالعربية: نص قصير للتحقق من الاتجاه. Hermes [2] يضع المصدر بجانب الادعاء.',
    sources: [
      source('demo-ml-1', 'Fixture fictive multilingue', 'Les scripts non latins éprouvent l’interlignage et la coupure de mots.'),
      source('demo-ml-2', 'Fixture fictive · césure', 'Les mots composés longs révèlent les débordements horizontaux.'),
    ],
  },
];

const ABSTENTION_TEXT =
  'Abstention de démonstration : aucune source réelle n’a été consultée, donc rien ne peut être affirmé ici.';

/** Latence simulée : valeur de token, pas un nombre magique dupliqué. */
export const DEMO_LATENCY_MS = tokens.motion.demoLatencyMs;

function pause(delayMs: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(new DOMException('Démonstration annulée', 'AbortError'));
    const onAbort = () => {
      clearTimeout(timer);
      reject(new DOMException('Démonstration annulée', 'AbortError'));
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort);
      resolve();
    }, delayMs);
    signal?.addEventListener('abort', onAbort, { once: true });
  });
}

/**
 * `delayMs` est injectable pour que les tests pilotent la temporisation au lieu
 * de dormir en temps réel.
 */
export function createMockConversationService(delayMs: number = DEMO_LATENCY_MS): ConversationAdapter {
  return {
    async ask({ scenario, turn = 0, signal }): Promise<DemoReply> {
      await pause(delayMs, signal);
      if (scenario === 'error') throw new Error('Erreur de démonstration : aucun service réel sollicité.');
      if (scenario === 'abstention') {
        return { kind: 'abstention', text: ABSTENTION_TEXT, sources: [] };
      }
      // Déterministe : le même rang donne toujours la même fixture, pour que
      // les captures et les tests ne dépendent pas d'un tirage aléatoire.
      const fixture = ANSWERS[turn % ANSWERS.length]!;
      // Une mutation d'un résultat ne doit modifier ni la fixture ni un autre
      // tour (même rang ou autre instance du service).
      return { ...fixture, sources: fixture.sources.map((item) => ({ ...item })) };
    },
  };
}
