// Live mode: talk with the assistant. The coordinator leads the talk (live_talk.py); this page gives it the
// microphone's sound, plays his, and shows the state it is told.
(function (root) {
  const LOST_MS = 15000, LOW_BATTERY = 0.15;
  // --- pure (tested under node) -------------------------------------------------
  const TEXT = { starting: "Connecting", listening: "Listening", thinking: "Thinking", speaking: "Speaking. Talk to interrupt.", card: "Needs your hand", paused: "Paused. The microphone is off.", over: "Ended" };
  const WHY = { quiet: "Nobody spoke for a minute.", long: "You talked for half an hour.", call: "Another app or a call needs the microphone.", headphones: "The headphones were unplugged.",
    hidden: "This page went into the background.", tap: "", battery: "The battery is below 15 percent.", lost: "The connection was lost.", device: "Another device took over." };
  function line(state, why, interrupt) {
    const text = state === "speaking" && !interrupt ? "Speaking. Tap the orb to interrupt." : TEXT[state] || "";
    return why && WHY[why] ? `${WHY[why]} ${state === "paused" ? "Tap the orb to go on." : ""}`.trim() : text;
  }
  const pure = { line, WHY };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- page ---------------------------------------------------------------------
  const KEY = "liveInterrupt";
  let now = null;
  const show = () => {
    if (!now) return;
    $("liveState").textContent = line(now.state, now.why, $("liveInterrupt").checked);
    $("livePause").textContent = now.state === "paused" ? "Go on" : "Pause";
    $("liveYou").textContent = now.you; $("liveAnswer").textContent = now.answer; $("liveNote").textContent = now.note;
  };
  const tell = (message) => { if (now && now.socket && now.socket.readyState === 1) now.socket.send(JSON.stringify(message)); };

  async function mic(on) {
    const mine = now;
    if (!on) { if (mine.mic) mine.mic.close(); mine.mic = null; mine.heard = 0; return; }
    if (mine.mic || mine.opening) return;
    mine.opening = true;
    try {
      const made = await LiveMic.open((bytes, level) => {
        mine.heard = level;
        if (mine.socket && mine.socket.readyState === 1 && mine.socket.bufferedAmount < 64000) mine.socket.send(bytes);  // A slow line drops sound, never piles it up.
      }, (why) => tell({ pause: why }));
      if (now !== mine || mine.state === "paused") made.close(); else mine.mic = made;
    } finally { mine.opening = false; }
  }

  // His last sound was heard: only now does the time of silence begin.
  function whenPlayed(mine) {
    clearTimeout(mine.playing);
    mine.playing = setTimeout(() => { if (now === mine) tell({ played: true }); }, mine.player.left() * 1000 + 150);
  }

  function on(mine, m) {
    if (m.voice) mine.player.voice(m.voice);
    if (m.hush) mine.player.stop();
    if (m.done === "read") whenPlayed(mine);
    if (m.chat_id) { mine.chat = m.chat_id; Ask.show(m.chat_id); }
    if (m.you) { mine.you = m.you; mine.answer = mine.note = ""; $("liveCard").replaceChildren(); }
    if (m.answer) { mine.answer = m.answer.text; if (m.answer.card) card(mine, m.answer.message_id); }
    if (m.waiting) mine.note = m.waiting;
    if (m.error || m.deaf) mine.note = m.error || m.deaf;
    if (m.end) return over("device");
    if (m.state) {
      if (m.state === "speaking") mine.note = "";
      mine.state = m.state; mine.why = m.why || ""; mine.paused = m.state === "paused" ? mine.why : null;  // Stays so after a lost connection.
      if (m.state === "over") return over(m.why);
      mic(m.state !== "paused").catch((err) => { mine.note = err.message; show(); });
    }
    show();
  }

  async function card(mine, messageId) {
    const chat = await api(`/assistant/chats/${encodeURIComponent(mine.chat)}`), found = chat.messages.find((m) => m.message_id === messageId);
    if (now === mine && found && found.card) $("liveCard").replaceChildren(Ask.card(found, () => { $("liveCard").replaceChildren(); }));
  }

  async function join(mine) {
    const socket = await Voice.connect({
      sound: (bytes) => { if (now === mine) mine.player.push(bytes); },
      message: (m) => { if (now === mine) on(mine, m); },
      closed: () => { if (now === mine && mine.socket) again(mine); },
    });
    if (now !== mine) return socket.close();
    mine.socket = socket;
    tell({ live: { chat_id: mine.chat, interrupt: $("liveInterrupt").checked, paused: mine.paused } });
  }
  async function again(mine) {
    mine.socket = null; mine.state = "starting"; mine.why = ""; show();
    const end = Date.now() + LOST_MS;
    while (now === mine && Date.now() < end) {
      await new Promise((r) => setTimeout(r, 1000));
      try { await join(mine); return; } catch (err) {}
    }
    if (now === mine) over("lost");
  }

  async function start() {
    if (now) return;
    Voice.stop(); Voice.hold(true);
    const mine = now = { state: "starting", why: "", you: "", answer: "", note: "", heard: 0, chat: Ask.current(), player: LiveSound.player(), socket: null, mic: null };
    $("liveCard").replaceChildren(); $("live").showModal(); show();
    mine.orb = LiveOrb.run($("liveOrb"), () => ({ state: mine.state, level: mine.state === "speaking" ? mine.player.level() : mine.heard }));
    try {
      await mic(true);  // Asked for first, while the tap still counts.
      await join(mine);
      mine.lock = navigator.wakeLock && await navigator.wakeLock.request("screen").catch(() => null);
      const battery = navigator.getBattery && await navigator.getBattery().catch(() => null);
      if (battery) { mine.battery = battery; mine.low = () => { if (battery.level < LOW_BATTERY && !battery.charging) over("battery"); }; battery.addEventListener("levelchange", mine.low); mine.low(); }
    } catch (err) { if (now === mine) { over(""); $("askErr").textContent = err.message; } }
  }

  function over(why) {
    const mine = now;
    if (!mine) return;
    now = null; clearTimeout(mine.playing);
    if (mine.mic) mine.mic.close();
    mine.orb(); mine.player.close();
    if (mine.socket) mine.socket.close();
    if (mine.lock) mine.lock.release().catch(() => {});
    if (mine.battery) mine.battery.removeEventListener("levelchange", mine.low);
    if ($("live").open) $("live").close();
    Voice.hold(false);
    $("askErr").textContent = WHY[why] ? `Live mode ended: ${WHY[why]}` : "";
    loadAsk();
  }

  const press = () => { if (!now) return; LiveSound.context(); tell(now.state === "paused" ? { resume: true } : { stop: true }); };
  $("liveOrb").onclick = press;
  $("livePause").onclick = () => { if (now) { LiveSound.context(); tell(now.state === "paused" ? { resume: true } : { pause: "tap" }); } };
  $("liveEnd").onclick = () => over("");
  $("live").addEventListener("close", () => over(""));
  $("liveInterrupt").checked = localStorage.getItem(KEY) !== "0";
  $("liveInterrupt").onchange = () => { localStorage.setItem(KEY, $("liveInterrupt").checked ? "1" : "0"); if (now) tell({ interrupt: $("liveInterrupt").checked }); show(); };
  $("askLive").onclick = start;
  // A phone's browser stops the microphone when it goes into the background, so say so instead of seeming to listen.
  document.addEventListener("visibilitychange", () => { if (now && document.hidden) tell({ pause: "hidden" }); });
  // For talking there is the phone; on a PC you type.
  const phone = matchMedia("(hover: none) and (pointer: coarse)");
  root.Live = { offer(ears) { $("askLive").hidden = !(ears && phone.matches); return ears || !phone.matches ? "" : " To talk, switch on listening in Agent Worker, step 7."; }, on: () => !!now };
})(typeof window !== "undefined" ? window : globalThis);
