// Pure helpers for the owner-voice recordings (docs/OWNER_VOICE.md). No audio is stored: each clip lives in
// memory only until it is sent to the local worker, which deletes its temporary copy.
export const RATE = 16000;
export const CLIP_SECONDS = 6;
export const MIN_CLIP_SECONDS = 3;
export const MAX_CLIP_BYTES = 1024 * 1024;

/** Three short, neutral phrases, fixed: nothing the user says is read as a command or kept as text. */
export const PHRASES = [
  "Hoje o dia está calmo e eu falo com a minha voz de sempre.",
  "Um café quente, uma janela aberta e o som da rua ao fundo.",
  "Vou ler esta frase devagar, sem pressa, no meu tom normal.",
] as const;

export function joinChunks(chunks: Float32Array[]): Float32Array {
  const joined = new Float32Array(chunks.reduce((sum, item) => sum + item.length, 0));
  let offset = 0;
  for (const item of chunks) { joined.set(item, offset); offset += item.length; }
  return joined;
}

/** The part of a recording to keep: at most CLIP_SECONDS, and an error when it is too short to use. */
export function trimClip(samples: Float32Array): Float32Array {
  if (samples.length < MIN_CLIP_SECONDS * RATE) throw new Error("A gravação ficou curta demais. Fale durante toda a contagem e tente de novo.");
  return samples.length > CLIP_SECONDS * RATE ? samples.subarray(0, CLIP_SECONDS * RATE) : samples;
}

/** WAV bytes as the plain number array the Tauri command takes; refuses anything over the 1 MB worker limit. */
export function wavBytes(wav: ArrayBuffer): number[] {
  if (wav.byteLength > MAX_CLIP_BYTES) throw new Error("Gravação grande demais.");
  return Array.from(new Uint8Array(wav));
}

/** Explains a microphone failure in plain Portuguese without leaking device details. */
export function explainMicrophone(error: unknown): string {
  const name = error instanceof DOMException ? error.name : "";
  if (name === "NotAllowedError" || name === "SecurityError") return "O microfone foi negado. Permita o acesso nas configurações de privacidade do sistema e tente de novo.";
  if (name === "NotFoundError" || name === "OverconstrainedError") return "Nenhum microfone foi encontrado. Conecte um e tente de novo.";
  if (name === "NotReadableError") return "O microfone está em uso por outro programa ou indisponível.";
  return error instanceof Error ? error.message.slice(0, 300) : String(error).slice(0, 300);
}
