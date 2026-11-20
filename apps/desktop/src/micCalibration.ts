/** Level analysis for the microphone check. Pure functions: no audio is stored and nothing is applied. */

export type Measure = { seconds: number; rms: number; peak: number; rmsDb: number; peakDb: number; clipped: number };
export type Tone = "ok" | "warn" | "bad";
export type Assessment = { tone: Tone; headline: string; findings: string[]; ambient: string; speech: string | null; snrDb: number | null; snr: string | null };

export const FLOOR_DB = -120;
export const MIN_SECONDS = 1;
export const CLIP_LEVEL = 0.999;
export const CLIP_SHARE = 0.005;

export const toDb = (value: number): number => (value > 0 ? Math.max(FLOOR_DB, 20 * Math.log10(value)) : FLOOR_DB);

/** Samples of the 16-bit mono WAV the capture code produces; anything else is refused. */
export function wavToSamples(buffer: ArrayBuffer): Float32Array {
  const view = new DataView(buffer);
  const text = (offset: number, length: number) => String.fromCharCode(...Array.from({ length }, (_, i) => view.getUint8(offset + i)));
  if (buffer.byteLength < 44 || text(0, 4) !== "RIFF" || text(8, 4) !== "WAVE" || view.getUint16(20, true) !== 1 || view.getUint16(22, true) !== 1 || view.getUint16(34, true) !== 16) {
    throw new Error("Formato de áudio inesperado.");
  }
  const count = Math.floor((buffer.byteLength - 44) / 2);
  const samples = new Float32Array(count);
  for (let i = 0; i < count; i++) samples[i] = view.getInt16(44 + i * 2, true) / 32768;
  return samples;
}

export function measure(samples: Float32Array, rate = 16000): Measure {
  if (samples.length === 0 || !(rate > 0)) throw new Error("Nenhum áudio foi capturado.");
  let sum = 0, peak = 0, clipped = 0;
  for (const value of samples) {
    const magnitude = Math.abs(value);
    sum += value * value;
    if (magnitude > peak) peak = magnitude;
    if (magnitude >= CLIP_LEVEL) clipped++;
  }
  const rms = Math.sqrt(sum / samples.length);
  return { seconds: samples.length / rate, rms, peak, rmsDb: toDb(rms), peakDb: toDb(peak), clipped: clipped / samples.length };
}

const ambientClass = (db: number) => (db < -60 ? "silencioso" : db < -45 ? "moderado" : db < -30 ? "ruidoso" : "muito ruidoso");
const speechClass = (db: number) => (db < -40 ? "muito baixa" : db < -30 ? "baixa" : db > -12 ? "alta" : "adequada");
const snrClass = (db: number) => (db >= 25 ? "ótima" : db >= 15 ? "boa" : db >= 8 ? "fraca" : "ruim");
const worse = (a: Tone, b: Tone): Tone => (a === "bad" || b === "bad" ? "bad" : a === "warn" || b === "warn" ? "warn" : "ok");

/** What the two measurements say. It only describes the levels: it changes no setting and no system gain. */
export function analyze(ambient: Measure, speech: Measure | null): Assessment {
  if (ambient.seconds < MIN_SECONDS || (speech && speech.seconds < MIN_SECONDS)) throw new Error("Captura curta demais para medir.");
  const findings: string[] = [];
  let tone: Tone = "ok";
  const add = (level: Tone, text: string) => { tone = worse(tone, level); findings.push(text); };
  const noSignal = ambient.peakDb < -80 && (!speech || speech.peakDb < -60);
  const ambientName = ambientClass(ambient.rmsDb);
  if (noSignal) {
    add("bad", "Nenhum sinal: o microfone pode estar mudo, desconectado, desativado nas configurações de privacidade do sistema ou ser outro dispositivo.");
    return { tone, headline: "Nenhum sinal do microfone", findings, ambient: ambientName, speech: null, snrDb: null, snr: null };
  }
  if (ambientName === "silencioso") add("ok", "Ambiente silencioso: bom para o reconhecimento de voz.");
  else if (ambientName === "moderado") add("ok", "Ruído ambiente moderado: costuma funcionar bem.");
  else if (ambientName === "ruidoso") add("warn", "Ambiente ruidoso: o reconhecimento pode errar mais. Tente reduzir ventilador, música ou conversas por perto, ou aproximar o microfone.");
  else add("bad", "Ambiente muito ruidoso: o reconhecimento tende a falhar. Mude de lugar ou use um microfone mais próximo da boca.");
  if (ambient.clipped > CLIP_SHARE) add("bad", "O ruído ambiente já está no máximo do sinal: o ganho de entrada está alto demais.");
  let speechName: string | null = null, snrDb: number | null = null, snr: string | null = null;
  if (speech) {
    speechName = speechClass(speech.rmsDb);
    if (speechName === "muito baixa") add("bad", "Voz muito baixa: aumente o volume de entrada do microfone no sistema ou aproxime-se.");
    else if (speechName === "baixa") add("warn", "Voz baixa: um pouco mais de ganho de entrada ou falar mais perto deve ajudar.");
    else if (speechName === "alta") add("warn", "Voz alta demais: reduza o ganho de entrada ou afaste-se um pouco.");
    else add("ok", "Nível da voz adequado.");
    if (speech.clipped > CLIP_SHARE) add("bad", "A voz está estourando o sinal (corte ou clipping): reduza o ganho de entrada; o corte piora a transcrição.");
    snrDb = Math.round((speech.rmsDb - ambient.rmsDb) * 10) / 10;
    snr = snrClass(snrDb);
    if (snr === "ruim") add("bad", `Relação sinal-ruído ruim (${snrDb} dB): a voz mal se destaca do ruído.`);
    else if (snr === "fraca") add("warn", `Relação sinal-ruído fraca (${snrDb} dB): melhore o ambiente ou a posição do microfone.`);
    else add("ok", `Relação sinal-ruído ${snr} (${snrDb} dB).`);
  }
  const headline = tone === "ok" ? "Microfone em boas condições" : tone === "warn" ? "Microfone utilizável, com pontos a melhorar" : "Há problemas que atrapalham o reconhecimento";
  return { tone, headline, findings, ambient: ambientName, speech: speechName, snrDb, snr };
}
