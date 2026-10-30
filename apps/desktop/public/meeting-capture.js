class MeetingCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.buffer = new Float32Array(sampleRate * 30);
    this.used = 0;
    this.stopped = false;
    this.port.onmessage = () => { this.flush(); this.stopped = true; this.port.postMessage({ stopped: true }); };
  }
  flush() {
    if (this.used) {
      const samples = this.buffer.slice(0, this.used);
      this.port.postMessage({ samples }, [samples.buffer]);
      this.used = 0;
    }
  }
  process(inputs) {
    if (this.stopped) return false;
    const input = inputs[0]?.[0];
    if (input) for (const value of input) {
      this.buffer[this.used++] = value;
      if (this.used === this.buffer.length) this.flush();
    }
    return true;
  }
}
registerProcessor('meeting-capture', MeetingCapture);
