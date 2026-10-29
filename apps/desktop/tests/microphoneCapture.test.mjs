import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { samplesToWav, captureMicrophone } from '../src/microphoneCapture.ts';

test('PCM encoder clamps samples and produces mono 16 bit WAV', () => {
  const view = new DataView(samplesToWav(new Float32Array([-2, 0, 2]), 16000));
  assert.equal(view.getUint16(22, true), 1);
  assert.equal(view.getUint32(24, true), 16000);
  assert.equal(view.getUint16(34, true), 16);
  assert.equal(view.getUint32(40, true), 6);
  assert.equal(view.getInt16(44, true), -32767);
  assert.equal(view.getInt16(48, true), 32767);
});

test('worklet retains final samples and stops accepting input', () => {
  const messages = []; let Processor;
  class Base { constructor() { this.port = { postMessage: value => messages.push(value) }; } }
  const sandbox = { AudioWorkletProcessor: Base, sampleRate: 10, registerProcessor: (_name, value) => { Processor = value; }, Float32Array };
  vm.runInNewContext(readFileSync(new URL('../public/meeting-capture.js', import.meta.url), 'utf8'), sandbox);
  const processor = new Processor();
  processor.process([[new Float32Array(320).fill(0.5)]]);
  processor.port.onmessage();
  assert.deepEqual(messages.filter(item => item.samples).map(item => item.samples.length), [300, 20]);
  assert.equal(messages.at(-1).stopped, true);
  assert.equal(processor.process([[new Float32Array(20)]]), false);
});

test('initialization failure immediately releases microphone tracks', async () => {
  let stopped = 0;
  const previousNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
  const previousContext = globalThis.AudioContext;
  Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { mediaDevices: { getUserMedia: async () => ({ getTracks: () => [{ stop: () => stopped++ }] }) } } });
  globalThis.AudioContext = class { constructor() { throw new Error('Device unavailable'); } };
  try {
    await assert.rejects(() => captureMicrophone(async () => {}, () => {}));
    assert.equal(stopped, 1);
  } finally {
    if (previousNavigator) Object.defineProperty(globalThis, 'navigator', previousNavigator);
    else delete globalThis.navigator;
    globalThis.AudioContext = previousContext;
  }
});

test('explicit stop flushes remaining audio, waits for persistence and releases device', async () => {
  let stopped = 0, closed = 0, persisted = 0;
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
  const originalContext = globalThis.AudioContext, originalNode = globalThis.AudioWorkletNode, originalWindow = globalThis.window;
  const track = { stop: () => stopped++ };
  Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { mediaDevices: { getUserMedia: async () => ({ getTracks: () => [track], getAudioTracks: () => [track] }) } } });
  globalThis.window = { location: { origin: 'http://localhost' } };
  const link = () => ({ connect() {}, disconnect() {} });
  globalThis.AudioContext = class {
    sampleRate = 16000; destination = {}; audioWorklet = { addModule: async () => {} };
    createMediaStreamSource() { return link(); }
    createGain() { return { ...link(), gain: { value: 1 } }; }
    async resume() {} async close() { closed++; }
  };
  globalThis.AudioWorkletNode = class {
    constructor() { this.port = { onmessage: null, postMessage: () => {
      this.port.onmessage({ data: { samples: new Float32Array(10) } });
      this.port.onmessage({ data: { stopped: true } });
    } }; }
    connect() {} disconnect() {}
  };
  try {
    const stop = await captureMicrophone(async audio => { assert.equal(audio.byteLength, 64); persisted++; }, error => { throw error; });
    await stop(); await stop();
    assert.equal(stopped, 1); assert.equal(closed, 1); assert.equal(persisted, 1);
  } finally {
    if (descriptor) Object.defineProperty(globalThis, 'navigator', descriptor); else delete globalThis.navigator;
    globalThis.AudioContext = originalContext; globalThis.AudioWorkletNode = originalNode; globalThis.window = originalWindow;
  }
});
