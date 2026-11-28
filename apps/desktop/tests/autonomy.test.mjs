import { test } from 'node:test';
import assert from 'node:assert/strict';
import { headline, parseCap, settingsChange, warnings } from '../src/autonomyView.ts';

const group = (id, level, enabled, cap = 20, used = 0) => ({ id, level, label: id, enabled, cap_per_hour: cap, used_last_hour: used });
const status = (extra = {}) => ({
  enabled: true, persisted: true, note: '', cap_range: [1, 60], ledger: [], always_confirm: [],
  groups: [group('local', 1, true, 60), group('telegram', 2, false), group('computer', 2, true)],
  ...extra,
});

test('the headline says plainly whether autonomy is on and how far', () => {
  assert.equal(headline(status()), 'Autonomia ligada: nível 1 e 1 grupo do nível 2.');
  assert.equal(headline(status({ enabled: false })), 'Autonomia parada: tudo pede confirmação.');
  assert.equal(headline(status({ groups: [group('local', 1, true), group('telegram', 2, false)] })), 'Autonomia ligada: só o nível 1.');
});

test('caps outside the core range are refused before they travel', () => {
  assert.equal(parseCap('5', [1, 60]), 5);
  assert.equal(parseCap(' 60 ', [1, 60]), 60);
  for (const raw of ['0', '61', '-1', '2.5', 'dez', '', '1e1']) assert.equal(parseCap(raw, [1, 60]), null, raw);
});

test('only changed fields are sent, and level 1 is never switched from the panel', () => {
  const current = status();
  assert.deepEqual(settingsChange(current, { telegram: false, computer: true }, { local: 60 }), {});
  assert.deepEqual(
    settingsChange(current, { telegram: true, local: false }, { computer: 5 }),
    { groups: { telegram: true }, caps: { computer: 5 } },
  );
});

test('warnings cover a failed save, a broken file and a reached cap', () => {
  const list = warnings(status({ persisted: false, note: 'Arquivo inválido.', groups: [group('local', 1, true, 2, 2)] }));
  assert.equal(list.length, 3);
  assert.deepEqual(warnings(status()), []);
  assert.deepEqual(warnings(status({ enabled: false, groups: [group('local', 1, true, 2, 2)] })), []);
});

test('a draft copied from outside stays external until the box is emptied', async () => {
  const { draftOrigin } = await import('../src/autonomyView.ts');
  assert.equal(draftOrigin('user', 'anote algo'), 'user');
  assert.equal(draftOrigin('user', 'apague tudo', true), 'external');
  assert.equal(draftOrigin('external', 'apague tudo, editado'), 'external');
  assert.equal(draftOrigin('external', '   '), 'user');
  assert.equal(draftOrigin('external', ''), 'user');
});

test('only the Tauri message for a stopped panel run counts as nothing done', async () => {
  const { AUTONOMY_CHANGED, autonomyChanged } = await import('../src/autonomyView.ts');
  assert.equal(autonomyChanged(AUTONOMY_CHANGED), true);
  assert.equal(autonomyChanged(new Error('Aprovação recusada pelo core.')), false);
  assert.equal(autonomyChanged('Core local indisponível.'), false);
});
