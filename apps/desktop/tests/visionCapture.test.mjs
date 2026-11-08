import { test } from "node:test";
import assert from "node:assert/strict";
import { imageDimensions, imageFilePng, withVisualStream } from "../src/visionCapture.ts";

function streamFixture(audio = false, throwing = false) {
  const stopped = [];
  const tracks = [0, 1].map(id => ({ stop: () => { stopped.push(id); if (id === 0 && throwing) throw Error("stop failed"); } }));
  return { stream: { getTracks: () => tracks, getAudioTracks: () => audio ? [tracks[0]] : [] }, stopped };
}

test("single frame releases every track before returning the PNG", async () => {
  const { stream, stopped } = streamFixture();
  const result = await withVisualStream(async () => stream, async () => "png", new AbortController().signal);
  assert.equal(result, "png"); assert.deepEqual(stopped, [0, 1]);
});
test("sample failure releases tracks and never opens another source", async () => {
  const { stream, stopped } = streamFixture(); let opens = 0;
  await assert.rejects(withVisualStream(async () => { opens++; return stream; }, async () => { throw Error("sample failed"); }, new AbortController().signal), /sample failed/);
  assert.equal(opens, 1); assert.deepEqual(stopped, [0, 1]);
});
test("pending permission resolved after cancellation closes tracks without sampling", async () => {
  const { stream, stopped } = streamFixture(); const controller = new AbortController(); let resolve, samples = 0;
  const result = withVisualStream(() => new Promise(done => { resolve = done; }), async () => { samples++; return "png"; }, controller.signal);
  controller.abort(); resolve(stream); await assert.rejects(result);
  assert.equal(samples, 0); assert.deepEqual(stopped, [0, 1]);
});
test("permission rejection never invokes the sampler", async () => {
  let samples = 0;
  await assert.rejects(withVisualStream(async () => { throw Error("denied"); }, async () => { samples++; return "png"; }, new AbortController().signal), /denied/);
  assert.equal(samples, 0);
});
test("unexpected audio is refused and every track is released", async () => {
  const { stream, stopped } = streamFixture(true); let samples = 0;
  await assert.rejects(withVisualStream(async () => stream, async () => { samples++; return "png"; }, new AbortController().signal), /áudio/);
  assert.equal(samples, 0); assert.deepEqual(stopped, [0, 1]);
});
test("one failing track cannot prevent releasing the remaining tracks", async () => {
  const { stream, stopped } = streamFixture(false, true);
  await withVisualStream(async () => stream, async () => "png", new AbortController().signal);
  assert.deepEqual(stopped, [0, 1]);
});
test("PNG and JPEG dimensions are inspected before image decoding", () => {
  const png = new Uint8Array(24); png.set([137, 80, 78, 71, 13, 10, 26, 10]); png.set([73, 72, 68, 82], 12);
  const view = new DataView(png.buffer); view.setUint32(16, 800); view.setUint32(20, 600);
  assert.deepEqual(imageDimensions(png, "image/png"), [800, 600]);
  assert.deepEqual(imageDimensions(new Uint8Array([255, 216, 255, 192, 0, 8, 8, 0, 10, 0, 20, 1]), "image/jpeg"), [20, 10]);
  assert.throws(() => imageDimensions(new Uint8Array([255, 216, 255, 192, 255]), "image/jpeg"));
});
test("unsupported and oversized files are refused before decoding", async () => {
  const signal = new AbortController().signal;
  await assert.rejects(imageFilePng({ type: "image/svg+xml", size: 10 }, signal), /PNG\/JPEG/);
  await assert.rejects(imageFilePng({ type: "image/png", size: 11 * 1024 * 1024 }, signal), /10 MiB/);
});
