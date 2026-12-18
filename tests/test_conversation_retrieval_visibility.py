"""La requête documentaire réellement recherchée reste visible au demandeur."""
import subprocess
import unittest

from rag_hermes.web_ui import APP_JS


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
let calls = 0;
global.fetch = async (path, options) => {
  assert.equal(path, '/api/conversations');
  calls++;
  return {ok: true, status: 200, json: async () => ({
    conversation_id: 'session', turn_index: calls,
    retrieval_question: calls === 1 ? null : '<img src=x onerror=alert(1)> Comment installer Hermes ?',
    response: {answer: 'Réponse', abstained: false, citations: []}
  })};
};
vm.runInThisContext(fs.readFileSync(0, 'utf8'));
const get = id => document.getElementById(id);
(async () => {
  get('token').value = 'alice';
  get('conversation-mode').value = 'documents';
  get('conversation-question').value = 'Comment installer Hermes ?';
  await get('conversation-form').events.submit({preventDefault() {}, currentTarget: get('conversation-form')});
  assert.equal(get('conversation-messages').children[0].children.length, 2,
               'the raw search turn should not show a redundant query');
  get('conversation-question').value = 'Et sur Linux ?';
  get('conversation-follow-up').checked = true;
  await get('conversation-form').events.submit({preventDefault() {}, currentTarget: get('conversation-form')});
  const second = get('conversation-messages').children[1];
  assert.equal(second.children[0].textContent, 'Tour 2 — Et sur Linux ?');
  assert.equal(second.children[2].textContent,
               'Question recherchée : <img src=x onerror=alert(1)> Comment installer Hermes ?');
  assert.equal(second.children[2].children.length, 0, 'untrusted query became HTML');
  get('token').value = 'bob';
  get('token').events.change();
  assert.equal(get('conversation-messages').children.length, 0,
               'prior principal query remains visible');
})().catch(error => { console.error(error); process.exitCode = 1; });
"""


class ConversationRetrievalVisibilityTests(unittest.TestCase):
    def test_follow_up_shows_effective_query_only_and_clears_on_identity_change(self):
        run = subprocess.run(["node", "-e", _NODE_TEST], input=APP_JS,
                             text=True, capture_output=True, timeout=10, check=False)
        self.assertEqual(run.returncode, 0, run.stderr)
