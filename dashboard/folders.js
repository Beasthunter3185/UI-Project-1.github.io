// "Choose folder" on this device, through the browser's own folder picker (Chrome and Edge on a computer).
(function (root) {
  // --- pure (tested under node) -------------------------------------------------
  // What a repo's own git files say: its GitHub address and main branch. Never a token stored in the address.
  function gitFacts(config, originHead, head) {
    const remote = /\[remote "origin"\]([^[]*)/.exec(config || ""), url = remote && /^\s*url\s*=\s*(\S+)/m.exec(remote[1]);
    const hub = url && /^(?:https?:\/\/(?:[^@/]+@)?|ssh:\/\/git@|git@)github\.com[/:]([\w.-]+)\/([\w.-]+?)(?:\.git)?\/?$/i.exec(url[1]);
    const branch = /refs\/remotes\/origin\/(\S+)/.exec(originHead || "") || /refs\/heads\/(\S+)/.exec(head || "");
    return { url: hub ? `https://github.com/${hub[1]}/${hub[2]}` : "", branch: branch ? branch[1] : "main" };
  }
  const shortName = (folder) => folder.toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^[-_]+/, "").slice(0, 40).replace(/-+$/, "");

  const pure = { gitFacts, shortName };
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // --- browser only ------------------------------------------------------------
  const supported = typeof window.showDirectoryPicker === "function";
  const WHY_NOT = "This browser cannot open a folder. Chrome or Edge on a computer can, at the dashboard's https address.";

  // The browser keeps the chosen folder for this site only; the coordinator never learns about it.
  function shelf(mode, work) {
    return new Promise((resolve, reject) => {
      const open = indexedDB.open("acc-folders", 1);
      open.onupgradeneeded = () => open.result.createObjectStore("kept");
      open.onerror = () => reject(open.error);
      open.onsuccess = () => {
        const ask = work(open.result.transaction("kept", mode).objectStore("kept"));
        ask.onsuccess = () => { resolve(ask.result); open.result.close(); };
        ask.onerror = () => { reject(ask.error); open.result.close(); };
      };
    });
  }
  const recall = (key) => shelf("readonly", (s) => s.get(key)).catch(() => null);
  const keep = (key, handle) => shelf("readwrite", (s) => s.put(handle, key)).catch(() => null);

  // null when the operator closes the picker.
  async function pick(id, mode) {
    if (!supported) throw new Error(WHY_NOT);
    try { return await window.showDirectoryPicker({ id, mode }); }
    catch (err) { if (err.name === "AbortError") return null; throw err; }
  }

  async function read(dir, path) {
    try {
      const parts = path.split("/"), name = parts.pop();
      for (const part of parts) dir = await dir.getDirectoryHandle(part);
      return await (await (await dir.getFileHandle(name)).getFile()).text();
    } catch (err) { return null; }
  }
  async function write(dir, path, text) {
    const parts = path.split("/"), name = parts.pop();
    for (const part of parts) dir = await dir.getDirectoryHandle(part, { create: true });
    const out = await (await dir.getFileHandle(name, { create: true })).createWritable();
    await out.write(text);
    await out.close();
  }
  // Asked again after the page was reloaded; needs a click to have just happened.
  const allowed = async (dir) => !dir.requestPermission || (await dir.requestPermission({ mode: "readwrite" })) === "granted";

  root.Folders = { ...pure, supported, WHY_NOT, pick, read, write, allowed, recall, keep };
})(typeof window !== "undefined" ? window : globalThis);
