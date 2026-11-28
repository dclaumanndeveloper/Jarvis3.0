export function samplesToWav(samples: Float32Array, rate: number): ArrayBuffer {
  const buffer = new ArrayBuffer(44 + samples.length * 2), view = new DataView(buffer);
  const write = (offset: number, text: string) => [...text].forEach((c, i) => view.setUint8(offset + i, c.charCodeAt(0)));
  write(0, "RIFF"); view.setUint32(4, 36 + samples.length * 2, true); write(8, "WAVEfmt "); view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true); view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true); write(36, "data"); view.setUint32(40, samples.length * 2, true);
  samples.forEach((value, index) => view.setInt16(44 + index * 2, Math.max(-1, Math.min(1, value)) * 32767, true));
  return buffer;
}

export type CaptureSource = "microphone" | "system" | "both";

type Media = Pick<MediaDevices, "getUserMedia"> & { getDisplayMedia?: MediaDevices["getDisplayMedia"] };

// Phase 15.8: what plays on the computer, through the WebView's screen-share picker. On Windows,
// WebView2 takes it from the WASAPI loopback of the output device. The picker is the operating
// system's own consent; the video track is stopped at once and never read.
export async function openSystemAudio(media: Media = navigator.mediaDevices): Promise<MediaStream> {
  if (typeof media.getDisplayMedia !== "function") throw new Error("Este aplicativo não oferece captura do áudio do sistema nesta plataforma.");
  const options = { video: true, audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false }, systemAudio: "include", selfBrowserSurface: "exclude", surfaceSwitching: "exclude" };
  const stream = await media.getDisplayMedia(options as DisplayMediaStreamOptions);
  stream.getVideoTracks().forEach(track => track.stop());
  if (!stream.getAudioTracks().length) {
    stream.getTracks().forEach(track => track.stop());
    throw new Error("Nenhum áudio do sistema foi compartilhado. Escolha a tela inteira e marque a opção de compartilhar o áudio do sistema.");
  }
  return stream;
}

export async function captureMicrophone(onChunk: (audio: ArrayBuffer) => Promise<void>, onError: (error: unknown) => void, source: CaptureSource = "microphone") {
  const streams: MediaStream[] = [];
  const release = () => streams.forEach(stream => stream.getTracks().forEach(track => track.stop()));
  try {
    if (source !== "system") streams.push(await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 }, video: false }));
    if (source !== "microphone") streams.push(await openSystemAudio());
  } catch (error) { release(); throw error; }
  let context: AudioContext | undefined;
  try {
    context = new AudioContext({ sampleRate: 16000 });
    await context.audioWorklet.addModule(new URL("/meeting-capture.js", window.location.origin).href);
    const node = new AudioWorkletNode(context, "meeting-capture");
    // Several sources connected to one input are summed by Web Audio: microphone + system in one mono track.
    const sources = streams.map(stream => context!.createMediaStreamSource(stream));
    const mute = context.createGain(); mute.gain.value = 0;
    sources.forEach(item => item.connect(node)); node.connect(mute); mute.connect(context.destination);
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
    streams.forEach((stream, index) => stream.getAudioTracks().forEach(track => {
      track.onended = () => onError(new Error(source !== "microphone" && (source === "system" || index === 1) ? "Compartilhamento do áudio do sistema encerrado." : "Microfone desconectado ou permissão revogada."));
    }));
    let stopping: Promise<void> | undefined;
    return () => {
      if (!stopping) stopping = (async () => {
        release();
        await new Promise<void>(resolve => { finish = resolve; node.port.postMessage("stop"); setTimeout(resolve, 2000); });
        sources.forEach(item => item.disconnect()); node.disconnect(); mute.disconnect();
        await context!.close();
        await queue;
      })();
      return stopping;
    };
  } catch (error) {
    release();
    await context?.close();
    throw error;
  }
}
