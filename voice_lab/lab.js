// The voice lab's page. Server text goes in with textContent only.
const $ = (id) => document.getElementById(id);
let info = null, stopRecording = null, abort = null;

async function call(path, body, raw, words) {
  const answer = await fetch(path, { method: body === undefined ? "GET" : "POST", body: raw || body === undefined ? body : JSON.stringify(body), headers: words ? { "X-Sample-Text": encodeURIComponent(words) } : {}, signal: raw || path !== "/speak" ? undefined : abort.signal });
  if (!answer.ok) throw new Error((await answer.json().catch(() => ({}))).detail || `error ${answer.status}`);
  return path === "/speak" ? answer : answer.json();
}
const say = (id, text, bad) => { $(id).textContent = text; $(id).className = bad ? "err" : "muted"; };
const tuning = () => ({ temperature: +$("temperature").value, steps: +$("steps").value, pitch: +$("pitch").value, effect: $("effect").value });

function shown() {
  const t = tuning();
  $("temperatureOut").textContent = t.temperature + (t.temperature < 0.2 ? " (steady)" : t.temperature > (info ? info.defaults.temperature : 0.3) + 0.3 ? " (lively, may slip)" : "");
  $("stepsOut").textContent = t.steps + (t.steps === 1 ? " (fastest)" : " (slower)");
  $("pitchOut").textContent = t.pitch + (t.pitch < 0.98 ? " (deeper, slower)" : t.pitch > 1.02 ? " (higher, faster)" : "");
}
const savedVoice = () => info.saved.find((v) => "keep:" + v.name === $("voice").value);
const source = () => (savedVoice() ? savedVoice().id : $("voice").value);

async function load(choose) {
  const start = !info;
  info = await call("/voices");
  $("model").textContent = "Voice model: " + info.model;
  $("wordsRow").hidden = !info.needs_text; $("stepsRow").hidden = info.defaults.steps === null;
  if (start) $("temperature").value = info.defaults.temperature;
  const group = (label, items) => { const g = document.createElement("optgroup"); g.label = label; g.append(...items); return g; };
  $("voice").replaceChildren(...(info.saved.length ? [group("Saved by you", info.saved.map((v) => new Option(v.name, "keep:" + v.name)))] : []),
    ...(info.builtin.length ? [group("Built in", info.builtin.map((v) => new Option(v.replace("_", " "), v)))] : []));
  if (choose) { if (choose === "sample") addSample(); $("voice").value = choose; }
  else if (!info.saved.length && info.builtin.length) $("voice").value = "alba";
  if (!info.builtin.length && !info.saved.length) say("sampleState", "This model has no voices of its own. Give it a sample here first.");
  if (!info.can_clone) { for (const id of ["record", "file", "allowed"]) $(id).disabled = true; say("sampleState", "Not available yet: the model's terms must be accepted once. See 'Your own voice' in docs/voice.md."); }
  picked();
}
function addSample() { if (![...$("voice").options].some((o) => o.value === "sample")) $("voice").prepend(new Option("My sample (not saved)", "sample")); }
function picked() {
  const v = savedVoice();
  $("removeVoice").hidden = !v; $("save").disabled = !!v;
  if (v) for (const [k, value] of Object.entries(v.tuning)) $(k).value = value;
  shown();
}

async function useSample(blob) {
  say("sampleState", "Learning the voice...");
  try {
    const { samples, rate } = await Sound.decode(blob), problem = Sound.sampleProblem(samples, rate);
    if (problem) return say("sampleState", problem, true);
    await call("/sample", Sound.wav(samples, rate), true, info.needs_text ? $("words").value : "");
    addSample(); $("voice").value = "sample"; picked();
    say("sampleState", "Ready. Press Speak below.");
  } catch (err) { say("sampleState", err.message, true); }
}
$("record").onclick = async () => {
  if (!$("allowed").checked) return say("sampleState", "Tick the box below first.", true);
  if (stopRecording) { const end = stopRecording; stopRecording = null; $("record").textContent = "Record"; return useSample(await end()); }
  try { stopRecording = await Sound.record(); $("record").textContent = "Stop recording"; say("sampleState", "Recording. Speak for 10 to 20 seconds."); }
  catch (err) { say("sampleState", "The microphone could not be used: " + err.message, true); }
};
$("file").onchange = () => {
  const file = $("file").files[0];
  if (!file) return;
  if ($("allowed").checked) useSample(file); else say("sampleState", "Tick the box below first, then choose the file again.", true);
  $("file").value = "";
};

$("speak").onclick = async () => {
  if (abort) abort.abort();
  Sound.stop();
  const mine = abort = new AbortController(), began = performance.now(), now = tuning();
  say("state", "Thinking...");
  try {
    const t = await Sound.play(await call("/speak", { source: source(), text: $("text").value, tuning: now }), info.rate, now, began, mine.signal);
    if (t.first === null) return say("state", "The model made no sound for this text.", true);
    say("state", `First sound after ${t.first.toFixed(2)} s. ${t.length.toFixed(1)} s of speech made in ${t.made.toFixed(1)} s, ${(t.length / t.made).toFixed(1)} times faster than speaking.`);
  } catch (err) { if (!mine.signal.aborted) say("state", err.message, true); }
};
$("stop").onclick = () => { if (abort) abort.abort(); Sound.stop(); say("state", "Stopped."); };
$("save").onclick = async () => {
  const name = $("name").value.trim();
  try { await call("/save", { name, source: source(), tuning: tuning(), allowed: $("allowed").checked }); await load("keep:" + name); say("saved", "Saved."); }
  catch (err) { say("saved", err.message, true); }
};
$("removeVoice").onclick = async () => {
  const v = savedVoice();
  if (!confirm(`Remove the voice ${v.name}? This cannot be undone.`)) return;
  try { await call("/remove", { name: v.name }); await load(); say("saved", "Removed."); } catch (err) { say("saved", err.message, true); }
};
$("voice").onchange = picked;
for (const id of ["temperature", "steps", "pitch"]) $(id).oninput = shown;
load().catch((err) => say("state", err.message, true));
