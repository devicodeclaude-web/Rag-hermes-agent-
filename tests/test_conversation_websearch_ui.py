"""Le mode web montre ses sources sans les présenter comme citations documentaires."""
import subprocess
import unittest

from rag_hermes.web_ui import APP_JS, INDEX_HTML


_NODE_TEST = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
class Element {
  constructor() { this.value = ''; this.checked = false; this.textContent = ''; this.children = []; this.events = {}; this.disabled = false; }
  addEventListener(name, callback) { this.events[name] = callback; }
  replaceChildren() { this.children = []; }
  append(...children) { this.children.push(...children); }
  querySelector() { if (!this.button) this.button = new Element(); return this.button; }
}
const elements = new Map();
global.document = {
  getElementById(id) { if (!elements.has(id)) elements.set(id, new Element()); return elements.get(id); },
  createElement() { return new Element(); }
};
const calls = [];
global.fetch = async (path, options) => {
  const body = JSON.parse(options.body);
  calls.push({path, body});
  if (path === '/api/conversations/close') return {ok: true, status: 200, json: async () => ({closed: true})};
  return {ok: true, status: 200, json: async () => ({
    conversation_id: body.mode + '-id', mode: body.mode, resolved_mode: body.mode,
    turn_index: 1, web_sources: body.mode === 'websearch'
      ? [{title: '<img src=x onerror=alert(1)>', url: 'https://example.test/?q=<script>'}]
      : null,
    response: {answer: 'Synthèse web [W1]', abstained: false, citations: []}
  })};
};
vm.runInThisContext(fs.readFileSync(0, 'utf8'));
const get = id => document.getElementById(id);
(async () => {
  get('token').value = 'alice';
  get('conversation-mode').value = 'websearch';
  await get('conversation-mode').events.change();
  assert.equal(get('conversation-follow-up').disabled, true);
  assert.equal(get('conversation-standalone').disabled, true);
  get('conversation-question').value = 'Quel temps ?';
  await get('conversation-form').events.submit({preventDefault() {}, currentTarget: get('conversation-form')});
  assert.equal(calls[0].body.mode, 'websearch');
  assert.equal(calls[0].body.follow_up, false);
  assert.equal(calls[0].body.standalone_question, null);
  assert.equal(calls[0].body.allow_general_fallback, false);
  assert.equal(get('conversation-status').textContent, 'Réponse web, sans citations documentaires.');
  const article = get('conversation-messages').children[0];
  assert.equal(article.className, 'web-answer', 'web answer mislabeled as a document citation');
  assert.equal(article.children[2].textContent, 'Réponse web, sans citations documentaires.');
  assert.equal(article.children[3].textContent,
               'Source web (non vérifiée) : <img src=x onerror=alert(1)> — https://example.test/?q=<script>');
  assert.equal(article.children[3].children.length, 0, 'source web interpreted as markup or clickable link');
  get('token').value = 'bob';
  get('token').events.change();
  assert.equal(get('conversation-messages').children.length, 0);
})().catch(error => { console.error(error); process.exitCode = 1; });
"""


class ConversationWebSearchUiTests(unittest.TestCase):
    def test_explicit_websearch_separates_untrusted_web_sources_from_document_citations(self):
        self.assertIn('<input id="token" type="password"', INDEX_HTML)
        self.assertIn('<option value="documents" selected>', INDEX_HTML)
        self.assertIn('<option value="websearch">', INDEX_HTML)
        self.assertIn('la question est envoyée au moteur de recherche configuré ; si des résultats existent, la question, leurs titres, URL et extraits sont aussi transmis au modèle de synthèse configuré', INDEX_HTML)
        self.assertIn('changer de jeton efface l’écran mais ne ferme pas l’ancienne session côté serveur', INDEX_HTML)
        run = subprocess.run(["node", "-e", _NODE_TEST], input=APP_JS,
                             text=True, capture_output=True, timeout=10, check=False)
        self.assertEqual(run.returncode, 0, run.stderr)
