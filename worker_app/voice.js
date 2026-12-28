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
  if (typeof module !== "undefined" && module.exports) { module.exports = { stateText }; return; }

  const $ = (id) => document.getElementById(id);
  let last = "";
  window.Panel.drawVoice = (s) => {
    $("voiceState").textContent = stateText(s);
    const v = s.speech, now = JSON.stringify([v.voices, v.voice]);
    if (now === last) return;
    last = now;
    $("voice").replaceChildren(new Option("none", ""), ...v.voices.map((x) => { const o = new Option(x.ready ? x.name : `${x.name} (program missing)`, x.name); o.disabled = !x.ready; return o; }));
    $("voice").value = v.voice;
    $("voice").disabled = !v.voices.some((x) => x.ready);
  };
  $("voice").onchange = async () => { if (!await window.Panel.act($("voice"), "/voice/speak", { voice: $("voice").value })) last = ""; };
})();
