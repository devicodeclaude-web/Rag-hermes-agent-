/** Réponses brutes de démonstration ; jamais un transport réseau. */
import { tokens } from '../design-system/tokens';
import type { EngineTransport, TransportReply } from './fixtures';
import { fixtureBody } from './fixtures';
import { demoAbstentionBody, demoAnswerBody } from './demoBodies';

export type DemoScenario = 'answer' | 'abstention' | 'error';

function wait(delayMs: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) { reject(new DOMException('Simulation interrompue', 'AbortError')); return; }
    const onAbort = () => { clearTimeout(timer); reject(new DOMException('Simulation interrompue', 'AbortError')); };
    const timer = setTimeout(() => { signal.removeEventListener('abort', onAbort); resolve(); }, delayMs);
    signal.addEventListener('abort', onAbort, { once: true });
  });
}

/** Chaque 200 est un CORPS fictif validé ensuite par parseTurn ; pas un DemoReply converti. */
export function createDemoFixtureTransport(delayMs: number = tokens.motion.demoLatencyMs): {
  transport: EngineTransport;
  setScenario: (scenario: DemoScenario) => void;
  calls: () => number;
} {
  let scenario: DemoScenario = 'answer';
  let count = 0;
  let nextConversation = 0;
  const conversations = new Map<string, { rank: number; identity: string }>();
  const transport: EngineTransport = async (request, context): Promise<TransportReply> => {
    count += 1;
    const selected = scenario;
    await wait(delayMs, context.signal);
    if (request.intent === 'close') return { status: 200, body: { closed: true } };
    if (selected === 'error') return { status: 502, body: { error: 'generation_failed' } };
    if (request.conversationId !== null && conversations.get(request.conversationId)?.identity !== context.identity) {
      return { status: 404, body: { error: 'unknown_conversation' } };
    }
    const conversationId = request.conversationId ?? `fixture-conversation-${++nextConversation}`;
    const rank = (conversations.get(conversationId)?.rank ?? 0) + 1;
    conversations.set(conversationId, { rank, identity: context.identity });
    const body = fixtureBody(selected === 'abstention' ? 'abstention' : 'answer');
    body['response'] = selected === 'abstention' ? demoAbstentionBody() : demoAnswerBody(rank);
    body['conversation_id'] = conversationId;
    body['turn_index'] = rank;
    body['mode'] = request.mode;
    body['retrieval_question'] = selected === 'answer' && rank === 1
      ? 'Comment rattacher une affirmation à un passage ? (fixture)'
      : null;
    return { status: 200, body };
  };
  return { transport, setScenario: (value) => { scenario = value; }, calls: () => count };
}
