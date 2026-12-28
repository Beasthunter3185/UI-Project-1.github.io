// Runs beside the page: takes the microphone's sound, makes 16,000 numbers a second of it and hands them over.
(function (root) {
  // Averages the numbers that fall into one step, which also removes most of what is too high for the new rate.
  function resampler(from, to) {
    const step = from / to;
    let sum = 0, count = 0, at = 0;
    return (samples, give) => {
      for (const s of samples) {
        sum += s; count++; at++;
        if (at >= step) { give(sum / count); sum = 0; count = 0; at -= step; }
      }
    };
  }
  if (typeof module !== "undefined" && module.exports) { module.exports = { resampler }; return; }

  const PIECE = 1600;  // 0.1 seconds.
  registerProcessor("live-mic", class extends AudioWorkletProcessor {
    constructor() { super(); this.piece = new Int16Array(PIECE); this.at = 0; this.convert = resampler(sampleRate, 16000); }
    process(inputs) {
      const samples = inputs[0] && inputs[0][0];
      if (samples) this.convert(samples, (value) => {
        this.piece[this.at++] = Math.max(-1, Math.min(1, value)) * 32767;
        if (this.at === PIECE) { this.port.postMessage(this.piece); this.piece = new Int16Array(PIECE); this.at = 0; }
      });
      return true;
    }
  });
})(globalThis);
