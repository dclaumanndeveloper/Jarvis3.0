class WakeCapture extends AudioWorkletProcessor {
  constructor(options) {
    super();
    const seconds = options.processorOptions?.seconds;
    if (![3, 5].includes(seconds) || sampleRate !== 16000) throw new Error('Unsupported capture format');
    this.buffer = new Float32Array(sampleRate * seconds);
    this.position = 0;
    this.total = 0;
    this.port.onmessage = () => { this.stopped = true; };
  }
  process(inputs) {
    if (this.stopped) return false;
    for (const value of inputs[0]?.[0] || []) {
      this.buffer[this.position] = value;
      this.position = (this.position + 1) % this.buffer.length;
      this.total++;
      if (this.total >= this.buffer.length && this.total % sampleRate === 0) {
        const samples = new Float32Array(this.buffer.length);
        samples.set(this.buffer.subarray(this.position));
        samples.set(this.buffer.subarray(0, this.position), this.buffer.length - this.position);
        this.port.postMessage({ samples }, [samples.buffer]);
      }
    }
    return true;
  }
}
registerProcessor('wake-capture', WakeCapture);
