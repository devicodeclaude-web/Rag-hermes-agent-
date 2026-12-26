import { HermesMark } from './HermesMark';
import type { DemoSource } from '../services/mockConversation';

/**
 * Découpe un texte de fixture en segments de texte et en marqueurs de citation.
 *
 * Le texte vient d'une fixture committée, jamais d'une saisie ni d'un réseau :
 * il est malgré tout analysé et reconstruit en nœuds React. Aucun HTML n'est
 * injecté — `dangerouslySetInnerHTML` est interdit dans ce projet.
 */
export type AnswerSegment =
  | { kind: 'text'; value: string }
  | { kind: 'citation'; index: number };

const MARKER = /\[(\d+)\]/g;

export function parseAnswer(text: string): AnswerSegment[] {
  const segments: AnswerSegment[] = [];
  let cursor = 0;
  for (const match of text.matchAll(MARKER)) {
    const start = match.index;
    if (start > cursor) segments.push({ kind: 'text', value: text.slice(cursor, start) });
    segments.push({ kind: 'citation', index: Number(match[1]) });
    cursor = start + match[0].length;
  }
  if (cursor < text.length) segments.push({ kind: 'text', value: text.slice(cursor) });
  return segments;
}

type Props = {
  text: string;
  sources: DemoSource[];
  onOpenSource: (sourceId: string) => void;
  sourcesOpen: boolean;
};

/**
 * Présentation éditoriale : la réponse n'est pas enfermée dans une carte. Elle
 * se lit comme un texte, précédé d'une seule ligne d'attribution. Une carte
 * autour d'une réponse longue ajoute deux bordures et un fond sans rien dire de
 * plus, et force le lecteur à franchir un cadre à chaque paragraphe.
 */
export function AnswerBody({ text, sources, onOpenSource, sourcesOpen }: Props) {
  const paragraphs = text.split('\n\n');
  return (
    <div className="answer">
      <p className="answer__author">
        <HermesMark className="answer__mark" />
        <span>Hermes · simulation</span>
      </p>
      <div className="answer__body">
        {paragraphs.map((paragraph, paragraphIndex) => (
          <p
            key={paragraphIndex}
            lang={/^日本語/.test(paragraph) ? 'ja' : /^العربية/.test(paragraph) ? 'ar' : undefined}
            dir={/^العربية/.test(paragraph) ? 'rtl' : undefined}
          >
            {parseAnswer(paragraph).map((segment, index) => {
              if (segment.kind === 'text') return <span key={index}>{segment.value}</span>;
              const source = sources[segment.index - 1];
              // Un marqueur sans source correspondante serait un lien mort : on
              // affiche alors le numéro en clair, sans prétendre qu'il ouvre
              // quoi que ce soit.
              if (!source) return <span key={index} className="citation citation--orphan">[{segment.index}]</span>;
              return (
                <button
                  key={index}
                  type="button"
                  className="citation"
                  aria-label={`Source ${segment.index} : ${source.title}`}
                  aria-expanded={sourcesOpen}
                  aria-controls="hermes-sources"
                  onClick={() => onOpenSource(source.id)}
                >
                  {segment.index}
                </button>
              );
            })}
          </p>
        ))}
      </div>
    </div>
  );
}
