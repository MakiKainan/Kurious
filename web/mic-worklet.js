// Mic -> 16 kHz mono int16 PCM, posted in 100 ms chunks (1600 samples) to the page.
// Downsampling averages the input samples that fall into each output sample (a box
// low-pass). ponytail: box filter, swap for a windowed-sinc resampler if WER shows aliasing.
class MicProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;   // e.g. 48000 -> 3, 44100 -> 2.75625
    this.t = 0; this.acc = 0; this.cnt = 0;
    this.buf = new Int16Array(1600); this.n = 0;
  }
  process(inputs) {
    const x = inputs[0] && inputs[0][0];
    if (!x) return true;
    for (let i = 0; i < x.length; i++) {
      this.acc += x[i]; this.cnt++;
      if (++this.t >= this.ratio) {
        this.t -= this.ratio;
        const v = Math.max(-1, Math.min(1, this.acc / this.cnt));
        this.buf[this.n++] = v < 0 ? v * 32768 : v * 32767;
        this.acc = 0; this.cnt = 0;
        if (this.n === this.buf.length) {
          this.port.postMessage(this.buf.buffer, [this.buf.buffer]);
          this.buf = new Int16Array(1600); this.n = 0;
        }
      }
    }
    return true;
  }
}
registerProcessor('mic-16k', MicProcessor);
