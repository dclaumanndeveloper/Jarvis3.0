import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createPushToTalkGate } from '../src/globalPushToTalk.ts';

function gate() {
  const calls = [];
  return { calls, gate: createPushToTalkGate(() => calls.push('press'), () => calls.push('release')) };
}

test('a press starts once and a release stops once', () => {
  const { calls, gate: g } = gate();
  g.handle('down'); g.handle('up');
  assert.deepEqual(calls, ['press', 'release']);
  assert.equal(g.held, false);
});

test('key repeat while held never restarts the recording', () => {
  const { calls, gate: g } = gate();
  for (let i = 0; i < 5; i++) g.handle('down');
  g.handle('up'); g.handle('up');
  assert.deepEqual(calls, ['press', 'release']);
});

test('a release without a press and unknown payloads are ignored', () => {
  const { calls, gate: g } = gate();
  g.handle('up'); g.handle('sideways'); g.handle(undefined); g.handle(42); g.handle({ phase: 'down' });
  assert.deepEqual(calls, []);
  assert.equal(g.held, false);
});

test('switching the shortcut off while F8 is down still stops the recording, once', () => {
  const { calls, gate: g } = gate();
  g.handle('down'); g.release(); g.release(); g.handle('up');
  assert.deepEqual(calls, ['press', 'release']);
  g.handle('down'); g.handle('up');
  assert.deepEqual(calls, ['press', 'release', 'press', 'release']);
});
