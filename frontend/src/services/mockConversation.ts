/**
 * Adaptateur de conversation — frontière de données unique du frontend.
 *
 * UI-001 ne fournit qu'une implémentation simulée. Un futur adaptateur HTTP
 * implémentera la même interface ; aucun composant ne connaît le transport.
 */
import { tokens } from '../design-system/tokens';

export type DemoScenario = 'answer' | 'abstention' | 'error';

export type DemoSource = {
  id: string;
  title: string;
  excerpt: string;
  label: string;
};

export type DemoReply =
  | { kind: 'answer'; text: string; sources: DemoSource[] }
  | { kind: 'abstention'; text: string; sources: [] };

export interface ConversationAdapter {
  ask(input: { question: string; scenario: DemoScenario; signal?: AbortSignal }): Promise<DemoReply>;
}

const source: DemoSource = {
  id: 'demo-1',
  title: 'Guide Hermes fictif',
  excerpt: 'Un assistant documentaire associe les réponses aux passages pertinents de ses documents.',
  label: 'Source fictive · aucune recherche réelle',
};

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
    async ask({ scenario, signal }): Promise<DemoReply> {
      await pause(delayMs, signal);
      if (scenario === 'error') throw new Error('Erreur de démonstration : aucun service réel sollicité.');
      if (scenario === 'abstention') {
        return {
          kind: 'abstention',
          text: 'Abstention de démonstration : aucune source réelle n’a été consultée.',
          sources: [],
        };
      }
      return {
        kind: 'answer',
        text: 'Réponse de démonstration : aucun document réel ni moteur RAG n’a été interrogé.',
        sources: [source],
      };
    },
  };
}
