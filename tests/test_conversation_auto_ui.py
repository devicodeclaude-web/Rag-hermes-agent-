"""Le mode automatique de l'interface reste documentaire sans opt-in explicite."""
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
  assert.equal(path, '/api/conversations');
  return {ok: true, status: 200, json: async () => ({
    conversation_id: 'auto-session', mode: 'auto', turn_index: 1,
    resolved_mode: 'documents', response: {answer: 'Preuve insuffisante', abstained: true, citations: []}
  })};
};
vm.runInThisContext(fs.readFileSync(0, 'utf8'));
const get = id => document.getElementById(id);
(async () => {
  get('token').value = 'alice';
  get('conversation-mode').value = 'auto';
  await get('conversation-mode').events.change();
  assert.equal(get('conversation-follow-up').disabled, false);
  assert.equal(get('conversation-general-fallback').disabled, false);
  get('conversation-question').value = 'Fait inconnu';
  await get('conversation-form').events.submit({preventDefault() {}, currentTarget: get('conversation-form')});
  assert.equal(calls[0].body.mode, 'auto');
  assert.equal(calls[0].body.allow_general_fallback, false);
  assert.equal(get('conversation-status').textContent, 'Abstention documentaire.');
  assert.equal(get('conversation-messages').children.length, 1);
})().catch(error => { console.error(error); process.exitCode = 1; });
"""

_NODE_FALLBACK_TEST = r"""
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
  const free = body.mode === 'general' || (body.mode === 'auto' && body.allow_general_fallback);
  return {ok: true, status: 200, json: async () => ({
    conversation_id: 'session', turn_index: 1,
    resolved_mode: free ? 'general' : 'documents',
    response: {answer: free ? 'Chat libre' : 'Preuve insuffisante', abstained: !free, citations: []}
  })};
};
vm.runInThisContext(fs.readFileSync(0, 'utf8'));
const get = id => document.getElementById(id);
(async () => {
  get('token').value = 'alice';
  get('conversation-mode').value = 'auto';
  await get('conversation-mode').events.change();
  get('conversation-general-fallback').checked = true;
  get('conversation-question').value = 'Fait inconnu';
  await get('conversation-form').events.submit({preventDefault() {}, currentTarget: get('conversation-form')});
  assert.equal(calls[0].body.allow_general_fallback, true);
  assert.equal(get('conversation-status').textContent, 'Réponse générale, sans sources.');
  const first = get('conversation-messages').children[0];
  assert.notEqual(first.className, 'citation', 'auto fallback disguised as cited answer');
  assert.equal(first.children[2].textContent, 'Réponse générale, sans sources.');

  get('conversation-general-fallback').checked = false;
  get('conversation-question').value = 'Un autre fait inconnu';
  await get('conversation-form').events.submit({preventDefault() {}, currentTarget: get('conversation-form')});
  assert.equal(calls[1].body.allow_general_fallback, false);
  assert.equal(get('conversation-status').textContent, 'Abstention documentaire.');
  assert.equal(first.children[2].textContent, 'Réponse générale, sans sources.',
               'earlier general answer lost its provenance after a documentary turn');
  assert.equal(get('conversation-messages').children[1].children[2].textContent,
               'Abstention documentaire.');

  get('conversation-general-fallback').checked = true;
  await get('conversation-new').events.click();
  assert.equal(get('conversation-general-fallback').checked, false,
               'consent persisted into a new conversation');
  get('conversation-question').value = 'Autre fait inconnu';
  await get('conversation-form').events.submit({preventDefault() {}, currentTarget: get('conversation-form')});
  assert.equal(calls[3].body.allow_general_fallback, false);
  assert.equal(get('conversation-status').textContent, 'Abstention documentaire.');
})().catch(error => { console.error(error); process.exitCode = 1; });
"""


_NODE_GENERAL_TEST = r"""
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
let turns = 0;
global.fetch = async (path, options) => {
  if (path === '/api/conversations/close') return {ok: true, status: 200, json: async () => ({closed: true})};
  assert.equal(path, '/api/conversations');
  const body = JSON.parse(options.body);
  assert.equal(body.mode, 'general');
  return {ok: true, status: 200, json: async () => ({
    conversation_id: 'general-session', turn_index: ++turns, resolved_mode: 'general',
    response: {answer: '<script>texte non fiable</script>', abstained: false, citations: []}
  })};
};
vm.runInThisContext(fs.readFileSync(0, 'utf8'));
const get = id => document.getElementById(id);
(async () => {
  get('token').value = 'alice';
  get('conversation-mode').value = 'general';
  await get('conversation-mode').events.change();
  for (const question of ['Bonjour', 'Encore']) {
    get('conversation-question').value = question;
    await get('conversation-form').events.submit({preventDefault() {}, currentTarget: get('conversation-form')});
  }
  assert.equal(turns, 2);
  assert.equal(get('conversation-messages').children.length, 2);
  for (const article of get('conversation-messages').children) {
    assert.notEqual(article.className, 'citation', 'free chat was dressed as a cited answer');
    assert.equal(article.children[1].textContent, '<script>texte non fiable</script>');
    assert.equal(article.children[2].textContent, 'Réponse générale, sans sources.',
                 'the origin of each past turn must stay visible');
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
"""


class ConversationAutoUiTests(unittest.TestCase):
    def test_auto_is_explicit_and_never_falls_back_by_default(self):
        self.assertIn('la question différente utilisée pour la recherche est affichée uniquement si la réponse reste documentaire', INDEX_HTML)
        self.assertIn('<option value="documents" selected>', INDEX_HTML)
        self.assertIn('<option value="auto">', INDEX_HTML)
        self.assertIn('id="conversation-general-fallback" type="checkbox" disabled', INDEX_HTML)
        run = subprocess.run(["node", "-e", _NODE_TEST], input=APP_JS,
                             text=True, capture_output=True, timeout=10, check=False)
        self.assertEqual(run.returncode, 0, run.stderr)

    def test_explicit_general_origin_remains_visible_per_turn(self):
        run = subprocess.run(["node", "-e", _NODE_GENERAL_TEST], input=APP_JS,
                             text=True, capture_output=True, timeout=10, check=False)
        self.assertEqual(run.returncode, 0, run.stderr)

    def test_explicit_fallback_is_labeled_general_and_consent_resets(self):
        run = subprocess.run(["node", "-e", _NODE_FALLBACK_TEST], input=APP_JS,
                             text=True, capture_output=True, timeout=10, check=False)
        self.assertEqual(run.returncode, 0, run.stderr)
