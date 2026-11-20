import { test } from 'node:test';
import assert from 'node:assert/strict';
import { analyze, measure, toDb, wavToSamples, FLOOR_DB } from '../src/micCalibration.ts';

const RATE = 16000;
const seconds = 3;
// Deterministic pseudo-random noise (no Math.random): the same signal every run.
function noise(level, length = RATE * seconds) {
  let state = 12345;
  const out = new Float32Array(length);
  for (let i = 0; i < length; i++) { state = (state * 1664525 + 1013904223) >>> 0; out[i] = ((state / 2 ** 32) * 2 - 1) * level * Math.sqrt(3); }
  return out;
}
function tone(rmsLevel, length = RATE * seconds, hz = 220) {
  const out = new Float32Array(length);
  for (let i = 0; i < length; i++) out[i] = Math.sin((2 * Math.PI * hz * i) / RATE) * rmsLevel * Math.SQRT2;
  return out;
}
const db = value => 20 * Math.log10(value);
function wav(samples) {
  const buffer = new ArrayBuffer(44 + samples.length * 2), view = new DataView(buffer);
  const write = (offset, text) => [...text].forEach((c, i) => view.setUint8(offset + i, c.charCodeAt(0)));
  write(0, 'RIFF'); view.setUint32(4, 36 + samples.length * 2, true); write(8, 'WAVEfmt '); view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); view.setUint16(22, 1, true); view.setUint32(24, RATE, true); view.setUint32(28, RATE * 2, true);
  view.setUint16(32, 2, true); view.setUint16(34, 16, true); write(36, 'data'); view.setUint32(40, samples.length * 2, true);
  samples.forEach((v, i) => view.setInt16(44 + i * 2, Math.max(-1, Math.min(1, v)) * 32767, true));
  return buffer;
}

test('rms, peak and decibels of known signals', () => {
  const m = measure(tone(0.1));
  assert.ok(Math.abs(m.rms - 0.1) < 0.002, String(m.rms));
  assert.ok(Math.abs(m.rmsDb - db(0.1)) < 0.3);
  assert.ok(Math.abs(m.peak - 0.1 * Math.SQRT2) < 0.002);
  assert.equal(m.clipped, 0);
  assert.ok(Math.abs(m.seconds - seconds) < 1e-9);
  assert.equal(toDb(0), FLOOR_DB);
  assert.equal(toDb(-1), FLOOR_DB);
  assert.equal(measure(new Float32Array(RATE)).rmsDb, FLOOR_DB);
});

test('empty or invalid input is refused', () => {
  assert.throws(() => measure(new Float32Array(0)), /Nenhum áudio/);
  assert.throws(() => measure(new Float32Array(10), 0), /Nenhum áudio/);
});

test('wav round trip, and anything that is not 16-bit mono PCM is refused', () => {
  const samples = tone(0.2, 4000);
  const back = wavToSamples(wav(samples));
  assert.equal(back.length, samples.length);
  assert.ok(Math.abs(back[100] - samples[100]) < 1e-3);
  assert.throws(() => wavToSamples(new ArrayBuffer(10)), /Formato/);
  const bad = new Uint8Array(wav(samples)); bad[0] = 0x58;
  assert.throws(() => wavToSamples(bad.buffer), /Formato/);
  const stereo = wav(samples); new DataView(stereo).setUint16(22, 2, true);
  assert.throws(() => wavToSamples(stereo), /Formato/);
});

test('digital silence is reported as no signal and nothing else', () => {
  const result = analyze(measure(new Float32Array(RATE * 3)), measure(new Float32Array(RATE * 3)));
  assert.equal(result.tone, 'bad');
  assert.match(result.headline, /Nenhum sinal/);
  assert.equal(result.snrDb, null);
  assert.equal(result.findings.length, 1);
});

test('a quiet room and a good voice give a good verdict with a good signal-to-noise ratio', () => {
  const result = analyze(measure(noise(0.0005)), measure(tone(0.08)));
  assert.equal(result.tone, 'ok', result.findings.join(' | '));
  assert.equal(result.ambient, 'silencioso');
  assert.equal(result.speech, 'adequada');
  assert.ok(result.snrDb > 25, String(result.snrDb));
  assert.equal(result.snr, 'ótima');
});

test('a noisy room is a warning and a very noisy one is a problem', () => {
  const noisy = analyze(measure(noise(0.02)), measure(tone(0.1)));
  assert.equal(noisy.ambient, 'ruidoso');
  assert.notEqual(noisy.tone, 'ok');
  const loud = analyze(measure(noise(0.08)), measure(tone(0.1)));
  assert.equal(loud.ambient, 'muito ruidoso');
  assert.equal(loud.tone, 'bad');
});

test('a voice that is too low, low, or high is described and never "fixed"', () => {
  const quiet = noise(0.0003);
  assert.equal(analyze(measure(quiet), measure(tone(0.004))).speech, 'muito baixa');
  assert.equal(analyze(measure(quiet), measure(tone(0.004))).tone, 'bad');
  assert.equal(analyze(measure(quiet), measure(tone(0.02))).speech, 'baixa');
  assert.equal(analyze(measure(quiet), measure(tone(0.02))).tone, 'warn');
  assert.equal(analyze(measure(quiet), measure(tone(0.3))).speech, 'alta');
});

test('clipping in the voice is a problem even when the level looks fine', () => {
  const voice = tone(0.08);
  for (let i = 0; i < voice.length; i += 40) voice[i] = 1; // 2.5% of the samples at full scale
  const result = analyze(measure(noise(0.0005)), measure(voice));
  assert.equal(result.tone, 'bad');
  assert.ok(result.findings.some(text => /clipping/.test(text)));
  const ambientClipped = noise(0.0005); for (let i = 0; i < ambientClipped.length; i += 20) ambientClipped[i] = -1;
  assert.ok(analyze(measure(ambientClipped), null).findings.some(text => /máximo do sinal/.test(text)));
});

test('a voice barely above the noise has a bad signal-to-noise ratio', () => {
  const result = analyze(measure(noise(0.02)), measure(tone(0.03)));
  assert.equal(result.snr, 'ruim');
  assert.ok(result.snrDb < 8);
  assert.equal(result.tone, 'bad');
});

test('ambient only is allowed and says nothing about the voice', () => {
  const result = analyze(measure(noise(0.0005)), null);
  assert.equal(result.speech, null);
  assert.equal(result.snrDb, null);
  assert.equal(result.tone, 'ok');
});

test('captures shorter than a second are refused', () => {
  assert.throws(() => analyze(measure(noise(0.001, 4000)), null), /curta demais/);
  assert.throws(() => analyze(measure(noise(0.001)), measure(tone(0.05, 4000))), /curta demais/);
});

test('the analysis is deterministic', () => {
  const a = analyze(measure(noise(0.003)), measure(tone(0.06)));
  const b = analyze(measure(noise(0.003)), measure(tone(0.06)));
  assert.deepEqual(a, b);
});
