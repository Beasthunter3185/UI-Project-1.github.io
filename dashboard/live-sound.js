// Plays 16-bit sound while it still arrives, and says how loud it is right now (for the orb).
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
  // 0 to 1, as an ear hears it: speech lies between about -50 and -12 dB.
  function loudness(samples) {
    let sum = 0;
    for (const s of samples) sum += s * s;
    const db = 10 * Math.log10(sum / Math.max(samples.length, 1) + 1e-10);
    return Math.max(0, Math.min(1, (db + 50) / 38));
  }
  const pure = { reader, loudness };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- page ---------------------------------------------------------------------
  let ctx = null;
  // Has to be called from a tap once: browsers play nothing before that.
  function context() { ctx = ctx || new AudioContext(); if (ctx.state === "suspended") ctx.resume(); return ctx; }

  function player() {
    const c = context(), meter = c.createAnalyser(), wave = new Float32Array(1024);
    let voice = { rate: 24000, pitch: 1, effect: "none" }, read = reader(), at = 0, nodes = [], entry = null, extra = [];
    meter.fftSize = 1024; meter.connect(c.destination);

    function chain() {
      const start = c.createGain();
      if (voice.effect === "radio") {
        const low = c.createBiquadFilter(), high = c.createBiquadFilter();
        low.type = "highpass"; low.frequency.value = 400; high.type = "lowpass"; high.frequency.value = 2800; start.gain.value = 1.4;
        start.connect(low).connect(high).connect(meter);
      } else if (voice.effect === "robot") {  // The voice times a slow tone, with some of the plain voice kept so that it stays clear.
        const ring = c.createGain(), tone = c.createOscillator(), plain = c.createGain();
        ring.gain.value = 0; tone.frequency.value = 55; plain.gain.value = 0.45;
        tone.connect(ring.gain); tone.start(); extra.push(tone);
        start.connect(ring).connect(meter); start.connect(plain).connect(meter);
      } else start.connect(meter);
      return start;
    }
    return {
      voice(now) { voice = { ...voice, ...now }; entry = null; },
      push(bytes) {
        const samples = read(new Uint8Array(bytes));
        if (!samples.length) return;
        const buffer = c.createBuffer(1, samples.length, voice.rate), node = c.createBufferSource();
        buffer.copyToChannel(samples, 0);
        node.buffer = buffer; node.playbackRate.value = voice.pitch; node.connect(entry = entry || chain());
        at = Math.max(at, c.currentTime + 0.08);  // A little ahead, so that a late piece leaves no gap.
        node.start(at); at += buffer.duration / voice.pitch;
        node.onended = () => { nodes = nodes.filter((n) => n !== node); };
        nodes.push(node);
      },
      left: () => Math.max(0, at - c.currentTime),  // Seconds that are still to be heard.
      level() { if (!nodes.length) return 0; meter.getFloatTimeDomainData(wave); return loudness(wave); },
      stop() { for (const n of [...nodes, ...extra]) try { n.stop(); } catch (e) {} nodes = []; extra = []; entry = null; at = 0; read = reader(); },
      close() { this.stop(); meter.disconnect(); },
    };
  }
  root.LiveSound = { ...pure, context, player };
})(typeof window !== "undefined" ? window : globalThis);
