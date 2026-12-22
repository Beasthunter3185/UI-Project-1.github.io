// Writes orbital-reference.svg from the mapper: node docs/orbital/build-svg.js [out.svg]
const fs = require("fs"), path = require("path");
const G = require("./orbital-geometry.js"), R = require("./orbital-render.js"), F = require("./fixtures.js");
const { dust } = require("./orbital-dust.js");
const { T, text, toSVG } = R;
const W = 1240, H = 1130, SW = 780, SH = 760;
const g = (x, y, body) => `<g transform="translate(${x} ${y})">\n${body}\n</g>`;
const rect = (x, y, w, h, rest) => `<rect x="${x}" y="${y}" width="${w}" height="${h}" ${rest}/>`;
const left = (x, y, s, o) => text(x, y, s, { anchor: "start", ...o });
const state = F.degraded;
const scene = G.mapState(state, { width: SW, height: SH, reducedMotion: true });
const stage = toSVG(R.primitives(scene, dust(scene)));

function phone() { // Shell contract at 390 x 844: header 48, stage, readout, tab bar 56.
  const w = 390, h = 844, scene = G.mapState(state, { width: w, height: 540, reducedMotion: true }), out = [];
  out.push(rect(0, 0, w, h, `fill="${T.bg}" stroke="${T.line}" stroke-width="1.5"`));
  out.push(toSVG([left(16, 30, state.run.topic, { size: 14, weight: 600, fill: T.ink }),
    text(w - 16, 30, `${scene.hub.state}, ${state.run.stage}`, { anchor: "end", size: 12 })]));
  out.push(rect(0, 48, w, 1, `fill="${T.line}"`), g(0, 49, toSVG(R.primitives(scene))));
  scene.satellites.forEach((s, i) => {
    const y = 600 + i * 58;
    out.push(rect(16, y, w - 32, 1, `fill="${T.line}"`), toSVG([
      left(16, y + 24, s.label, { size: 14, weight: 600, fill: T.ink }), left(16, y + 43, s.tier, { size: 12 }),
      text(w - 16, y + 24, s.text, { anchor: "end", size: 13, fill: T.ink }),
      text(w - 16, y + 43, s.loops.map((l) => l.id).join(", ") || "no sub-loops", { anchor: "end", size: 12 })]));
  });
  out.push(rect(0, h - 56, w, 1, `fill="${T.line}"`), rect(9, h - 56, 60, 2, `fill="${T.hub}"`));
  [["Stage"], ["Nodes &", "Tok/s"], ["DAG &", "Loops"], ["Deploy"], ["Alerts", `${state.actionItems.length} open`]].forEach((lines, i) =>
    out.push(toSVG(lines.map((v, j) => text(39 + 78 * i, h - 24 + (lines.length > 1 ? j * 15 - 7 : 0), v,
      { size: 12, weight: i ? 400 : 600, fill: i ? T.muted : T.ink })))));
  return out.join("\n");
}

function key() {
  const out = [toSVG([left(0, 0, "Hub rings", { size: 13, weight: 600, fill: T.ink }), left(0, 134, "Chain states", { size: 13, weight: 600, fill: T.ink })])];
  Object.keys(G.P.rings).forEach((name, i) => {
    const k = 0.5, x = 40 + i * 195, core = G.P.core * k;
    out.push(toSVG(R.hubPrims({ x, y: 60, core, outer: 38, state: name, rings: G.hubRings(name, "RUN", core, k) }, false)));
    out.push(toSVG([left(x + 48, 57, name, { size: 12, weight: 600, fill: T.ink }),
      left(x + 48, 73, ["no open work", "plan needs approval", "lit = stage reached", "needs unblock"][i])]));
  });
  [["active", "lease held"], ["idle", "no lease"], ["cooldown", "429 or rpm full"], ["offline", "no heartbeat"], ["blocked", "task failed"]].forEach(([s, note], i) => {
    const x = i * 156, link = G.arcLink({ x, y: 168 }, { x: x + 132, y: 168 }, G.P.sagHub);
    out.push(toSVG([...R.chainPrims(G.chain(link, s, { progress: 0.4 })), left(x, 202, s, { size: 12, weight: 600, fill: T.ink }), left(x, 218, note)]));
  });
  return out.join("\n");
}

const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-labelledby="t d" font-family="${T.font}">
<title id="t">Orbital telemetry reference</title>
<desc id="d">Coordinator hub in the RUNNING state with three satellites: pc-worker-1 active, openrouter-free in a 429 cooldown, node-light offline. The same state is drawn on a wide stage and in the 390 px phone shell. Sample data.</desc>
${rect(0, 0, W, H, `fill="${T.bg}"`)}
${toSVG([left(32, 44, "Orbital telemetry reference", { size: 20, weight: 600, fill: T.ink }),
    left(32, 66, "Sample data, not measurements. Both views come from one mapper and one state.", { size: 13 })])}
${g(10, 84, stage)}
${g(818, 84, phone())}
${g(32, 890, key())}
${toSVG([left(818, 960, "Orb speed follows rolling tokens/sec; the tail", { size: 13 }), left(818, 979, "behind an orb is the arc it covers in 2.4 s.", { size: 13 }),
    left(818, 1009, "Dashed ring: sub-loops waiting to be claimed.", { size: 13 }), left(818, 1039, "Satellite area follows compute tier.", { size: 13 }),
    left(818, 1069, "Dust (wide stage only) is decoration, not data.", { size: 13 })])}
</svg>
`;
fs.writeFileSync(process.argv[2] || path.join(__dirname, "orbital-reference.svg"), svg);
