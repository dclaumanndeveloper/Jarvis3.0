import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import ts from 'typescript';
import { samplesToWav } from '../src/microphoneCapture.ts';
import { hasDoubleClap } from '../src/clapDetection.ts';

test('double clap detection rejects silence, one transient and sustained noise', () => {
  const samples = new Float32Array(48000);
  assert.equal(hasDoubleClap(samplesToWav(samples, 16000)), false);
  samples.fill(.8, 4000, 4320);
  assert.equal(hasDoubleClap(samplesToWav(samples, 16000)), false);
  samples.fill(.8, 10400, 10720);
  assert.equal(hasDoubleClap(samplesToWav(samples, 16000)), true);
  samples.fill(.8);
  assert.equal(hasDoubleClap(samplesToWav(samples, 16000)), false);
  assert.equal(hasDoubleClap(new ArrayBuffer(10)), false);
});
test('two strong transients over a quiet floor are claps; quieter ones are not', () => {
  const clap = level => { const s = new Float32Array(48000).fill(.001); s.fill(level, 4000, 4320); s.fill(level, 10400, 10720); return samplesToWav(s, 16000); };
  assert.equal(hasDoubleClap(clap(.12)), true);
  assert.equal(hasDoubleClap(clap(.035)), false);
});

function processor() {
  let Constructor; const messages = [];
  class Base { constructor() { this.port = { postMessage: message => messages.push(message) }; } }
  vm.runInNewContext(readFileSync(new URL('../public/wake-capture.js', import.meta.url), 'utf8'), {
    AudioWorkletProcessor: Base, Float32Array, sampleRate: 16000,
    registerProcessor: (_name, value) => { Constructor = value; },
  });
  return { Constructor, messages };
}
test('wake worklet has fixed 3-second rolling windows and explicit stop', () => {
  const { Constructor, messages } = processor();
  const value = new Constructor({ processorOptions: { seconds: 3 } });
  value.process([[Float32Array.from({ length: 64000 }, (_, i) => i)]]);
  assert.equal(messages.length, 2);
  assert.equal(messages[0].samples.length, 48000);
  assert.equal(messages[0].samples[0], 0);
  assert.equal(messages[1].samples[0], 16000);
  assert.equal(value.buffer.length, 48000);
  value.port.onmessage();
  assert.equal(value.process([[new Float32Array(16000)]]), false);
  assert.equal(messages.length, 2);
});
test('command window waits five seconds; invalid sizes rejected', () => {
  const { Constructor, messages } = processor();
  assert.throws(() => new Constructor({ processorOptions: { seconds: 300 } }));
  const value = new Constructor({ processorOptions: { seconds: 5 } });
  value.process([[new Float32Array(79999)]]); assert.equal(messages.length, 0);
  value.process([[new Float32Array(1)]]); assert.equal(messages[0].samples.length, 80000);
});
function captureSandbox(getUserMedia, Context) {
  const exports = {};
  const output = ts.transpileModule(readFileSync(new URL('../src/wakeCapture.ts', import.meta.url), 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  vm.runInNewContext(output, { exports, require: () => ({ samplesToWav }),
    navigator: { mediaDevices: { getUserMedia } }, AudioContext: Context,
    window: { location: { origin: 'http://localhost' } }, URL, Float32Array });
  return exports.captureWake;
}
test('cancel while permission is pending closes late stream without opening context', async () => {
  let release, stopped = 0, contexts = 0;
  const capture = captureSandbox(() => new Promise(resolve => { release = resolve; }), class { constructor() { contexts++; } });
  const controller = new AbortController();
  const pending = capture(3, controller.signal, () => assert.fail('late frame'), () => assert.fail('late error'));
  controller.abort(); release({ getTracks: () => [{ stop: () => stopped++ }] });
  await pending; assert.equal(stopped, 1); assert.equal(contexts, 0);
});
test('failed initialization releases microphone', async () => {
  let stopped = 0;
  const capture = captureSandbox(async () => ({ getTracks: () => [{ stop: () => stopped++ }] }), class { constructor() { throw Error('device'); } });
  await assert.rejects(capture(3, new AbortController().signal, () => {}, () => {}));
  assert.equal(stopped, 1);
});

test('clap mode requests an unprocessed microphone; speech keeps default settings', async () => {
  const requests = [];
  const capture = captureSandbox(async constraints => { requests.push(constraints); throw Error('stop'); }, class {});
  await assert.rejects(capture(3, new AbortController().signal, () => {}, () => {}, { clap: true }));
  await assert.rejects(capture(5, new AbortController().signal, () => {}, () => {}));
  assert.equal(requests[0].audio.noiseSuppression, false);
  assert.equal(requests[0].audio.echoCancellation, false);
  assert.equal(requests[0].audio.autoGainControl, false);
  assert.equal(requests[1].audio.noiseSuppression, undefined);
});
