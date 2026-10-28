import { test } from 'node:test';
import assert from 'node:assert/strict';
import { wavChunks } from '../src/meetingAudio.ts';

function wav(seconds) {
  const buffer = new ArrayBuffer(44 + seconds * 16000 * 2);
  const view = new DataView(buffer);
  const write = (offset, text) => [...text].forEach((c, i) => view.setUint8(offset + i, c.charCodeAt(0)));
  write(0, 'RIFF'); write(8, 'WAVE'); write(12, 'fmt '); view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); view.setUint16(22, 1, true); view.setUint32(24, 16000, true);
  view.setUint16(32, 2, true); view.setUint16(34, 16, true); write(36, 'data'); view.setUint32(40, buffer.byteLength - 44, true);
  return buffer;
}
test('61 second WAV retains every sample across two chunks', () => {
  const input = wav(61);
  const chunks = wavChunks(input);
  assert.equal(chunks.length, 2);
  assert.equal(chunks.reduce((sum, chunk) => sum + chunk.length - 44, 0), input.byteLength - 44);
  assert.equal(new DataView(chunks[0].buffer).getUint32(40, true), 60 * 16000 * 2);
});
test('rejects unsupported and truncated audio', () => {
  const input = wav(1);
  new DataView(input).setUint16(20, 3, true);
  assert.throws(() => wavChunks(input));
  assert.throws(() => wavChunks(wav(1).slice(0, 100)));
});
