import { samplesToWav } from './microphoneCapture';

// No recording store or unbounded inference queue. Abort also closes late permissions.
export async function captureWake(
  seconds: 3 | 5, signal: AbortSignal,
  onFrame: (wav: ArrayBuffer) => void, onError: (error: unknown) => void,
  options: { clap?: boolean } = {},
): Promise<void> {
  if (signal.aborted) return;
  const audio = options.clap
    ? { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: false }
    : { channelCount: 1 };
  const stream = await navigator.mediaDevices.getUserMedia({ audio, video: false });
  let context: AudioContext | undefined;
  let source: MediaStreamAudioSourceNode | undefined;
  let node: AudioWorkletNode | undefined;
  let mute: GainNode | undefined;
  const close = () => {
    stream.getTracks().forEach(track => { track.onended = null; track.stop(); });
    if (node) { node.port.onmessage = null; node.disconnect(); }
    source?.disconnect(); mute?.disconnect();
    if (context && context.state !== 'closed') void context.close().catch(() => {});
    signal.removeEventListener('abort', close);
  };
  signal.addEventListener('abort', close, { once: true });
  try {
    if (signal.aborted) { close(); return; }
    context = new AudioContext({ sampleRate: 16000 });
    if (context.sampleRate !== 16000) throw new Error('Este dispositivo não oferece captura em 16 kHz.');
    await context.audioWorklet.addModule(new URL('/wake-capture.js', window.location.origin).href);
    if (signal.aborted) { close(); return; }
    node = new AudioWorkletNode(context, 'wake-capture', { processorOptions: { seconds } });
    node.port.onmessage = event => {
      if (!signal.aborted && event.data.samples instanceof Float32Array) {
        onFrame(samplesToWav(event.data.samples, 16000));
      }
    };
    source = context.createMediaStreamSource(stream); mute = context.createGain(); mute.gain.value = 0;
    source.connect(node); node.connect(mute); mute.connect(context.destination);
    stream.getTracks().forEach(track => { track.onended = () => { close(); if (!signal.aborted) onError(new Error('Microfone desconectado.')); }; });
    await context.resume();
    if (signal.aborted) close();
  } catch (error) { close(); if (!signal.aborted) throw error; }
}
