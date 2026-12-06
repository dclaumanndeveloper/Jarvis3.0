import { test } from 'node:test';
import assert from 'node:assert/strict';
import { highlightOf, sourceLabel, clip } from '../src/stageHighlight.ts';

test('the first figure of a reply becomes the highlight and the rest stays as caption', () => {
  assert.deepEqual(highlightOf('O dólar está em R$ 4,01 hoje.'), { value: 'R$ 4,01', rest: 'O dólar está em hoje.' });
  assert.equal(highlightOf('Você tem 3 tarefas abertas.').value, '3 tarefas');
  assert.equal(highlightOf('Reunião às 15h com o time.').value, '15h');
  assert.equal(highlightOf('Bateria em 82% agora').value, '82%');
});

test('replies without a figure and look-alike words have no highlight', () => {
  assert.equal(highlightOf('Nenhuma tarefa pendente.'), null);
  assert.equal(highlightOf('Pode falar, estou ouvindo.'), null);
  assert.equal(highlightOf('Código 12abc não é um valor'), null);
});

test('source labels and clipping', () => {
  assert.equal(sourceLabel('cloud_ai'), 'IA cloud · envio revisado');
  assert.equal(sourceLabel('deterministic'), 'Resposta local');
  assert.equal(sourceLabel(undefined), 'Resposta local');
  assert.equal(clip('abcdef', 4), 'abc…');
  assert.equal(clip('abc', 4), 'abc');
});
