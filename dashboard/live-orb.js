// The orb of live mode. Its size follows the loudness of the real sound; nothing here is made up.
(function (root) {
  const COLOURS = { listening: "#7ad3df", thinking: "#7ad3df", speaking: "#d8a657", card: "#ff6b5e", paused: "#8a94a3", starting: "#8a94a3", over: "#8a94a3" };
  // --- pure (tested under node) -------------------------------------------------
  // What to draw. level: 0 to 1. seconds: for the slow ring. calm: no movement, only brightness.
  function look(state, level, seconds, calm) {
    const quiet = state === "paused" || state === "starting" || state === "over", heard = quiet || state === "thinking" ? 0 : level;
    return { colour: COLOURS[state] || COLOURS.paused, size: (quiet ? 0.34 : 0.56) + (calm ? 0 : 0.34 * heard), light: (quiet ? 0.35 : 0.6) + 0.4 * heard,
      ring: state === "thinking" ? (calm ? 0 : (seconds / 4) % 1) : state === "card" ? "whole" : null };
  }
  // Quick to swell, slow to sink, as a needle on a sound meter. Independent of the frame rate.
  const follow = (shown, level, dt) => shown + (level - shown) * (1 - Math.exp(-dt / (level > shown ? 0.04 : 0.18)));
  const pure = { look, follow, COLOURS };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- page ---------------------------------------------------------------------
  // now(): { state, level }. Returns a function that ends it.
  function run(canvas, now) {
    const g = canvas.getContext("2d"), calm = matchMedia("(prefers-reduced-motion: reduce)");
    let shown = 0, last = performance.now(), going = true;
    function frame(at) {
      if (!going) return;
      const side = canvas.clientWidth, scale = window.devicePixelRatio || 1, { state, level } = now();
      if (canvas.width !== Math.round(side * scale)) canvas.width = canvas.height = Math.round(side * scale);
      shown = follow(shown, level, Math.min(0.1, (at - last) / 1000)); last = at;
      const o = look(state, shown, at / 1000, calm.matches), mid = side / 2, r = mid * o.size;
      g.setTransform(scale, 0, 0, scale, 0, 0); g.clearRect(0, 0, side, side);
      const glow = g.createRadialGradient(mid, mid, r * 0.2, mid, mid, Math.min(mid, r * 1.5));
      glow.addColorStop(0, o.colour); glow.addColorStop(0.62, o.colour + "66"); glow.addColorStop(1, o.colour + "00");
      g.globalAlpha = o.light; g.fillStyle = glow; g.beginPath(); g.arc(mid, mid, mid, 0, 7); g.fill();
      g.globalAlpha = Math.min(1, o.light + 0.2); g.fillStyle = o.colour; g.beginPath(); g.arc(mid, mid, r * 0.62, 0, 7); g.fill();
      if (o.ring !== null) {
        const start = o.ring === "whole" ? 0 : o.ring * Math.PI * 2;
        g.globalAlpha = 1; g.strokeStyle = o.colour; g.lineWidth = 4; g.lineCap = "round";
        g.beginPath(); g.arc(mid, mid, mid * 0.88, start, start + (o.ring === "whole" ? Math.PI * 2 : Math.PI * 0.6)); g.stroke();
      }
      g.globalAlpha = 1;
      requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
    return () => { going = false; };
  }
  root.LiveOrb = { ...pure, run };
})(typeof window !== "undefined" ? window : globalThis);
