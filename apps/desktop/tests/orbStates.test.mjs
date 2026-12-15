import { test } from 'node:test';
import assert from 'node:assert/strict';
import { ORB_PARAMS, OrbParams, PARAM_NAMES, resolveOrbState } from '../src/orbStates.ts';

const base = { phase: 'idle', effort: 'normal', tools: 0, wakeAt: -Infinity, doneAt: -Infinity, errorAt: -Infinity, now: 10_000 };

test('every orb state has one value per parameter', () => {
  for (const row of Object.values(ORB_PARAMS)) assert.equal(row.length, PARAM_NAMES.length);
});

test('the phase picks the state, and a short beat wins over it', () => {
  assert.equal(resolveOrbState(base), 'idle');
  assert.equal(resolveOrbState({ ...base, phase: 'listening' }), 'listen');
  assert.equal(resolveOrbState({ ...base, phase: 'speaking' }), 'speak');
  assert.equal(resolveOrbState({ ...base, phase: 'thinking' }), 'normal');
  assert.equal(resolveOrbState({ ...base, phase: 'thinking', tools: 1 }), 'tool');
  assert.equal(resolveOrbState({ ...base, phase: 'listening', wakeAt: 9_800 }), 'wake');
  assert.equal(resolveOrbState({ ...base, doneAt: 9_500 }), 'success');
  assert.equal(resolveOrbState({ ...base, doneAt: 5_000 }), 'idle');
});

test('parameters ease toward the target without snapping', () => {
  const params = new OrbParams();
  const first = params.step('hard', 0.016).slice();
  const morph = PARAM_NAMES.indexOf('morph');
  assert.ok(first[morph] > ORB_PARAMS.idle[morph] && first[morph] < ORB_PARAMS.hard[morph]);
  for (let i = 0; i < 200; i += 1) params.step('hard', 0.1);
  assert.ok(Math.abs(params.get('morph') - ORB_PARAMS.hard[morph]) < 1e-3);
});
