import test from "node:test";
import assert from "node:assert/strict";
import { IDLE_SNAPSHOT, isOrbHash, parseOrbSnapshot, sameSnapshot } from "../src/orbWindow.ts";

test("only #orb is the floating orb window", () => {
  assert.equal(isOrbHash("#orb"), true);
  assert.equal(isOrbHash("#orb=1"), false);
  assert.equal(isOrbHash("#panel=notes"), false);
  assert.equal(isOrbHash(""), false);
});

test("a valid snapshot is accepted and clamped", () => {
  assert.deepEqual(parseOrbSnapshot({ mode: "think", energy: 3, effort: "hard", tools: 99, alertKey: 2, wakeBeat: true }),
    { mode: "think", energy: 1, effort: "hard", tools: 8, alertKey: 2, wakeBeat: true });
  assert.deepEqual(parseOrbSnapshot({ mode: "idle", energy: -1, effort: "bogus", tools: 0, alertKey: 0 }),
    { mode: "idle", energy: 0, effort: undefined, tools: 0, alertKey: 0, wakeBeat: false });
});

test("anything else is refused so the orb keeps its last state", () => {
  for (const bad of [null, undefined, "idle", 4, [], {}, { mode: "dance", energy: 0, tools: 0, alertKey: 0 },
    { mode: "idle", energy: Number.NaN, tools: 0, alertKey: 0 }, { mode: "idle", energy: 0, tools: "1", alertKey: 0 }]) {
    assert.equal(parseOrbSnapshot(bad), null);
  }
});

test("microphone jitter below one tenth does not count as a change", () => {
  const a = { ...IDLE_SNAPSHOT, mode: "listen", energy: 0.41 };
  assert.equal(sameSnapshot(a, { ...a, energy: 0.43 }), true);
  assert.equal(sameSnapshot(a, { ...a, energy: 0.6 }), false);
  assert.equal(sameSnapshot(a, { ...a, tools: 1 }), false);
});
