import { test } from 'node:test';
import assert from 'node:assert/strict';
import { layoutGraph } from '../src/memoryGraphLayout.ts';

const node = (id, group, degree = 0) => ({ id, source: 'note', title: id, degree, group });
const sample = () => ({
  nodes: [node('a', 0, 2), node('b', 0, 1), node('c', 0, 1), node('d', 1), node('e', 2)],
  edges: [{ a: 'a', b: 'b', score: 2, terms: ['x'] }, { a: 'a', b: 'c', score: 1, terms: ['y'] }],
});

test('the layout is deterministic: the same graph always gives the same picture', () => {
  const { nodes, edges } = sample();
  assert.deepEqual(layoutGraph(nodes, edges, 640, 420), layoutGraph(nodes, edges, 640, 420));
});

test('every node gets a finite position inside the box, and no two nodes sit on top of each other', () => {
  const { nodes, edges } = sample();
  const where = layoutGraph(nodes, edges, 640, 420);
  assert.equal(Object.keys(where).length, nodes.length);
  for (const point of Object.values(where)) {
    assert.ok(Number.isFinite(point.x) && Number.isFinite(point.y));
    assert.ok(point.x >= 0 && point.x <= 640 && point.y >= 0 && point.y <= 420);
  }
  const list = Object.values(where);
  for (let i = 0; i < list.length; i++) for (let j = i + 1; j < list.length; j++) assert.ok(Math.hypot(list[i].x - list[j].x, list[i].y - list[j].y) > 3);
});

test('linked nodes end up closer than unlinked ones', () => {
  const { nodes, edges } = sample();
  const where = layoutGraph(nodes, edges, 640, 420);
  const distance = (p, q) => Math.hypot(where[p].x - where[q].x, where[p].y - where[q].y);
  assert.ok((distance('a', 'b') + distance('a', 'c')) / 2 < (distance('a', 'd') + distance('a', 'e') + distance('b', 'e')) / 3);
});

test('empty, single-node and unknown-edge inputs are safe', () => {
  assert.deepEqual(layoutGraph([], [], 100, 100), {});
  const one = layoutGraph([node('a', 0)], [], 200, 100);
  assert.ok(Number.isFinite(one.a.x) && Number.isFinite(one.a.y));
  assert.doesNotThrow(() => layoutGraph([node('a', 0)], [{ a: 'a', b: 'zzz', score: 1, terms: [] }], 200, 100));
});

test('a hundred nodes lay out quickly', () => {
  const nodes = Array.from({ length: 100 }, (_, i) => node(`n${i}`, i % 7));
  const edges = Array.from({ length: 150 }, (_, i) => ({ a: `n${i % 100}`, b: `n${(i * 7 + 3) % 100}`, score: 1, terms: [] })).filter(edge => edge.a !== edge.b);
  const started = Date.now();
  layoutGraph(nodes, edges, 640, 420);
  assert.ok(Date.now() - started < 3000);
});
