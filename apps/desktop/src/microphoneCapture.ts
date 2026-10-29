export function samplesToWav(samples: Float32Array, rate: number): ArrayBuffer {
  const buffer = new ArrayBuffer(44 + samples.length * 2), view = new DataView(buffer);
  const write = (offset: number, text: string) => [...text].forEach((c, i) => view.setUint8(offset + i, c.charCodeAt(0)));
  write(0, "RIFF"); view.setUint32(4, 36 + samples.length * 2, true); write(8, "WAVEfmt "); view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true); view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true); write(36, "data"); view.setUint32(40, samples.length * 2, true);
  samples.forEach((value, index) => view.setInt16(44 + index * 2, Math.max(-1, Math.min(1, value)) * 32767, true));
  return buffer;
}

export async function captureMicrophone(onChunk: (audio: ArrayBuffer) => Promise<void>, onError: (error: unknown) => void) {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 }, video: false });
  let context: AudioContext | undefined;
  try {
    context = new AudioContext({ sampleRate: 16000 });
    await context.audioWorklet.addModule(new URL("/meeting-capture.js", window.location.origin).href);
    const node = new AudioWorkletNode(context, "meeting-capture"), source = context.createMediaStreamSource(stream);
    const mute = context.createGain(); mute.gain.value = 0;
    source.connect(node); node.connect(mute); mute.connect(context.destination);
    let queue = Promise.resolve(), finish: (() => void) | undefined;
    const rate = context.sampleRate;
    node.port.onmessage = event => {
      if (event.data.samples) {
        const audio = samplesToWav(event.data.samples, rate);
        queue = queue.then(() => onChunk(audio)).catch(onError);
      }
      if (event.data.stopped) finish?.();
    };
    await context.resume();
    stream.getAudioTracks().forEach(track => { track.onended = () => onError(new Error("Microfone desconectado ou permissão revogada.")); });
    let stopping: Promise<void> | undefined;
    return () => {
      if (!stopping) stopping = (async () => {
        stream.getTracks().forEach(track => track.stop());
        await new Promise<void>(resolve => { finish = resolve; node.port.postMessage("stop"); setTimeout(resolve, 2000); });
        source.disconnect(); node.disconnect(); mute.disconnect();
        await context!.close();
        await queue;
      })();
      return stopping;
    };
  } catch (error) {
    stream.getTracks().forEach(track => track.stop());
    await context?.close();
    throw error;
  }
}
