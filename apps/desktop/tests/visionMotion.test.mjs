import { test } from "node:test";
import assert from "node:assert/strict";
import { ContinuousVision, GRID_HEIGHT, GRID_WIDTH, detectGesture, motion, toGray } from "../src/visionMotion.ts";

function fakeTimers() {
  let now = 0, next = 1; const jobs = new Map();
  return {
    now: () => now,
    every: (fn, ms) => { const id = next++; jobs.set(id, { fn, ms, at: now + ms, repeat: true }); return id; },
    after: (fn, ms) => { const id = next++; jobs.set(id, { fn, ms, at: now + ms, repeat: false }); return id; },
    clear: id => { jobs.delete(id); },
    advance(ms) {
      const end = now + ms;
      for (;;) {
        const due = [...jobs.entries()].filter(([, job]) => job.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
        if (!due) break;
        const [id, job] = due; now = job.at;
        if (job.repeat) job.at += job.ms; else jobs.delete(id);
        job.fn();
      }
      now = end;
    },
    pending: () => jobs.size,
  };
}
function stream(audio = false) {
  const stopped = [], listeners = {};
  const tracks = [{ stop: () => stopped.push(0), addEventListener: (name, fn) => { listeners[name] = fn; } }];
  return { stopped, listeners, value: { getTracks: () => tracks, getAudioTracks: () => audio ? tracks : [] } };
}
function frame(x) {
  const rgba = new Uint8ClampedArray(GRID_WIDTH * GRID_HEIGHT * 4);
  for (let y = 8; y < 16; y++) for (let dx = 0; dx < 4; dx++) { const i = (y * GRID_WIDTH + Math.min(GRID_WIDTH - 1, x + dx)) * 4; rgba[i] = rgba[i + 1] = rgba[i + 2] = 255; }
  return { rgba, width: GRID_WIDTH, height: GRID_HEIGHT };
}

test("gray conversion and motion score with centroid", () => {
  const a = toGray(frame(2).rgba, GRID_WIDTH, GRID_HEIGHT), b = toGray(frame(20).rgba, GRID_WIDTH, GRID_HEIGHT);
  assert.equal(motion(a, a, GRID_WIDTH, GRID_HEIGHT).score, 0);
  const moved = motion(a, b, GRID_WIDTH, GRID_HEIGHT);
  assert.ok(moved.score > 0 && moved.cx > 0 && moved.cx < 1);
  assert.throws(() => toGray([1, 2, 3], 1, 1));
});

test("heuristic gestures: wave, swipes and nothing for noise", () => {
  const wave = [0.2, 0.5, 0.2, 0.5, 0.2, 0.5].map(cx => ({ cx, cy: 0.5 }));
  assert.equal(detectGesture(wave), "wave");
  assert.equal(detectGesture([0.1, 0.25, 0.4, 0.6].map(cx => ({ cx, cy: 0.5 }))), "swipe_right");
  assert.equal(detectGesture([0.8, 0.6, 0.4, 0.3].map(cx => ({ cx, cy: 0.5 }))), "swipe_left");
  assert.equal(detectGesture([0.8, 0.6, 0.4, 0.3].map(cy => ({ cx: 0.5, cy }))), "swipe_up");
  assert.equal(detectGesture([0.5, 0.51, 0.49, 0.5].map(cx => ({ cx, cy: 0.5 }))), null);
  assert.equal(detectGesture([{ cx: null, cy: null }, { cx: 0.1, cy: 0.1 }]), null);
});

test("session is time-boxed: the limit stops it, releases tracks and clears every timer", async () => {
  const timers = fakeTimers(), s = stream(), states = [];
  let x = 0;
  const vision = new ContinuousVision(async () => s.value, () => frame((x += 3) % 28), () => {}, state => states.push(state), timers);
  await vision.start("motion", 1);
  assert.equal(vision.state.active, true);
  timers.advance(59_000);
  assert.ok(vision.state.samples > 50);
  timers.advance(1_000);
  assert.equal(vision.state.active, false); assert.equal(vision.state.reason, "time_limit");
  assert.deepEqual(s.stopped, [0]); assert.equal(timers.pending(), 0);
});

test("stop is immediate and nothing samples afterwards", async () => {
  const timers = fakeTimers(), s = stream(); let samples = 0;
  const vision = new ContinuousVision(async () => s.value, () => { samples++; return frame(0); }, () => {}, () => {}, timers);
  await vision.start("gestures", 2);
  timers.advance(1_000);
  const before = samples;
  vision.stop("user"); vision.stop("user");
  timers.advance(10_000);
  assert.equal(samples, before); assert.deepEqual(s.stopped, [0]); assert.equal(vision.state.reason, "user");
});

test("stopping while permission is pending releases the late stream without sampling", async () => {
  const timers = fakeTimers(), s = stream(); let resolve, samples = 0;
  const vision = new ContinuousVision(() => new Promise(done => { resolve = done; }), () => { samples++; return frame(0); }, () => {}, () => {}, timers);
  const started = vision.start("motion", 1);
  vision.stop("user"); resolve(s.value); await started;
  timers.advance(5_000);
  assert.equal(samples, 0); assert.deepEqual(s.stopped, [0]); assert.equal(vision.state.active, false);
});

test("limits, audio and an ended track are refused or stop the session", async () => {
  const timers = fakeTimers();
  const vision = new ContinuousVision(async () => stream().value, () => frame(0), () => {}, () => {}, timers);
  await assert.rejects(vision.start("motion", 11), /1 a 10 minutos/);
  await assert.rejects(vision.start("motion", 0));
  const noisy = stream(true);
  const withAudio = new ContinuousVision(async () => noisy.value, () => frame(0), () => {}, () => {}, timers);
  await assert.rejects(withAudio.start("motion", 1), /áudio/); assert.deepEqual(noisy.stopped, [0]);
  const s = stream();
  const ended = new ContinuousVision(async () => s.value, () => frame(0), () => {}, () => {}, timers);
  await ended.start("motion", 1); s.listeners.ended();
  assert.equal(ended.state.reason, "track_ended"); assert.deepEqual(s.stopped, [0]);
});

test("a gesture event is emitted from a waving block, and a sampler error stops the session", async () => {
  const timers = fakeTimers(), s = stream(), events = [];
  // A hand sweeping left and right: the changed cells follow it between consecutive samples.
  const positions = [2, 6, 10, 14, 18, 14, 10, 6, 2, 6, 10, 14, 18, 14, 10];
  let index = 0;
  const vision = new ContinuousVision(async () => s.value, () => frame(positions[Math.min(index++, positions.length - 1)]), event => events.push(event), () => {}, timers);
  await vision.start("gestures", 1);
  timers.advance(200 * positions.length);
  assert.ok(events.some(event => event.kind === "gesture" && event.gesture === "wave"));
  const broken = new ContinuousVision(async () => stream().value, () => { throw new Error("canvas"); }, () => {}, () => {}, timers);
  await broken.start("motion", 1); timers.advance(1_000);
  assert.equal(broken.state.reason, "error");
});
