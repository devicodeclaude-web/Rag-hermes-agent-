INDEX_HTML = """<!doctype html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>RAG Hermes — V1 locale</title>
  <style>
    :root { color-scheme: dark; font-family: system-ui, sans-serif; }
    body { margin: 0; background: #0b1020; color: #edf2ff; }
    main { width: min(760px, calc(100% - 24px)); margin: 0 auto; padding: 24px 0 48px; }
    h1 { font-size: clamp(1.6rem, 6vw, 2.4rem); margin-bottom: 6px; }
    .lead { color: #aebbd6; margin-top: 0; }
    section { background: #151d32; border: 1px solid #293653; border-radius: 16px; padding: 18px; margin-top: 16px; }
    label { display: block; margin-top: 12px; font-weight: 650; }
    input, textarea, select, button { box-sizing: border-box; width: 100%; font: inherit; border-radius: 10px; }
    input, textarea, select { margin-top: 6px; padding: 12px; color: #f7f9ff; background: #0d1426; border: 1px solid #3b4c70; }
    textarea { min-height: 130px; resize: vertical; }
    button { margin-top: 16px; padding: 13px; border: 0; background: #6d7cff; color: white; font-weight: 750; cursor: pointer; }
    button:disabled { opacity: .55; cursor: wait; }
    input[type="checkbox"] { width: auto; margin-right: 8px; }
    .grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
    .status { min-height: 24px; color: #9fd2ff; white-space: pre-wrap; }
    .answer { line-height: 1.55; white-space: pre-wrap; }
    .citation, .web-answer, .general-answer { padding: 12px; margin-top: 10px; background: #0d1426; border-left: 3px solid #6d7cff; overflow-wrap: anywhere; }
    .web-source { color: #aebbd6; overflow-wrap: anywhere; }
    .warning { color: #ffd27d; font-size: .92rem; }
    @media (max-width: 560px) { .grid { grid-template-columns: 1fr; } section { padding: 14px; } }
  </style>
</head>
<body>
<main>
  <h1>RAG Hermes</h1>
  <p class="lead">Importez un texte, puis posez une question. Les réponses restent liées aux sources autorisées.</p>
  <p class="warning">V1 locale : l'identité (tenant, utilisateur, groupes, niveau d'accès) est dérivée côté serveur du jeton ci-dessous, jamais saisie dans la requête. En production, ce jeton sera délivré par le fournisseur d'identité.</p>

  <section aria-labelledby="token-title">
    <h2 id="token-title">Jeton d'accès</h2>
    <label>Jeton porteur (Authorization: Bearer …)<input id="token" type="password" autocomplete="off" placeholder="collez votre jeton"></label>
    <p class="warning">Avant de changer de jeton, utilisez « Nouvelle conversation » : changer de jeton efface l’écran mais ne ferme pas l’ancienne session côté serveur. Si la fermeture échoue, son état reste réservé à l’ancien utilisateur.</p>
  </section>

  <section aria-labelledby="document-title">
    <h2 id="document-title">1. Importer un document</h2>
    <form id="document-form">
      <label>Identifiant<input id="document-id" required value="guide-local"></label>
      <label>Source<input id="source-uri" required value="local://guide-local"></label>
      <label>Contenu<textarea id="document-content" required placeholder="Collez ici votre documentation…"></textarea></label>
      <button type="submit">Importer</button>
    </form>
    <p id="document-status" class="status" role="status"></p>
  </section>

  <section aria-labelledby="question-title">
    <h2 id="question-title">2. Poser une question</h2>
    <form id="question-form">
      <label>Question<textarea id="question" required placeholder="Comment installer Hermes ?"></textarea></label>
      <button type="submit">Rechercher une réponse</button>
    </form>
    <p id="question-status" class="status" role="status"></p>
    <div id="answer" class="answer"></div>
    <div id="citations"></div>
  </section>

  <section aria-labelledby="conversation-title">
    <h2 id="conversation-title">3. Conversation (prototype local)</h2>
    <p class="warning">Mémoire temporaire du serveur. Documents reste le mode par défaut. Auto cherche d'abord dans les documents ; le repli en chat général exige une autorisation explicite et ne transmet ni document ni historique au chat. Le chat général nécessite RAG_CHAT_BASE_URL et RAG_CHAT_MODEL. La recherche web est un mode distinct : la question est envoyée au moteur de recherche configuré ; si des résultats existent, la question, leurs titres, URL et extraits sont aussi transmis au modèle de synthèse configuré, sans documents privés ni historique. Ce mode est disponible seulement si RAG_WEBSEARCH_BASE_URL, RAG_WEB_ANSWERER_BASE_URL et RAG_WEB_ANSWERER_MODEL sont configurés ; ses sources ne sont pas des citations documentaires. Si un reformulateur est configuré, la question de suivi peut être reformulée pour la recherche ; la question différente utilisée pour la recherche est affichée uniquement si la réponse reste documentaire.</p>
    <form id="conversation-form">
      <label>Mode<select id="conversation-mode"><option value="documents" selected>Documents et citations</option><option value="auto">Auto : documents d'abord</option><option value="general">Chat général, sans sources</option><option value="websearch">Recherche web, sources non vérifiées</option></select></label>
      <label><input id="conversation-general-fallback" type="checkbox" disabled>En mode Auto, autoriser le repli en chat général sans sources après une abstention documentaire</label>
      <label>Question<textarea id="conversation-question" required maxlength="4000" placeholder="Comment installer Hermes ?"></textarea></label>
      <label><input id="conversation-follow-up" type="checkbox">Question de suivi liée à la précédente</label>
      <label>Question autonome pour la recherche (facultative pour un suivi)<textarea id="conversation-standalone" maxlength="4000" placeholder="Ex. Avec quel outil installer Hermes ?"></textarea></label>
      <button type="submit">Envoyer</button>
    </form>
    <button id="conversation-new" type="button">Nouvelle conversation</button>
    <p id="conversation-status" class="status" role="status"></p>
    <p id="conversation-cleanup-status" class="status" role="status"></p>
    <div id="conversation-messages"></div>
  </section>
</main>
<script src="/app.js"></script>
</body>
</html>
"""

