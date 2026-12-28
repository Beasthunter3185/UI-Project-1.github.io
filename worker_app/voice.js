// The Voice section of the panel. A choice here is stored at once, apart from the Save button.
(function () {
  function stateText(s) {
    const v = s.speech;
    if (!v.voices.length) return "No saved voice yet. Make one in the voice lab: docs/voice.md.";
    if (!v.voices.some((x) => x.ready)) return "The program for your saved voices is not set up on this PC: docs/voice.md.";
    if (!v.voice) return "Off.";
    if (!s.choices.paired) return "Starts once this PC is connected (step 3).";
    return v.ready ? "Ready to speak." : v.text || "Starting.";
  }
  function earsText(s) {
    const e = s.speech.ears;
    if (!e.there) return "The program that listens is not set up on this PC: docs/voice.md.";
    if (!e.on) return "Off. It uses the processor and about 1 GB of memory, and hears only while live mode is open on your phone.";
    if (!s.choices.paired) return "Starts once this PC is connected (step 3).";
    return e.ready ? "Ready to listen." : e.text || "Starting.";
  }
  if (typeof module !== "undefined" && module.exports) { module.exports = { stateText, earsText }; return; }

  const $ = (id) => document.getElementById(id);
  let last = "";
  window.Panel.drawVoice = (s) => {
    $("voiceState").textContent = stateText(s); $("earsState").textContent = earsText(s);
    $("ears").checked = s.speech.ears.on; $("ears").disabled = !s.speech.ears.there;
    const v = s.speech, now = JSON.stringify([v.voices, v.voice]);
    if (now === last) return;
    last = now;
    $("voice").replaceChildren(new Option("none", ""), ...v.voices.map((x) => { const o = new Option(x.ready ? x.name : `${x.name} (program missing)`, x.name); o.disabled = !x.ready; return o; }));
    $("voice").value = v.voice;
    $("voice").disabled = !v.voices.some((x) => x.ready);
  };
  $("ears").onchange = () => window.Panel.act($("ears"), "/voice/hear", { on: $("ears").checked });
  $("voice").onchange = async () => { if (!await window.Panel.act($("voice"), "/voice/speak", { voice: $("voice").value })) last = ""; };
})();
