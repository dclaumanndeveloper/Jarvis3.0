import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { validateRuntime } from '../../../scripts/check-node.mjs';

const versions = JSON.parse(readFileSync(new URL('../../../devtools/toolchain.json', import.meta.url), 'utf8'));
test('runtime contract accepts only pinned Node and npm', () => {
  assert.doesNotThrow(() => validateRuntime(versions.node, `npm/${versions.npm} node/v${versions.node}`));
  assert.throws(() => validateRuntime('22.0.0', `npm/${versions.npm}`));
  assert.throws(() => validateRuntime(versions.node, 'npm/10.0.0'));
  assert.throws(() => validateRuntime(versions.node, undefined));
});
