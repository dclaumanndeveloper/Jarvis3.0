// Detect two short, separated loud transients in one 16 kHz PCM16 WAV window.
// This is a heuristic, not identity verification or an authorization signal.
const WINDOW_BYTES = 44 + 3 * 16000 * 2;

// 10 ms RMS frames of a 3 s mono 16 kHz PCM16 WAV, or null for any other format.
function frameEnergy(wav: ArrayBuffer): number[] | null {
  if (wav.byteLength !== WINDOW_BYTES) return null;
  const view = new DataView(wav);
  if (view.getUint32(24, true) !== 16000 || view.getUint16(22, true) !== 1 || view.getUint16(34, true) !== 16) return null;
  const energy: number[] = [];
  for (let start = 44; start < wav.byteLength; start += 320) {
    let sum = 0;
    for (let offset = start; offset < start + 320; offset += 2) {
      const value = view.getInt16(offset, true) / 32768;
      sum += value * value;
    }
    energy.push(Math.sqrt(sum / 160));
  }
  return energy;
}

// Loudest 10 ms frame of the window (0..1). Shown to the user so a muted or
// over-processed microphone is visible instead of a silent "no claps".
export function peakLevel(wav: ArrayBuffer): number {
  const energy = frameEnergy(wav);
  return energy ? Math.max(...energy) : 0;
}

export function hasDoubleClap(wav: ArrayBuffer): boolean {
  const energy = frameEnergy(wav);
  if (!energy) return false;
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
