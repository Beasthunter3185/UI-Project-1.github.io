// The microphone for live mode. On only between open() and close(); its sound goes to the coordinator and nowhere else.
(function (root) {
  let loaded = null;
  // give(bytes, loudness 0 to 1). lost(why): a call, another app or unplugged headphones took it away.
  async function open(give, lost) {
    if (!navigator.mediaDevices || !window.AudioWorkletNode) throw new Error("This browser gives no microphone to this page. It needs the https address.");
    const c = LiveSound.context();
    loaded = loaded || c.audioWorklet.addModule("/live-worklet.js");
    await loaded;
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } }); }
    catch (err) { throw new Error(err.name === "NotAllowedError" ? "The microphone is not allowed for this page. Allow it in the browser's settings for this site." : "No microphone was found."); }
    const source = c.createMediaStreamSource(stream), node = new AudioWorkletNode(c, "live-mic", { numberOfOutputs: 0 }), track = stream.getAudioTracks()[0];
    node.port.onmessage = (e) => give(e.data.buffer, LiveSound.loudness(Float32Array.from(e.data, (n) => n / 32768)));
    source.connect(node);

    const outputs = async () => (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind !== "videoinput").length;
    let had = await outputs();
    const changed = async () => { const now = await outputs(); if (now < had) lost("headphones"); had = now; };
    track.onmute = () => lost("call"); track.onended = () => lost("call");
    navigator.mediaDevices.addEventListener("devicechange", changed);
    return { close() {
      navigator.mediaDevices.removeEventListener("devicechange", changed);
      track.onmute = track.onended = node.port.onmessage = null;
      source.disconnect(); track.stop();
    } };
  }
  root.LiveMic = { open };
})(window);
