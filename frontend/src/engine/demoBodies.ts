/** Corps littéraux fictifs, au format BRUT du contrat ; aucun DemoReply intermédiaire. */
const ANSWERS = [
  {
    answer: 'Réponse de démonstration : aucun document réel ni moteur RAG n’a été interrogé. ' +
      'Un assistant documentaire rattacherait ici chaque affirmation à un passage précis [1].',
    citations: [
      { document_id: 'document-demo-1', chunk_id: 'fragment-demo-1',
        source_uri: 'https://exemple.test/demo/1',
        quote: 'Un assistant documentaire associe les réponses aux passages pertinents de ses documents.' },
    ],
  },
  {
    answer: 'Réponse longue de démonstration, en plusieurs paragraphes, pour éprouver la mise en page d’un texte dense.\n\n' +
      'Premier point : la citation s’insère dans la phrase, à l’endroit exact de l’affirmation qu’elle appuie [1], ' +
      'et non reléguée en bas de bloc où plus personne ne fait le lien.\n\n' +
      'Deuxième point : lorsqu’une phrase s’appuie sur deux passages distincts [2] [3], les deux marqueurs se suivent ' +
      'sans ponctuation inventée entre eux, et chacun ouvre sa propre source.\n\n' +
      'Troisième point : ce paragraphe existe uniquement pour que la colonne de lecture soit évaluée sur une hauteur ' +
      'réaliste, avec des retours à la ligne, des mots longs comme « contre-interrogatoire » et une ponctuation française ' +
      'complète — tirets cadratins compris.',
    citations: [
      { document_id: 'document-demo-long-1', chunk_id: 'fragment-demo-long-1',
        source_uri: 'https://exemple.test/demo/long/1', quote: 'Une citation placée dans la phrase reste rattachée à l’affirmation qu’elle appuie.' },
      { document_id: 'document-demo-long-2', chunk_id: 'fragment-demo-long-2',
        source_uri: 'https://exemple.test/demo/long/2', quote: 'Deux passages distincts peuvent soutenir une même phrase.' },
      { document_id: 'document-demo-long-3', chunk_id: 'fragment-demo-long-3',
        source_uri: 'https://exemple.test/demo/long/3', quote: 'Une colonne de lecture se juge sur une hauteur réaliste.' },
    ],
  },
  {
    answer: 'Réponse multilingue de démonstration. En français d’abord, avec œ, ç, ï et « guillemets ».\n\n' +
      'In English: a retrieval assistant must keep the citation attached to the claim it supports [1].\n\n' +
      'Auf Deutsch: Gränzüberschreitende Begriffe prüfen die Silbentrennung — „Dokumentenverwaltung“ [2].\n\n' +
      '日本語でも同じです：引用は主張のすぐ隣に置かれます。' +
      '\n\nالعربية: نص قصير للتحقق من الاتجاه. Hermes [2] يضع المصدر بجانب الادعاء.',
    citations: [
      { document_id: 'document-demo-ml-1', chunk_id: 'fragment-demo-ml-1',
        source_uri: 'https://exemple.test/demo/ml/1', quote: 'Les scripts non latins éprouvent l’interlignage et la coupure de mots.' },
      { document_id: 'document-demo-ml-2', chunk_id: 'fragment-demo-ml-2',
        source_uri: 'https://exemple.test/demo/ml/2', quote: 'Les mots composés longs révèlent les débordements horizontaux.' },
    ],
  },
] as const;

/** Chaque appel reconstruit les quatre champs que valide parseTurn. */
export function demoAnswerBody(rank: number): { answer: string; abstained: false; citations: Array<{
  document_id: string; chunk_id: string; source_uri: string; quote: string;
}> } {
  const fixture = ANSWERS[(rank - 1) % ANSWERS.length]!;
  return { answer: fixture.answer, abstained: false,
    citations: fixture.citations.map((citation) => ({ ...citation })) };
}

export function demoAbstentionBody() {
  return {
    answer: 'Abstention de démonstration : aucune source réelle n’a été consultée, donc rien ne peut être affirmé ici.',
    abstained: true,
    citations: [],
  };
}