APP_JS = """\
'use strict';
(() => {
  const byId = (id) => document.getElementById(id);
  const authHeaders = () => {
    const token = byId('token').value.trim();
    const headers = {'Content-Type': 'application/json'};
    if (token) headers['Authorization'] = 'Bearer ' + token;
    return headers;
  };
  async function post(path, payload, signal) {
    const response = await fetch(path, {
      method: 'POST',
      headers: authHeaders(),
      body: JSON.stringify(payload),
      signal
    });
    const data = await response.json();
    if (!response.ok) {
      if (response.status === 401) throw new Error('Jeton manquant ou invalide.');
      throw new Error(data.error || 'Erreur HTTP');
    }
    return data;
  }
  let identityEpoch = 0;
  let activeDocumentRequest = null;
  let activeQuestionRequest = null;
  byId('document-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const button = event.currentTarget.querySelector('button');
    button.disabled = true;
    const epoch = identityEpoch;
    const tokenAtStart = byId('token').value;
    const controller = new AbortController();
    activeDocumentRequest = controller;
    byId('document-status').textContent = 'Import en cours…';
    try {
      // tenant_id et owner_id ne sont PAS envoyés : le serveur les dérive du jeton.
      const result = await post('/api/documents', {
        document: {
          document_id: byId('document-id').value.trim(),
          content: byId('document-content').value,
          visibility: 'private',
          allowed_groups: [],
          allowed_users: [],
          classification: 0,
          doc_version: 1,
          source_uri: byId('source-uri').value.trim()
        }
      }, controller.signal);
      if (epoch === identityEpoch && tokenAtStart === byId('token').value) {
        byId('document-status').textContent = `Document importé : ${result.chunk_count} segment(s).`;
      }
    } catch (error) {
      if (epoch === identityEpoch && tokenAtStart === byId('token').value) {
        byId('document-status').textContent = `Échec : ${error.message}`;
      }
    } finally {
      if (activeDocumentRequest === controller) {
        activeDocumentRequest = null;
        button.disabled = false;
      }
    }
  });
  byId('question-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const button = event.currentTarget.querySelector('button');
    button.disabled = true;
    const epoch = identityEpoch;
    const tokenAtStart = byId('token').value;
    const controller = new AbortController();
    activeQuestionRequest = controller;
    byId('question-status').textContent = 'Recherche en cours…';
    byId('answer').textContent = '';
    byId('citations').replaceChildren();
    try {
      const result = await post('/api/questions', {
        question: byId('question').value
      }, controller.signal);
      if (epoch !== identityEpoch || tokenAtStart !== byId('token').value) return;
      byId('question-status').textContent = result.abstained ? 'Abstention : preuve insuffisante.' : 'Réponse fondée sur la source ci-dessous.';
      byId('answer').textContent = result.answer;
      for (const citation of result.citations) {
        const box = document.createElement('div');
        box.className = 'citation';
        const title = document.createElement('strong');
        title.textContent = `${citation.document_id} — ${citation.source_uri}`;
        const quote = document.createElement('p');
        quote.textContent = citation.quote;
        box.append(title, quote);
        byId('citations').append(box);
      }
    } catch (error) {
      if (epoch === identityEpoch && tokenAtStart === byId('token').value) {
        byId('question-status').textContent = `Échec : ${error.message}`;
      }
    } finally {
      if (activeQuestionRequest === controller) {
        activeQuestionRequest = null;
        button.disabled = false;
      }
    }
  });
  let conversationId = null;
  let conversationEpoch = 0;
  let activeConversationRequest = null;
  const pendingClosures = new Set();
  const closingPromises = new Map();
  const retiringRequests = new Set();
  const closePending = (id, tokenAtStart, identityAtStart) => {
    if (!pendingClosures.has(id) ||
        tokenAtStart !== byId('token').value || identityAtStart !== identityEpoch) return;
    if (closingPromises.has(id)) return closingPromises.get(id);
    const task = (async () => {
      try {
        await post('/api/conversations/close', {conversation_id: id});
        if (identityAtStart === identityEpoch && tokenAtStart === byId('token').value) {
          pendingClosures.delete(id);
          if (!pendingClosures.size) byId('conversation-cleanup-status').textContent = '';
        }
      } catch (error) {
        if (identityAtStart === identityEpoch && tokenAtStart === byId('token').value) {
          // A 409 or network failure is retryable; never discard the only ID.
          if (error.message === 'not_found') {
            pendingClosures.delete(id);
            if (!pendingClosures.size) byId('conversation-cleanup-status').textContent = '';
          } else {
            byId('conversation-cleanup-status').textContent =
              `Ancienne session non fermée (${error.message}) ; réessayer « Nouvelle conversation ».`;
          }
        }
      } finally {
        closingPromises.delete(id);
      }
    })();
    closingPromises.set(id, task);
    return task;
  };
  const retryClosures = async (tokenAtStart, identityAtStart, currentRequest) => {
    // A close must wait for the in-flight answer; otherwise 409 can leave
    // all eight places occupied when the next question is submitted.
    for (const request of [...retiringRequests]) {
      if (request !== currentRequest) await request.done;
    }
    for (const id of [...pendingClosures]) await closePending(id, tokenAtStart, identityAtStart);
  };
  const resetConversation = (abortActive = true) => {
    conversationEpoch += 1;
    if (abortActive && activeConversationRequest) activeConversationRequest.abort();
    activeConversationRequest = null;
    conversationId = null;
    byId('conversation-messages').replaceChildren();
    byId('conversation-question').value = '';
    byId('conversation-follow-up').checked = false;
    byId('conversation-general-fallback').checked = false;
    byId('conversation-standalone').value = '';
    byId('conversation-status').textContent = 'Nouvelle conversation.';
    byId('conversation-form').querySelector('button').disabled = false;
  };
  const startNewConversation = async () => {
    const oldId = conversationId;
    const tokenAtStart = byId('token').value;
    const identityAtStart = identityEpoch;
    const request = activeConversationRequest;
    if (request) {
      request.closeOnCompletion = true;
      request.hadConversationId = !!oldId;
      request.oldId = oldId;
      retiringRequests.add(request);
    }
    if (oldId) pendingClosures.add(oldId);
    resetConversation(false);
    if (request) {
      byId('conversation-cleanup-status').textContent = 'Fermeture en attente de la réponse précédente.';
    } else {
      await retryClosures(tokenAtStart, identityAtStart);
    }
  };
  byId('conversation-new').addEventListener('click', startNewConversation);
  byId('conversation-mode').addEventListener('change', () => {
    const mode = byId('conversation-mode').value;
    const documentary = mode === 'documents' || mode === 'auto';
    byId('conversation-follow-up').disabled = !documentary;
    byId('conversation-standalone').disabled = !documentary;
    byId('conversation-general-fallback').disabled = mode !== 'auto';
    return startNewConversation();
  });
  const resetIdentity = () => {
    identityEpoch += 1;
    resetConversation();
    pendingClosures.clear();
    for (const request of retiringRequests) request.abort();
    retiringRequests.clear();
    byId('conversation-cleanup-status').textContent = '';
    if (activeDocumentRequest) activeDocumentRequest.abort();
    if (activeQuestionRequest) activeQuestionRequest.abort();
    activeDocumentRequest = null;
    activeQuestionRequest = null;
    byId('document-form').querySelector('button').disabled = false;
    byId('question-form').querySelector('button').disabled = false;
    byId('answer').textContent = '';
    byId('citations').replaceChildren();
    byId('question-status').textContent = '';
    byId('document-status').textContent = '';
    for (const id of ['document-content', 'question', 'document-id', 'source-uri']) {
      byId(id).value = '';
    }
  };
  byId('token').addEventListener('input', resetIdentity);
  byId('token').addEventListener('change', resetIdentity);
  byId('conversation-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const button = event.currentTarget.querySelector('button');
    button.disabled = true;
    const question = byId('conversation-question').value.trim();
    const mode = byId('conversation-mode').value || 'documents';
    const epoch = conversationEpoch;
    const tokenAtStart = byId('token').value;
    const identityAtStart = identityEpoch;
    const controller = new AbortController();
    controller.done = new Promise(resolve => { controller.finish = resolve; });
    activeConversationRequest = controller;
    byId('conversation-status').textContent = mode === 'general' ? 'Chat en cours…'
      : (mode === 'websearch' ? 'Recherche web en cours…' : 'Recherche en cours…');
    try {
      if (pendingClosures.size || retiringRequests.size) {
        await retryClosures(tokenAtStart, identityAtStart, controller);
      }
      if (epoch !== conversationEpoch || identityAtStart !== identityEpoch) return;
      const result = await post('/api/conversations', {
        mode, question,
        conversation_id: conversationId,
        follow_up: (mode === 'documents' || mode === 'auto') && byId('conversation-follow-up').checked,
        standalone_question: (mode === 'documents' || mode === 'auto') && byId('conversation-follow-up').checked
          ? (byId('conversation-standalone').value.trim() || null) : null,
        allow_general_fallback: mode === 'auto' && byId('conversation-general-fallback').checked
      }, controller.signal);
      if (controller.closeOnCompletion) {
        if (identityAtStart === identityEpoch && tokenAtStart === byId('token').value) {
          pendingClosures.add(result.conversation_id);
          await closePending(result.conversation_id, tokenAtStart, identityAtStart);
        }
        return;
      }
      if (epoch !== conversationEpoch || tokenAtStart !== byId('token').value) return;
      const resolvedMode = mode === 'auto' ? result.resolved_mode : mode;
      if (mode === 'auto' && resolvedMode !== 'documents' && resolvedMode !== 'general') {
        throw new Error('Mode de réponse inconnu.');
      }
      const replyStatus = resolvedMode === 'general' ? 'Réponse générale, sans sources.'
        : resolvedMode === 'websearch'
          ? (result.response.abstained ? 'Aucun résultat web.' : 'Réponse web, sans citations documentaires.')
          : (result.response.abstained ? 'Abstention documentaire.' : 'Réponse citée.');
      conversationId = result.conversation_id;
      const article = document.createElement('article');
      article.className = resolvedMode === 'websearch' ? 'web-answer'
        : (resolvedMode === 'general' ? 'general-answer' : 'citation');
      const heading = document.createElement('strong');
      heading.textContent = `Tour ${result.turn_index} — ${question}`;
      const answer = document.createElement('p');
      answer.textContent = result.response.answer;
      article.append(heading, answer);
      if (mode === 'auto' || mode === 'websearch' || mode === 'general') {
        const origin = document.createElement('p');
        origin.textContent = replyStatus;
        article.append(origin);
      }
      if (result.retrieval_question) {
        const searched = document.createElement('p');
        searched.textContent = `Question recherchée : ${result.retrieval_question}`;
        article.append(searched);
      }
      for (const citation of result.response.citations) {
        const source = document.createElement('p');
        source.textContent = `${citation.document_id} — ${citation.source_uri} : ${citation.quote}`;
        article.append(source);
      }
      if (mode === 'websearch') {
        for (const source of result.web_sources || []) {
          const item = document.createElement('p');
          item.className = 'web-source';
          item.textContent = `Source web (non vérifiée) : ${source.title} — ${source.url}`;
          article.append(item);
        }
      }
      byId('conversation-messages').append(article);
      byId('conversation-question').value = '';
      byId('conversation-standalone').value = '';
      byId('conversation-status').textContent = replyStatus;
    } catch (error) {
      if (controller.closeOnCompletion && identityAtStart === identityEpoch &&
          tokenAtStart === byId('token').value) {
        // Never wait on later requests here: they are waiting on OUR done.
        if (controller.oldId) {
          await closePending(controller.oldId, tokenAtStart, identityAtStart);
        }
        if (!pendingClosures.size && !controller.hadConversationId) byId('conversation-cleanup-status').textContent =
          'Réponse interrompue : une session sans identifiant peut rester occupée.';
        return;
      }
      if (epoch === conversationEpoch && tokenAtStart === byId('token').value) {
        byId('conversation-status').textContent = `Échec : ${error.message}`;
      }
    } finally {
      retiringRequests.delete(controller);
      controller.finish();
      if (activeConversationRequest === controller) {
        activeConversationRequest = null;
        button.disabled = false;
      }
    }
  });
})();
"""
