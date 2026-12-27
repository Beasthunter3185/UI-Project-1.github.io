// Sign-in and passkeys: confirms risky changes, and the section for it in the Settings tab.
(function (root) {
  const toBytes = (text) => Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
  const toText = (buffer) => btoa(String.fromCharCode(...new Uint8Array(buffer))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  // The browser wants bytes where the server's JSON has text.
  function forBrowser(options) {
    const out = { ...options, challenge: toBytes(options.challenge) };
    if (options.user) out.user = { ...options.user, id: toBytes(options.user.id) };
    for (const list of ["excludeCredentials", "allowCredentials"])
      if (options[list]) out[list] = options[list].map((c) => ({ ...c, id: toBytes(c.id) }));
    return out;
  }
  function forServer(credential) {
    const response = {};
    for (const part of ["clientDataJSON", "attestationObject", "authenticatorData", "signature", "userHandle"])
      if (credential.response[part]) response[part] = toText(credential.response[part]);
    return { id: credential.id, rawId: toText(credential.rawId), type: credential.type, response, clientExtensionResults: {} };
  }
  const reason = (err) => (["NotAllowedError", "AbortError"].includes(err.name) ? "Not confirmed, so nothing was changed."
    : err.name === "InvalidStateError" ? "This device already has a passkey here."
    : String(err.message).replace(/^\d+: \{"detail": ?"(.*)"\}$/, "$1"));
  function deviceName(agent) {
    const kinds = [[/iPhone/, "iPhone"], [/iPad/, "iPad"], [/Android/, "Android"], [/Windows/, "Windows PC"], [/Mac/, "Mac"]];
    return (kinds.find(([test]) => test.test(agent)) || [0, "Device"])[1];
  }

  const pure = { toBytes, toText, forBrowser, forServer, reason, deviceName };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- browser only ------------------------------------------------------------
  let state = { mode: "local" };
  const send = async (path, body) => {
    const res = await fetch("/signin" + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
    const reply = await res.json().catch(() => ({}));
    if (!res.ok) throw Object.assign(new Error(reply.detail || `Error ${res.status}`), { status: res.status });
    return reply;
  };

  let asking = null;  // One prompt at a time, shared by everything that waits for it.
  function confirmPasskey() {
    asking = asking || (async () => {
      const options = await send("/verify/options");
      const credential = await navigator.credentials.get({ publicKey: forBrowser(options) });
      state = await send("/verify", { credential: forServer(credential) });
      draw();
    })().catch((err) => { throw new Error(reason(err)); }).finally(() => { asking = null; });
    return asking;
  }

  const say = (text, bad) => { $("siMsg").textContent = text; $("siMsg").className = bad ? "err" : "muted"; };
  function button(label, work) {
    const b = el("button", label);
    b.onclick = async () => {
      b.disabled = true; say("");
      try { await work(); draw(); } catch (err) { say(reason(err), true); }
      b.disabled = false;
    };
    return b;
  }
  const withPasskey = async (work) => {  // Ask only if the last confirmation has run out.
    try { return await work(); } catch (err) { if (err.status !== 428) throw err; }
    await confirmPasskey();
    return work();
  };

  async function addPasskey() {
    const code = $("siCode").value.trim();
    const options = code ? await send("/register/options", { code }) : await withPasskey(async () => {
      if (!state.verified_seconds) throw Object.assign(new Error(""), { status: 428 });
      return send("/register/options");
    });
    const credential = await navigator.credentials.create({ publicKey: forBrowser(options) });
    state = await send("/register", { credential: forServer(credential), label: deviceName(navigator.userAgent) });
    $("siCode").value = "";
    say("Passkey added.");
  }

  function draw() {
    $("account").hidden = state.mode !== "signin";
    if (state.mode !== "signin") return;
    $("accountState").textContent = state.passkeys.length === 1 ? "1 passkey" : `${state.passkeys.length} passkeys`;
    $("siUser").textContent = `Signed in as ${state.user}, through Tailscale.`;
    const rows = state.passkeys.map((p) => {
      const line = row(p.label, `added ${new Date(p.created_at * 1000).toLocaleDateString()}`, "",
        p.last_used_at ? `last used ${new Date(p.last_used_at * 1000).toLocaleString()}` : "not used yet");
      line.append(button("Remove", async () => {
        if (!confirm(`Remove the passkey "${p.label}"?`)) return;
        state = await withPasskey(() => send("/remove", { credential_id: p.credential_id }));
      }));
      return line;
    });
    $("siKeys").replaceChildren(...(rows.length ? rows : [el("p", "No passkey yet. On the coordinator machine, run: python dashboard/admin.py passkey-code. Then enter the code here.", "err")]));
    if (!rows.length) $("account").open = true;
  }

  function build() {
    const label = el("label", "Setup code (for a new device) "), input = el("input");
    input.id = "siCode"; input.autocomplete = "off"; input.maxLength = 20; label.append(input);
    const fields = el("div", null, "fields"), actions = el("div", null, "row"), msg = el("div", null, "muted"), keys = el("div");
    keys.id = "siKeys"; msg.id = "siMsg"; msg.setAttribute("role", "status");
    fields.append(label);
    actions.append(button("Add a passkey on this device", addPasskey),
      button("Get a code for another device", async () => {
        const made = await withPasskey(() => send("/code"));
        say(`Code: ${made.code}. Enter it on the other device within 10 minutes.`);
      }),
      button("Lock now", async () => { state = await send("/lock"); say("Locked. The next risky change asks for your passkey."); }));
    const user = el("p", null, "muted"); user.id = "siUser";
    $("account").append(user, el("p", "Risky changes ask for your passkey, then not again for 5 minutes: approving plans and roles, keys, repos, settings and publishing.", "muted"),
      keys, fields, actions, msg);
  }

  root.confirmPasskey = confirmPasskey;
  build();
  fetch("/signin").then((r) => r.json()).then((s) => { state = s; draw(); }).catch(() => {});
})(typeof window !== "undefined" ? window : globalThis);
