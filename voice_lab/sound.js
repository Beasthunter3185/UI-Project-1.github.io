// Plays 16-bit sound while it still arrives, and turns a recording or a sound file into a small WAV.
(function (root) {
  // --- pure (tested under node) -------------------------------------------------
  // Pieces may end in the middle of a number: the odd byte waits for the next one.
  function reader() {
    let rest = new Uint8Array(0);
    return (bytes) => {
      const all = new Uint8Array(rest.length + bytes.length);
      all.set(rest); all.set(bytes, rest.length);
      const even = all.length - (all.length % 2), view = new DataView(all.buffer, 0, even), out = new Float32Array(even / 2);
      for (let i = 0; i < out.length; i++) out[i] = view.getInt16(i * 2, true) / 32768;
      rest = all.slice(even);
      return out;
    };
  }
  function wav(samples, rate) {
    const view = new DataView(new ArrayBuffer(44 + samples.length * 2)), word = (at, s) => [...s].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
    word(0, "RIFF"); view.setUint32(4, 36 + samples.length * 2, true); word(8, "WAVEfmt "); view.setUint32(16, 16, true);
    view.setUint16(20, 1, true); view.setUint16(22, 1, true); view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true);
    view.setUint16(32, 2, true); view.setUint16(34, 16, true); word(36, "data"); view.setUint32(40, samples.length * 2, true);
    samples.forEach((s, i) => view.setInt16(44 + i * 2, Math.max(-1, Math.min(1, s)) * 32767, true));
    return view.buffer;
  }
  // What is wrong with a sample, or "". seconds of sound and the loudest value.
  function sampleProblem(samples, rate) {
    const seconds = samples.length / rate;
    let peak = 0, clipped = 0;
    for (const s of samples) { const a = Math.abs(s); if (a > peak) peak = a; if (a > 0.99) clipped++; }
    if (seconds < 5) return "Too short: speak for 10 to 20 seconds.";
    if (peak < 0.05) return "Almost silent: check which microphone is used and speak closer to it.";
    if (clipped > samples.length / 1000) return "Too loud, so it is distorted: move back a little and try again.";
    return "";
  }

  const pure = { reader, wav, sampleProblem };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- page ---------------------------------------------------------------------
  let ctx = null, playing = [];
  const context = () => (ctx = ctx || new AudioContext());

  function effect(kind) {
    const c = context(), out = c.createGain();
    out.connect(c.destination);
    if (kind === "radio") {
      const low = c.createBiquadFilter(), high = c.createBiquadFilter();
      low.type = "highpass"; low.frequency.value = 400; high.type = "lowpass"; high.frequency.value = 2800; out.gain.value = 1.4;
      low.connect(high).connect(out);
      return low;
    }
    if (kind === "robot") {  // The voice times a slow tone, with some of the plain voice kept so that it stays clear.
      const start = c.createGain(), ring = c.createGain(), tone = c.createOscillator(), plain = c.createGain();
      ring.gain.value = 0; tone.frequency.value = 55; plain.gain.value = 0.45;
      tone.connect(ring.gain); tone.start(); playing.push(tone);
      start.connect(ring).connect(out); start.connect(plain).connect(out);
      return start;
    }
    return out;
  }

  function stop() { for (const p of playing) try { p.stop(); } catch (e) {} playing = []; }

  // Resolves with { first, made, length } in seconds once everything has arrived.
  async function play(response, rate, tuning, began, signal) {
    const c = context(), read = reader(), target = effect(tuning.effect), body = response.body.getReader();
    await c.resume();
    let at = 0, first = null, count = 0;
    for (;;) {
      const { done, value } = await body.read();
      if (done || signal.aborted) break;
      const samples = read(value);
      if (!samples.length) continue;
      if (first === null) { first = (performance.now() - began) / 1000; at = c.currentTime + 0.08; }
      const buffer = c.createBuffer(1, samples.length, rate), node = c.createBufferSource();
      buffer.copyToChannel(samples, 0);
      node.buffer = buffer; node.playbackRate.value = tuning.pitch; node.connect(target);
      at = Math.max(at, c.currentTime);
      node.start(at); at += buffer.duration / tuning.pitch; count += samples.length;
      playing.push(node);
    }
    return { first, made: (performance.now() - began) / 1000, length: count / rate };
  }

  // A sound file, or a finished recording, as mono samples.
  async function decode(blob) {
    const sound = await context().decodeAudioData(await blob.arrayBuffer()), out = new Float32Array(Math.min(sound.length, sound.sampleRate * 30));
    for (let ch = 0; ch < sound.numberOfChannels; ch++) sound.getChannelData(ch).subarray(0, out.length).forEach((s, i) => { out[i] += s / sound.numberOfChannels; });
    return { samples: out, rate: sound.sampleRate };
  }

  async function record() {
    const mic = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: true } });
    const machine = new MediaRecorder(mic), parts = [];
    machine.ondataavailable = (e) => parts.push(e.data);
    machine.start();
    return () => new Promise((resolve) => {
      machine.onstop = () => { mic.getTracks().forEach((t) => t.stop()); resolve(new Blob(parts, { type: machine.mimeType })); };
      machine.stop();
    });
  }
  root.Sound = { ...pure, play, stop, decode, record };
})(typeof window !== "undefined" ? window : globalThis);
