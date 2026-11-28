import { test } from "node:test";
import assert from "node:assert/strict";
import { DESCRIPTOR_LENGTH, FACE_SIDE, centralFace, faceDescriptor, similarity } from "../src/faceTemplate.ts";

function pattern(seed, noise = 0) {
  const gray = new Float32Array(FACE_SIDE * FACE_SIDE);
  let state = 12345 + noise;
  for (let y = 0; y < FACE_SIDE; y++) for (let x = 0; x < FACE_SIDE; x++) {
    state = (state * 1103515245 + 12345) % 2147483648;
    gray[y * FACE_SIDE + x] = (Math.sin((x + seed) / 5) * Math.cos((y * seed) / 7) + 1) / 2 + (noise ? (state / 2147483648 - 0.5) * 0.02 : 0);
  }
  return gray;
}

test("descriptor has the fixed length and byte range", () => {
  const d = faceDescriptor(pattern(3));
  assert.equal(d.length, DESCRIPTOR_LENGTH);
  assert.ok(d.every(v => Number.isInteger(v) && v >= 0 && v <= 255));
  assert.throws(() => faceDescriptor(new Float32Array(10)));
});

test("the same pattern with slight noise is closer than a different pattern", () => {
  const base = faceDescriptor(pattern(3)), noisy = faceDescriptor(pattern(3, 7)), other = faceDescriptor(pattern(11));
  assert.ok(similarity(base, base) > 0.999);
  assert.ok(similarity(base, noisy) > similarity(base, other));
  assert.throws(() => similarity([1], [1, 2]));
});

test("central crop uses only the middle square of the frame", () => {
  const width = 160, height = 120, rgba = new Uint8ClampedArray(width * height * 4);
  for (let i = 0; i < width * height; i++) { const x = i % width; const v = x < 40 || x >= 120 ? 255 : 0; rgba[i * 4] = rgba[i * 4 + 1] = rgba[i * 4 + 2] = v; }
  const face = centralFace(rgba, width, height);
  assert.equal(face.length, FACE_SIDE * FACE_SIDE);
  assert.ok(face.every(v => v === 0)); // the white borders outside the central square never enter
  assert.throws(() => centralFace(new Uint8ClampedArray(4), 1, 1));
});
