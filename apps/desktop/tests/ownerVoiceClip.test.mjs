import { test } from "node:test";
import assert from "node:assert/strict";
import { CLIP_SECONDS, MAX_CLIP_BYTES, MIN_CLIP_SECONDS, PHRASES, RATE, explainMicrophone, joinChunks, trimClip, wavBytes } from "../src/ownerVoiceClip.ts";

test("three fixed neutral phrases, short enough to read in the clip", () => {
  assert.equal(PHRASES.length, 3);
  assert.equal(new Set(PHRASES).size, 3);
  for (const phrase of PHRASES) assert.ok(phrase.length < 80 && !/[<>{}]/.test(phrase));
});

test("chunks are joined in order and a clip is trimmed to the limit", () => {
  assert.deepEqual([...joinChunks([Float32Array.of(1, 2), Float32Array.of(3)])], [1, 2, 3]);
  const long = new Float32Array(RATE * (CLIP_SECONDS + 4));
  assert.equal(trimClip(long).length, RATE * CLIP_SECONDS);
  const exact = new Float32Array(RATE * MIN_CLIP_SECONDS);
  assert.equal(trimClip(exact).length, exact.length);
});

test("a clip shorter than the minimum is refused with a friendly message", () => {
  assert.throws(() => trimClip(new Float32Array(RATE * (MIN_CLIP_SECONDS - 1))), /curta demais/);
  assert.throws(() => trimClip(new Float32Array(0)), /curta demais/);
});

test("WAV bytes are plain numbers and bounded by the worker limit", () => {
  const bytes = wavBytes(Uint8Array.of(82, 73, 70, 70).buffer);
  assert.deepEqual(bytes, [82, 73, 70, 70]);
  assert.throws(() => wavBytes(new ArrayBuffer(MAX_CLIP_BYTES + 1)), /grande demais/);
  // Six seconds of 16 kHz PCM16 is far below the limit.
  assert.ok(44 + CLIP_SECONDS * RATE * 2 < MAX_CLIP_BYTES);
});

test("microphone errors are explained without device details", () => {
  assert.match(explainMicrophone(new DOMException("x", "NotAllowedError")), /negado/);
  assert.match(explainMicrophone(new DOMException("x", "NotFoundError")), /Nenhum microfone/);
  assert.match(explainMicrophone(new DOMException("x", "NotReadableError")), /em uso/);
  assert.equal(explainMicrophone(new Error("x".repeat(500))).length, 300);
});
