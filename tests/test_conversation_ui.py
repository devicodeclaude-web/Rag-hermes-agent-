"""Course UI : un tour différé ne doit pas revenir après changement d'identité."""
from __future__ import annotations

import subprocess
import unittest

from rag_hermes.web_ui import APP_JS


# DOM réduit mais réel code JS du produit, avec fetch différé et réponse privée.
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
let resolveFetch;
global.fetch = () => new Promise(resolve => { resolveFetch = resolve; });
vm.runInThisContext(fs.readFileSync(0, 'utf8'));
const get = id => document.getElementById(id);
async function scenario(reset) {
  get('token').value = 'alice-fixture';
  get('conversation-question').value = 'Question privee Alice';
  const inFlight = get('conversation-form').events.submit({
    preventDefault() {}, currentTarget: {querySelector() { return new Element(); }}
  });
  assert.equal(typeof resolveFetch, 'function');
  if (reset === 'token') {
    get('answer').textContent = 'Ancienne reponse Alice';
    get('citations').append(new Element());
    for (const id of ['document-content', 'question', 'conversation-question',
                      'document-id', 'source-uri']) get(id).value = 'Brouillon prive Alice';
    get('token').value = 'bob-fixture';
    get('token').events.change();
    assert.equal(get('answer').textContent, '', 'legacy answer visible under new token');
    assert.equal(get('citations').children.length, 0, 'legacy citations visible under new token');
    for (const id of ['document-content', 'question', 'conversation-question',
                      'document-id', 'source-uri']) {
      assert.equal(get(id).value, '', `private draft remains after token change: ${id}`);
    }
  } else {
    get('conversation-new').events.click();
  }
  resolveFetch({ok: true, status: 200, json: async () => ({
    conversation_id: 'alice-conversation', turn_index: 1,
    response: {answer: 'Reponse privee Alice', abstained: false, citations: []}
  })});
  await inFlight;
  assert.equal(get('conversation-messages').children.length, 0, 'private response redisplayed after reset');
  assert.equal(get('conversation-status').textContent, 'Nouvelle conversation.');
}
(async () => {
  await scenario('token');
  await scenario('new');
  get('token').value = 'alice-fixture';
  get('question').value = 'Question privee Alice';
  const pending = get('question-form').events.submit({
    preventDefault() {}, currentTarget: get('question-form')
  });
  assert.equal(get('question-form').querySelector().disabled, true);
  get('token').value = 'bob-fixture';
  get('token').events.change();
  assert.equal(get('question-form').querySelector().disabled, false, 'new identity blocked by prior request');
  resolveFetch({ok: true, status: 200, json: async () => ({
    answer: 'Reponse privee Alice', abstained: false, citations: []
  })});
  await pending;
  assert.equal(get('answer').textContent, '', 'legacy in-flight answer redisplayed');
})().catch(error => { console.error(error); process.exitCode = 1; });
"""


class ConversationUiRaceTests(unittest.TestCase):
    def test_in_flight_response_never_reappears_after_token_or_session_reset(self) -> None:
        run = subprocess.run(["node", "-e", _NODE_TEST], input=APP_JS,
                             text=True, capture_output=True, timeout=10, check=False)
        self.assertEqual(run.returncode, 0, run.stderr)
