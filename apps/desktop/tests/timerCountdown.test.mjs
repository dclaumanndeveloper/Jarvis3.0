import { test } from 'node:test';
import assert from 'node:assert/strict';
import { activeTimers, beep, finished, formatRemaining } from '../src/timerCountdown.ts';

const NOW = Date.parse('2030-01-01T12:00:00Z');
const item = (id, message, due, status = 'scheduled') => ({ id, status, due_iso: new Date(due).toISOString(), spec: { message } });

test('only scheduled timers within a day are counted down, soonest first', () => {
  const items = [
    item('b', 'Temporizador de 10 minutos', NOW + 600_000),
    item('a', 'Temporizador de 1 minuto', NOW + 59_500),
    item('c', 'Reunião com Ana', NOW + 60_000),
    item('d', 'Temporizador de 5 minutos', NOW + 300_000, 'cancelled'),
    item('e', 'Temporizador de 2 horas', NOW + 2 * 86_400_000),
  ];
  assert.deepEqual(activeTimers(items, NOW).map(t => [t.id, t.remaining]), [['a', 59_500], ['b', 600_000]]);
  assert.equal(formatRemaining(59_500), '01:00');
  assert.equal(formatRemaining(3_725_000), '1:02:05');
  assert.equal(formatRemaining(0), '00:00');
});

test('a timer is announced once when it ends, never when cancelled', () => {
  const seen = new Map(), announced = new Set();
  const running = [item('a', 'Temporizador de 1 minuto', NOW + 1000), item('b', 'Temporizador de 2 minutos', NOW + 5000)];
  activeTimers(running, NOW).forEach(t => seen.set(t.id, t));
  assert.deepEqual(finished(seen, running, NOW, announced), []);
  const later = [item('a', 'Temporizador de 1 minuto', NOW + 1000, 'completed'), item('b', 'Temporizador de 2 minutos', NOW + 5000, 'cancelled')];
  assert.deepEqual(finished(seen, later, NOW + 2000, announced).map(t => t.id), ['a']);
  assert.deepEqual(finished(seen, later, NOW + 9000, announced), []);
  assert.equal(seen.size, 0);
});

test('the beep is made on the spot and fails quietly without audio', () => {
  assert.equal(beep(undefined), false);
  const started = [];
  class FakeContext {
    currentTime = 0; destination = {};
    createOscillator() { return { frequency: {}, connect() {}, start: at => started.push(at), stop() {} }; }
    createGain() { return { gain: {}, connect() {} }; }
    async close() {}
  }
  assert.equal(beep(FakeContext), true);
  assert.deepEqual(started, [0, 0.35, 0.7]);
});
