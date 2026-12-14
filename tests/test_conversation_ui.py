"""Course UI : un tour différé ne doit pas revenir après changement d'identité."""
from __future__ import annotations

import subprocess
import unittest

from rag_hermes.web_ui import APP_JS, INDEX_HTML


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
const closes = [];
global.fetch = (path, options) => {
  if (path === '/api/conversations/close') {
    closes.push(JSON.parse(options.body).conversation_id);
    return Promise.resolve({ok: true, status: 200, json: async () => ({closed: true})});
  }
  return new Promise(resolve => { resolveFetch = resolve; });
};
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
  if (reset === 'new') assert.deepEqual(closes, ['alice-conversation'],
                                        'first turn reset leaked server session');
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
  get('token').value = 'alice-fixture';
  get('conversation-question').value = 'Question finale';
  const creation = get('conversation-form').events.submit({
    preventDefault() {}, currentTarget: get('conversation-form')
  });
  resolveFetch({ok: true, status: 200, json: async () => ({
    conversation_id: 'session-to-close', turn_index: 1,
    response: {answer: 'Reponse', abstained: false, citations: []}
  })});
  await creation;
  const captured = [];
  global.fetch = async (path, options) => {
    captured.push({path, body: JSON.parse(options.body)});
    return {ok: true, status: 200, json: async () => ({closed: true})};
  };
  await get('conversation-new').events.click();
  assert.deepEqual(captured, [{path: '/api/conversations/close',
                               body: {conversation_id: 'session-to-close'}}]);
  global.fetch = async () => ({ok: true, status: 200, json: async () => ({
    conversation_id: 'active-session', turn_index: 1,
    response: {answer: 'Reponse', abstained: false, citations: []}
  })});
  get('conversation-question').value = 'Question active';
  await get('conversation-form').events.submit({
    preventDefault() {}, currentTarget: get('conversation-form')
  });
  global.fetch = async () => ({ok: false, status: 409, json: async () => ({
    error: 'conversation_busy'
  })});
  await get('conversation-new').events.click();
  assert.match(get('conversation-cleanup-status').textContent, /session non fermée/);
  const retried = [];
  global.fetch = async (path, options) => {
    retried.push(JSON.parse(options.body).conversation_id);
    return {ok: true, status: 200, json: async () => ({closed: true})};
  };
  await get('conversation-new').events.click();
  assert.deepEqual(retried, ['active-session'], 'failed close was not retried');
  global.fetch = async () => ({ok: true, status: 200, json: async () => ({
    conversation_id: 'closing-session', turn_index: 1,
    response: {answer: 'Reponse', abstained: false, citations: []}
  })});
  get('conversation-question').value = 'Nouvelle question';
  await get('conversation-form').events.submit({
    preventDefault() {}, currentTarget: get('conversation-form')
  });
  let resolveClose;
  let createCalls = 0;
  global.fetch = path => path === '/api/conversations/close'
    ? new Promise(resolve => { resolveClose = resolve; })
    : (createCalls++, Promise.resolve({ok: true, status: 200, json: async () => ({
        conversation_id: 'fresh-session', turn_index: 1,
        response: {answer: 'Reponse fraiche', abstained: false, citations: []}
      })}));
  const closing = get('conversation-new').events.click();
  get('conversation-question').value = 'Question fraiche';
  const freshTurn = get('conversation-form').events.submit({
    preventDefault() {}, currentTarget: get('conversation-form')
  });
  assert.equal(createCalls, 0, 'new turn sent before old close released quota');
  resolveClose({ok: true, status: 200, json: async () => ({closed: true})});
  await closing;
  await freshTurn;
  assert.equal(createCalls, 1, 'new turn was not sent after close');
  assert.equal(get('conversation-status').textContent, 'Réponse citée.',
               'old close overwrote a newer answer');
  const closingOther = get('conversation-new').events.click();
  get('token').value = 'bob-fixture';
  get('token').events.change();
  resolveClose({ok: true, status: 200, json: async () => ({closed: true})});
  await closingOther;
  assert.equal(get('conversation-status').textContent, 'Nouvelle conversation.',
               'old close overwrote new identity');
  assert.equal(get('conversation-cleanup-status').textContent, '',
               'old close status leaked across identity');
  get('token').value = 'alice-fixture';
  global.fetch = async () => ({ok: true, status: 200, json: async () => ({
    conversation_id: 'known-active-session', turn_index: 1,
    response: {answer: 'Reponse', abstained: false, citations: []}
  })});
  get('conversation-question').value = 'Premier tour';
  await get('conversation-form').events.submit({
    preventDefault() {}, currentTarget: get('conversation-form')
  });
  const activeClosures = [];
  let activeCreates = 0;
  global.fetch = (path, options) => {
    if (path === '/api/conversations/close') {
      activeClosures.push(JSON.parse(options.body).conversation_id);
      return Promise.resolve({ok: true, status: 200, json: async () => ({closed: true})});
    }
    activeCreates += 1;
    if (activeCreates === 1) return new Promise(resolve => { resolveFetch = resolve; });
    return Promise.resolve({ok: true, status: 200, json: async () => ({
      conversation_id: 'after-active', turn_index: 1,
      response: {answer: 'Reponse fraiche', abstained: false, citations: []}
    })});
  };
  get('conversation-question').value = 'Suivi';
  const activeTurn = get('conversation-form').events.submit({
    preventDefault() {}, currentTarget: get('conversation-form')
  });
  await get('conversation-new').events.click();
  assert.deepEqual(activeClosures, [], 'closed session while a turn was active');
  get('conversation-question').value = 'Après le suivi';
  const afterActive = get('conversation-form').events.submit({
    preventDefault() {}, currentTarget: get('conversation-form')
  });
  assert.equal(activeCreates, 1, 'sent a new question before the active session closed');
  resolveFetch({ok: true, status: 200, json: async () => ({
    conversation_id: 'known-active-session', turn_index: 2,
    response: {answer: 'Suivi prive', abstained: false, citations: []}
  })});
  await activeTurn;
  await afterActive;
  assert.deepEqual(activeClosures, ['known-active-session']);
  assert.equal(activeCreates, 2);
  assert.equal(get('conversation-messages').children.length, 1,
               'old in-flight turn redisplayed alongside new response');
  async function resetErrorChain(known) {
    await get('conversation-new').events.click();
    get('token').value = 'alice-fixture';
    if (known) {
      global.fetch = async () => ({ok: true, status: 200, json: async () => ({
        conversation_id: 'known-error-session', turn_index: 1,
        response: {answer: 'Reponse', abstained: false, citations: []}
      })});
      get('conversation-question').value = 'Tour initial';
      await get('conversation-form').events.submit({
        preventDefault() {}, currentTarget: get('conversation-form')
      });
    }
    let resolveOld, asks = 0;
    global.fetch = path => {
      if (path === '/api/conversations/close') return Promise.resolve({
        ok: true, status: 200, json: async () => ({closed: true})
      });
      asks += 1;
      if (asks === 1) return new Promise(resolve => { resolveOld = resolve; });
      throw new Error('a waiting request must not be sent after reset');
    };
    get('conversation-question').value = 'Ancien tour';
    const old = get('conversation-form').events.submit({
      preventDefault() {}, currentTarget: get('conversation-form')
    });
    await get('conversation-new').events.click();
    get('conversation-question').value = 'Tour en attente';
    const waiting = get('conversation-form').events.submit({
      preventDefault() {}, currentTarget: get('conversation-form')
    });
    await get('conversation-new').events.click();
    resolveOld({ok: false, status: 502, json: async () => ({error: 'generation_failed'})});
    await Promise.race([
      Promise.all([old, waiting]),
      new Promise((_, reject) => setTimeout(() => reject(new Error('reset deadlock')), 800))
    ]);
    assert.equal(get('conversation-form').querySelector().disabled, false,
                 'submit button stayed disabled after failed reset chain');
    assert.equal(asks, 1, 'a stale waiting turn was unexpectedly sent');
  }
  await resetErrorChain(false);
  await resetErrorChain(true);
  let detachedSignal;
  global.fetch = (path, options) => {
    detachedSignal = options.signal;
    return new Promise(resolve => { resolveFetch = resolve; });
  };
  get('token').value = 'alice-fixture';
  get('conversation-question').value = 'Ancien premier tour';
  const detached = get('conversation-form').events.submit({
    preventDefault() {}, currentTarget: get('conversation-form')
  });
  await get('conversation-new').events.click();
  assert.equal(detachedSignal.aborted, false, 'reset aborted before it could close the session');
  get('token').value = 'bob-fixture';
  get('token').events.change();
  assert.equal(detachedSignal.aborted, true, 'token change left retired request running');
  resolveFetch({ok: true, status: 200, json: async () => ({
    conversation_id: 'old-token-session', turn_index: 1,
    response: {answer: 'Reponse privee Alice', abstained: false, citations: []}
  })});
  await detached;
  assert.equal(get('conversation-messages').children.length, 0);
})().catch(error => { console.error(error); process.exitCode = 1; });
"""


class ConversationUiRaceTests(unittest.TestCase):
    def test_explicit_mode_switch_closes_prior_session_and_general_is_not_cited(self) -> None:
        self.assertIn('id="conversation-mode"', INDEX_HTML)
        script = r"""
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
    mode: body.mode, conversation_id: body.mode === 'general' ? 'general-id' : 'documents-id',
    turn_index: 1, response: {answer: 'bonjour', abstained: false, citations: []}
  })};
};
vm.runInThisContext(fs.readFileSync(0, 'utf8'));
const get = id => document.getElementById(id);
(async () => {
  get('token').value = 'alice-fixture';
  get('conversation-mode').value = 'documents';
  get('conversation-question').value = 'PRIVATE_DOC_QUESTION';
  await get('conversation-form').events.submit({preventDefault() {}, currentTarget: get('conversation-form')});
  assert.equal(calls[0].body.mode, 'documents');
  get('conversation-mode').value = 'general';
  await get('conversation-mode').events.change();
  assert.deepEqual(calls[1], {path: '/api/conversations/close', body: {conversation_id: 'documents-id'}});
  assert.equal(get('conversation-messages').children.length, 0);
  get('conversation-question').value = 'Bonjour';
  await get('conversation-form').events.submit({preventDefault() {}, currentTarget: get('conversation-form')});
  assert.equal(calls[2].body.mode, 'general');
  assert.equal(calls[2].body.conversation_id, null);
  assert.equal(calls[2].body.standalone_question, null);
  assert.equal(get('conversation-status').textContent, 'Réponse générale, sans sources.');
  assert.equal(get('conversation-messages').children.length, 1);
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
        run = subprocess.run(["node", "-e", script], input=APP_JS,
                             text=True, capture_output=True, timeout=10, check=False)
        self.assertEqual(run.returncode, 0, run.stderr)

    def test_in_flight_response_never_reappears_after_token_or_session_reset(self) -> None:
        run = subprocess.run(["node", "-e", _NODE_TEST], input=APP_JS,
                             text=True, capture_output=True, timeout=10, check=False)
        self.assertEqual(run.returncode, 0, run.stderr)
