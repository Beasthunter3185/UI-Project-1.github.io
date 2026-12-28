// Reads the assistant's answers aloud: the button under an answer, and the switch for every new answer.
(function (root) {
  // --- pure (tested under node) -------------------------------------------------
  // The dashboard's own server passes this address on to the relay (tunnel.py).
  const liveUrl = (where) => `${where.protocol === "https:" ? "wss:" : "ws:"}//${where.host}/live`;
  // The answer to read by itself: one that this page was waiting for a moment ago.
  function fresh(waited, chat) {
    const m = chat && chat.messages[chat.messages.length - 1];
    return m && m.role === "assistant" && m.status === "done" && waited === m.message_id ? m.message_id : null;
  }
  const pure = { liveUrl, fresh };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- page ---------------------------------------------------------------------
  let now = null, held = false, able = false, waited = null, changed = () => {}, say = () => {};
  const KEY = "readAloud";

  // One connection to the relay. Its ticket works once, so it goes in the first message and never in the address.
  async function connect(handlers) {
    const { ticket } = await post("/voice/ticket", {});
    const socket = new WebSocket(liveUrl(location));
    socket.binaryType = "arraybuffer";
    await new Promise((resolve, reject) => {
      socket.onopen = resolve;
      socket.onerror = () => reject(new Error("The voice connection could not be opened. The dashboard and the coordinator both need the update."));
    });
    socket.send(JSON.stringify({ ticket }));
    socket.onmessage = (e) => (typeof e.data === "string" ? handlers.message(JSON.parse(e.data)) : handlers.sound(e.data));
    socket.onclose = () => handlers.closed();
    return socket;
  }

  function stop() {
    if (!now) return;
    const old = now;
    now = null; old.player.close();
    if (old.socket) old.socket.close();
    changed();
  }

  async function read(chatId, messageId) {
    stop();
    const mine = now = { id: messageId, player: LiveSound.player(), socket: null };
    const over = () => { if (now === mine) stop(); };
    changed();
    try {
      const socket = await connect({
        sound: (bytes) => { if (now === mine) mine.player.push(bytes); },
        message: (m) => {
          if (m.voice) mine.player.voice(m.voice);
          if (m.error || m.end) { if (now === mine) say(m.error || m.end); over(); }
          if (m.done) { mine.done = true; setTimeout(over, mine.player.left() * 1000 + 200); }
        },
        closed: () => { if (!mine.done) over(); },
      });
      if (now !== mine) { socket.close(); return; }
      mine.socket = socket;
      socket.send(JSON.stringify({ read: { chat_id: chatId, message_id: messageId } }));
    } catch (err) { over(); say(err.message); }
  }

  // Called by the Ask tab whenever it has the newest state of a chat.
  async function follow(chatId, chat) {
    const next = fresh(waited, chat), last = chat && chat.messages[chat.messages.length - 1];
    waited = last && last.status === "pending" ? last.message_id : null;
    if (next && able && !held && $("askAloud").checked) read(chatId, next);
  }
  async function look() {
    const found = await api("/voice").catch(() => null);  // An older coordinator has none.
    const was = able;
    able = !!found && found.mouths.length > 0;
    $("askAloudRow").hidden = !found;
    const talk = Live.offer(!!found && found.ears.length > 0);
    $("askAloudNote").textContent = !found ? "" : (able ? "" : "No PC can speak now. Choose a voice in Agent Worker, step 7.") + talk;
    if (was !== able) changed();
  }
  function button(chatId, messageId) {
    if (!able) return null;
    const on = !!now && now.id === messageId, b = el("button", on ? "Stop" : "Read aloud", "aloud");
    b.setAttribute("aria-pressed", on);
    b.onclick = () => (on ? stop() : read(chatId, messageId));
    return b;
  }

  $("askAloud").checked = localStorage.getItem(KEY) === "1";
  $("askAloud").onchange = () => { localStorage.setItem(KEY, $("askAloud").checked ? "1" : "0"); if ($("askAloud").checked) LiveSound.context(); else stop(); };
  // The first tap anywhere allows sound, so that a later answer may start by itself.
  document.addEventListener("pointerdown", () => { if ($("askAloud").checked) LiveSound.context(); }, { once: true });
  root.Voice = { connect, stop, follow, look, button, hold(on) { held = on; }, state: () => [able, now && now.id], on(draw, tell) { changed = draw; say = tell; } };
})(typeof window !== "undefined" ? window : globalThis);
