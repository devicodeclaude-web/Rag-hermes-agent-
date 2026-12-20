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

function pause(signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(new DOMException('Demonstration annulée', 'AbortError'));
    const onAbort = () => {
      clearTimeout(timer);
      reject(new DOMException('Demonstration annulée', 'AbortError'));
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort);
      resolve();
    }, 480);
    signal?.addEventListener('abort', onAbort, { once: true });
  });
}

export function createMockConversationService(): ConversationAdapter {
  return {
    async ask({ scenario, signal }): Promise<DemoReply> {
      await pause(signal);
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
