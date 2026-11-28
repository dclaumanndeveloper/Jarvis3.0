/**
 * Local face template for the opt-in, consent-based identification (Phase 10).
 *
 * No face model is downloaded or used. The panel asks the person to centre their face in the guide;
 * the central square of one frame is reduced to 64 × 64 grayscale and described by uniform local
 * binary patterns (LBP, 8 neighbours, radius 1) in a 4 × 4 grid: 16 histograms of 59 bins, square-rooted
 * and scaled to 0..255. That classic, model-free descriptor (Ahonen et al., 2006) is what may be stored
 * after a reviewed confirmation; the frame itself is never kept or sent anywhere.
 * It is a heuristic: lighting, pose and glasses change it, and a photo of the person can match it.
 */

export const FACE_SIDE = 64;
export const CELLS = 4;
export const BINS = 59;
export const DESCRIPTOR_LENGTH = CELLS * CELLS * BINS;

// Map each of the 256 LBP codes to one of 58 uniform patterns (at most two 0/1 transitions) or bin 58.
const UNIFORM: Uint8Array = (() => {
  const table = new Uint8Array(256); let next = 0;
  for (let code = 0; code < 256; code++) {
    let transitions = 0;
    for (let bit = 0; bit < 8; bit++) if (((code >> bit) & 1) !== ((code >> ((bit + 1) % 8)) & 1)) transitions++;
    table[code] = transitions <= 2 ? next++ : 58;
  }
  return table;
})();

/** Uniform-LBP descriptor of a FACE_SIDE × FACE_SIDE luminance image (values 0..1). */
export function faceDescriptor(gray: Float32Array): number[] {
  if (gray.length !== FACE_SIDE * FACE_SIDE) throw new Error("Amostra do rosto com tamanho inválido.");
  const histograms = new Float64Array(DESCRIPTOR_LENGTH);
  const cell = FACE_SIDE / CELLS;
  const offsets = [[-1, -1], [0, -1], [1, -1], [1, 0], [1, 1], [0, 1], [-1, 1], [-1, 0]];
  for (let y = 1; y < FACE_SIDE - 1; y++) for (let x = 1; x < FACE_SIDE - 1; x++) {
    const center = gray[y * FACE_SIDE + x];
    let code = 0;
    offsets.forEach(([dx, dy], bit) => { if (gray[(y + dy) * FACE_SIDE + x + dx] >= center) code |= 1 << bit; });
    const index = (Math.min(CELLS - 1, Math.floor(y / cell)) * CELLS + Math.min(CELLS - 1, Math.floor(x / cell))) * BINS + UNIFORM[code];
    histograms[index]++;
  }
  const out: number[] = [];
  for (let c = 0; c < CELLS * CELLS; c++) {
    let total = 0;
    for (let b = 0; b < BINS; b++) total += histograms[c * BINS + b];
    for (let b = 0; b < BINS; b++) out.push(total ? Math.round(Math.sqrt(histograms[c * BINS + b] / total) * 255) : 0);
  }
  return out;
}

/** Cosine similarity of two descriptors (0..1), the same formula the core uses to compare. */
export function similarity(a: number[], b: number[]): number {
  if (a.length !== b.length || !a.length) throw new Error("Descritores incompatíveis.");
  let dot = 0, na = 0, nb = 0;
  for (let i = 0; i < a.length; i++) { dot += a[i] * b[i]; na += a[i] * a[i]; nb += b[i] * b[i]; }
  return na && nb ? dot / Math.sqrt(na * nb) : 0;
}

/** Central square (half the shorter side) of an RGBA frame, as FACE_SIDE² luminance. */
export function centralFace(rgba: ArrayLike<number>, width: number, height: number): Float32Array {
  if (rgba.length !== width * height * 4 || width < FACE_SIDE || height < FACE_SIDE) throw new Error("Quadro pequeno demais para o rosto.");
  const side = Math.floor(Math.min(width, height) / 2), left = Math.floor((width - side) / 2), top = Math.floor((height - side) / 2);
  const out = new Float32Array(FACE_SIDE * FACE_SIDE);
  for (let y = 0; y < FACE_SIDE; y++) for (let x = 0; x < FACE_SIDE; x++) {
    const sx = left + Math.floor((x + 0.5) * side / FACE_SIDE), sy = top + Math.floor((y + 0.5) * side / FACE_SIDE);
    const i = (sy * width + sx) * 4;
    out[y * FACE_SIDE + x] = (0.2126 * rgba[i] + 0.7152 * rgba[i + 1] + 0.0722 * rgba[i + 2]) / 255;
  }
  return out;
}
