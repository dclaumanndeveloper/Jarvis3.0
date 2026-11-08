/** One explicit frame. Never fall back from camera to screen or keep tracks open. */
export async function withVisualStream(open: () => Promise<MediaStream>, sample: (stream: MediaStream, signal: AbortSignal) => Promise<string>, signal: AbortSignal): Promise<string> {
  let stream: MediaStream | undefined;
  try {
    signal.throwIfAborted();
    stream = await open();
    signal.throwIfAborted();
    if (stream.getAudioTracks().length) throw new Error("Captura visual não deve incluir áudio.");
    const png = await sample(stream, signal);
    signal.throwIfAborted();
    return png;
  } finally {
    for (const track of stream?.getTracks() ?? []) { try { track.stop(); } catch { /* Release all other tracks too. */ } }
  }
}

function normalizePng(source: CanvasImageSource, width: number, height: number): string {
  if (!Number.isInteger(width) || !Number.isInteger(height) || width < 1 || height < 1 || width > 8192 || height > 8192 || width * height > 20_000_000) throw new Error("Imagem de até 20 megapixels e 8.192 pixels por lado.");
  let canvas = document.createElement("canvas");
  const ratio = Math.min(1, 768 / Math.max(width, height));
  canvas.width = Math.max(1, Math.round(width * ratio)); canvas.height = Math.max(1, Math.round(height * ratio));
  let context = canvas.getContext("2d"); if (!context) throw new Error("Conversão visual indisponível.");
  context.fillStyle = "white"; context.fillRect(0, 0, canvas.width, canvas.height);
  context.drawImage(source, 0, 0, canvas.width, canvas.height);
  for (let attempt = 0; attempt < 5; attempt++) {
    const png = canvas.toDataURL("image/png");
    if (png.startsWith("data:image/png;base64,") && png.length - 22 <= Math.ceil(512 * 1024 / 3) * 4) return png;
    const smaller = document.createElement("canvas"); smaller.width = Math.max(1, Math.floor(canvas.width / 1.5)); smaller.height = Math.max(1, Math.floor(canvas.height / 1.5));
    context = smaller.getContext("2d"); if (!context) throw new Error("Conversão visual indisponível.");
    context.drawImage(canvas, 0, 0, smaller.width, smaller.height); canvas = smaller;
  }
  throw new Error("Não foi possível reduzir o PNG até 512 KiB.");
}

export function imageDimensions(bytes: Uint8Array, type: string): [number, number] {
  if (type === "image/png" && bytes.length >= 24 && bytes.slice(0, 8).every((value, i) => value === [137, 80, 78, 71, 13, 10, 26, 10][i]) && String.fromCharCode(...bytes.slice(12, 16)) === "IHDR") {
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    return [view.getUint32(16), view.getUint32(20)];
  }
  if (type === "image/jpeg" && bytes[0] === 255 && bytes[1] === 216) {
    let offset = 2;
    while (offset + 4 <= bytes.length) {
      if (bytes[offset++] !== 255) break;
      while (bytes[offset] === 255) offset++;
      const marker = bytes[offset++];
      if (marker === 218 || marker === 217) break;
      const length = bytes[offset] * 256 + bytes[offset + 1];
      if (length < 2 || offset + length > bytes.length) break;
      if ([192, 193, 194, 195, 197, 198, 199, 201, 202, 203, 205, 206, 207].includes(marker) && length >= 8) return [bytes[offset + 5] * 256 + bytes[offset + 6], bytes[offset + 3] * 256 + bytes[offset + 4]];
      offset += length;
    }
  }
  throw new Error("Cabeçalho PNG/JPEG inválido.");
}

export async function imageFilePng(file: File, signal: AbortSignal): Promise<string> {
  if (!["image/png", "image/jpeg"].includes(file.type) || file.size > 10 * 1024 * 1024) throw new Error("Escolha PNG/JPEG de até 10 MiB.");
  const dimensions = imageDimensions(new Uint8Array(await file.arrayBuffer()), file.type);
  if (dimensions.some(value => value < 1 || value > 8192) || dimensions[0] * dimensions[1] > 20_000_000) throw new Error("Imagem excede 20 megapixels / 8.192 pixels por lado.");
  signal.throwIfAborted();
  const image = await createImageBitmap(file);
  try { signal.throwIfAborted(); return normalizePng(image, image.width, image.height); }
  finally { image.close(); }
}

async function videoPng(stream: MediaStream, signal: AbortSignal): Promise<string> {
  const video = document.createElement("video"); video.muted = true; video.playsInline = true;
  try {
    video.srcObject = stream;
    await new Promise<void>((resolve, reject) => {
      const cleanup = () => { clearTimeout(timer); video.removeEventListener("loadeddata", loaded); video.removeEventListener("error", failed); signal.removeEventListener("abort", aborted); };
      const loaded = () => { cleanup(); resolve(); };
      const failed = () => { cleanup(); reject(new Error("Não foi possível obter o quadro. Nenhuma outra fonte será aberta.")); };
      const aborted = () => { cleanup(); reject(new DOMException("Captura cancelada", "AbortError")); };
      const timer = setTimeout(failed, 15_000);
      video.addEventListener("loadeddata", loaded); video.addEventListener("error", failed); signal.addEventListener("abort", aborted, { once: true });
      if (signal.aborted) aborted(); else void video.play().catch(failed);
    });
    signal.throwIfAborted();
    return normalizePng(video, video.videoWidth, video.videoHeight);
  } finally { video.pause(); video.srcObject = null; }
}

export function captureFrame(kind: "camera" | "screen", signal: AbortSignal): Promise<string> {
  const devices = navigator.mediaDevices;
  if (kind === "camera") {
    if (!devices?.getUserMedia) return Promise.reject(new Error("Câmera indisponível neste WebView. Use uma imagem selecionada; não há fallback para tela."));
    return withVisualStream(() => devices.getUserMedia({ audio: false, video: { width: { ideal: 768 }, height: { ideal: 576 } } }), videoPng, signal);
  }
  if (!devices?.getDisplayMedia) return Promise.reject(new Error("Captura de tela indisponível neste WebView. Selecione um PNG/JPEG; nenhuma câmera será aberta."));
  return withVisualStream(() => devices.getDisplayMedia({ audio: false, video: true }), videoPng, signal);
}
