import { test } from 'node:test';
import assert from 'node:assert/strict';
import { pollIntervalMs } from '../src/lightMode.ts';

test('light mode stretches UI polling', () => {
  assert.equal(pollIntervalMs(false, 5000), 5000);
  assert.equal(pollIntervalMs(true, 5000), 30000);
});
