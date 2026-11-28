import { test } from 'node:test';
import assert from 'node:assert/strict';
import { openSystemAudio, captureMicrophone } from '../src/microphoneCapture.ts';

const track = (kind, log) => ({ kind, stop: () => log.push(kind), onended: null });
const stream = (tracks) => ({
  getTracks: () => tracks, getAudioTracks: () => tracks.filter(item => item.kind === 'audio'), getVideoTracks: () => tracks.filter(item => item.kind === 'video'),
});

test('system audio asks the screen-share picker for loopback audio and drops the image at once', async () => {
  const stopped = []; let asked;
  const result = await openSystemAudio({ getUserMedia: async () => { throw new Error('not used'); }, getDisplayMedia: async options => { asked = options; return stream([track('video', stopped), track('audio', stopped)]); } });
  assert.equal(asked.systemAudio, 'include');
  assert.equal(asked.audio.echoCancellation, false);
  assert.deepEqual(stopped, ['video'], 'the video track is stopped and never read');
  assert.equal(result.getAudioTracks().length, 1);
});

test('without shared audio everything is released and the user is told how to share it', async () => {
  const stopped = [];
  await assert.rejects(() => openSystemAudio({ getUserMedia: async () => null, getDisplayMedia: async () => stream([track('video', stopped)]) }), /compartilhar o áudio do sistema/);
  assert.deepEqual(stopped, ['video', 'video']);
  await assert.rejects(() => openSystemAudio({ getUserMedia: async () => null }), /não oferece/);
});

function install(media) {
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
  const saved = { context: globalThis.AudioContext, node: globalThis.AudioWorkletNode, window: globalThis.window };
  const connected = []; let closed = 0;
  Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { mediaDevices: media } });
  globalThis.window = { location: { origin: 'http://localhost' } };
  globalThis.AudioContext = class {
    sampleRate = 16000; destination = {}; audioWorklet = { addModule: async () => {} };
    createMediaStreamSource(source) { return { connect: target => connected.push([source, target]), disconnect() {} }; }
    createGain() { return { connect() {}, disconnect() {}, gain: { value: 1 } }; }
    async resume() {} async close() { closed++; }
  };
  globalThis.AudioWorkletNode = class {
    constructor() { this.port = { onmessage: null, postMessage: () => this.port.onmessage({ data: { stopped: true } }) }; }
    connect() {} disconnect() {}
  };
  const restore = () => {
    if (descriptor) Object.defineProperty(globalThis, 'navigator', descriptor); else delete globalThis.navigator;
    globalThis.AudioContext = saved.context; globalThis.AudioWorkletNode = saved.node; globalThis.window = saved.window;
  };
  return { connected, closed: () => closed, restore };
}

test('both sources are mixed into the same capture node and all tracks are released on stop', async () => {
  const stopped = [], errors = [];
  const mic = stream([track('audio', stopped)]), system = stream([track('video', stopped), track('audio', stopped)]);
  const fake = install({ getUserMedia: async () => mic, getDisplayMedia: async () => system });
  try {
    const stop = await captureMicrophone(async () => {}, error => errors.push(error.message), 'both');
    assert.equal(fake.connected.length, 2);
    assert.equal(fake.connected[0][1], fake.connected[1][1], 'one worklet receives both');
    system.getAudioTracks()[0].onended();
    assert.match(errors[0], /áudio do sistema encerrado/);
    mic.getAudioTracks()[0].onended();
    assert.match(errors[1], /Microfone/);
    await stop();
    assert.deepEqual([...new Set(stopped)].sort(), ['audio', 'video']); assert.equal(stopped.filter(kind => kind === 'audio').length, 2);
    assert.equal(fake.closed(), 1);
  } finally { fake.restore(); }
});

test('if the screen share is refused the microphone already opened is released', async () => {
  const stopped = [];
  const fake = install({ getUserMedia: async () => stream([track('audio', stopped)]), getDisplayMedia: async () => { throw new Error('NotAllowedError'); } });
  try {
    await assert.rejects(() => captureMicrophone(async () => {}, () => {}, 'both'), /NotAllowedError/);
    assert.deepEqual(stopped, ['audio']);
  } finally { fake.restore(); }
});

test('system only never opens the microphone', async () => {
  let microphone = 0;
  const fake = install({ getUserMedia: async () => { microphone++; }, getDisplayMedia: async () => stream([track('audio', [])]) });
  try {
    const stop = await captureMicrophone(async () => {}, () => {}, 'system');
    assert.equal(microphone, 0);
    await stop();
  } finally { fake.restore(); }
});
