import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spokenWakeCommand } from '../src/wakeWord.ts';

test('speech becomes a command only after the spoken wake word', () => {
  assert.deepEqual(spokenWakeCommand('minhas tarefas'), { accepted: false, command: '' });
  assert.deepEqual(spokenWakeCommand('Jarvis minhas tarefas'), { accepted: true, command: 'minhas tarefas' });
  assert.deepEqual(spokenWakeCommand('ei Jarvis, crie uma nota'), { accepted: true, command: 'crie uma nota' });
  assert.equal(spokenWakeCommand('Jarvis').accepted, false);
});
