export function wavChunks(buffer: ArrayBuffer): Uint8Array[] {
  const view = new DataView(buffer);
  const text = (offset: number, length: number) => String.fromCharCode(...new Uint8Array(buffer, offset, length));
  if (buffer.byteLength < 44 || text(0, 4) !== "RIFF" || text(8, 4) !== "WAVE") throw new Error("Selecione um WAV PCM de 16 bits.");
  let channels = 0, rate = 0, alignment = 0, dataOffset = 0, dataSize = 0;
  for (let offset = 12; offset + 8 <= buffer.byteLength;) {
    const size = view.getUint32(offset + 4, true), start = offset + 8;
    if (start + size > buffer.byteLength) throw new Error("WAV truncado.");
    const tag = text(offset, 4);
    if (tag === "fmt ") {
      if (size < 16 || view.getUint16(start, true) !== 1 || view.getUint16(start + 14, true) !== 16) throw new Error("Use WAV PCM de 16 bits (não comprimido).");
      channels = view.getUint16(start + 2, true); rate = view.getUint32(start + 4, true); alignment = view.getUint16(start + 12, true);
    }
    if (tag === "data") { dataOffset = start; dataSize = size; }
    offset = start + size + (size % 2);
  }
  if (![1, 2].includes(channels) || rate < 8000 || rate > 96000 || alignment !== channels * 2 || !dataSize || dataSize % alignment) throw new Error("Formato WAV inválido ou não suportado.");
  const step = rate * alignment * 60, chunks: Uint8Array[] = [];
  for (let offset = 0; offset < dataSize; offset += step) {
    const length = Math.min(step, dataSize - offset), chunk = new Uint8Array(44 + length), header = new DataView(chunk.buffer);
    const write = (at: number, value: string) => [...value].forEach((c, i) => header.setUint8(at + i, c.charCodeAt(0)));
    write(0, "RIFF"); header.setUint32(4, 36 + length, true); write(8, "WAVEfmt "); header.setUint32(16, 16, true); header.setUint16(20, 1, true); header.setUint16(22, channels, true); header.setUint32(24, rate, true); header.setUint32(28, rate * alignment, true); header.setUint16(32, alignment, true); header.setUint16(34, 16, true); write(36, "data"); header.setUint32(40, length, true);
    chunk.set(new Uint8Array(buffer, dataOffset + offset, length), 44); chunks.push(chunk);
  }
  return chunks;
}
