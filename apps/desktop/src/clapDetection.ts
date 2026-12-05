// Detect two short, separated loud transients in one 16 kHz PCM16 WAV window.
// This is a heuristic, not identity verification or an authorization signal.
export function hasDoubleClap(wav: ArrayBuffer): boolean {
  if (wav.byteLength !== 44 + 3 * 16000 * 2) return false;
  const view = new DataView(wav);
  if (view.getUint32(24, true) !== 16000 || view.getUint16(22, true) !== 1 || view.getUint16(34, true) !== 16) return false;
  const energy: number[] = [];
  for (let start = 44; start < wav.byteLength; start += 320) {
    let sum = 0;
    for (let offset = start; offset < start + 320; offset += 2) {
      const value = view.getInt16(offset, true) / 32768;
      sum += value * value;
    }
    energy.push(Math.sqrt(sum / 160));
  }
  const sorted = [...energy].sort((a, b) => a - b);
  const threshold = Math.max(.08, sorted[Math.floor(sorted.length * .5)] * 5);
  const peaks: number[] = [];
  let i = 0;
  while (i < energy.length) {
    if (energy[i] < threshold) { i++; continue; }
    const start = i;
    while (i < energy.length && energy[i] >= threshold) i++;
    if (i - start <= 15) peaks.push(start);
  }
  return peaks.some((value, index) => index > 0 && value - peaks[index - 1] >= 10 && value - peaks[index - 1] <= 100);
}
