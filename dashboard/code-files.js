// Turns the agents' text answers into files, and files into one .zip. Pure (tested under node).
(function (root) {
  const TYPES = { python: "py", py: "py", javascript: "js", js: "js", typescript: "ts", ts: "ts", jsx: "jsx", tsx: "tsx",
    html: "html", css: "css", json: "json", yaml: "yaml", yml: "yml", toml: "toml", sql: "sql", java: "java", c: "c", cpp: "cpp",
    csharp: "cs", cs: "cs", go: "go", rust: "rs", rs: "rs", ruby: "rb", php: "php", kotlin: "kt", swift: "swift", markdown: "md",
    md: "md", xml: "xml", svg: "svg", powershell: "ps1" };
  const KNOWN = new Set([...Object.values(TYPES), "txt", "h", "hpp", "cc", "ini", "cfg", "csv", "vue", "sh", "bat", "gradle"]);
  const PATH = String.raw`((?:[\w.@-]+[\\/])*[\w@-][\w.@-]*\.([A-Za-z0-9]{1,6}))`;
  const NOTES = /^[#>* \t_`]*HANDOFF NOTES[\s*_`]*:/im;
  const RESERVED = /^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i;

  // A path that stays inside the chosen folder on every system, or null.
  function safePath(raw) {
    const path = String(raw).trim().replace(/\\/g, "/").replace(/^(\.\/)+/, ""), parts = path.split("/");
    const bad = (p) => !p || p === "." || p === ".." || p.length > 100 || /[<>:"|?*\u0000-\u001f]/.test(p) || /[. ]$/.test(p)
      || RESERVED.test(p) || p.toLowerCase() === ".git";
    return !path || path.length > 200 || parts.length > 12 || parts.some(bad) ? null : path;
  }

  const known = (m) => m && KNOWN.has(m[2].toLowerCase()) ? m[1] : null;
  // A line that is only a file name: "**app/main.py**", "### File: main.py". A sentence that mentions
  // a file does not count, or an example of using main.py would replace main.py.
  const LINE = new RegExp(String.raw`^[\s#>*_\`-]*(?:\d+[.)]\s+)?(?:(?:new |updated )?file(?:name| name|path)?\s*:?\s*)?[*_\`]*${PATH}[*_\`:\s]*(?:\([^)]*\))?[*_\`:\s]*$`, "i");
  const named = (line) => known(LINE.exec((line || "").slice(0, 300)));
  // After the fence: "python title=app.py", "python:app.py" or just "app.py".
  const labelled = (info) => known(new RegExp(String.raw`(?:^|[\s:="'])${PATH}["']?\s*$`).exec(info.slice(0, 300)));
  // "# app.py" or "<!-- index.html -->" as the first line of the code, with nothing else on it.
  function commented(line) {
    const inner = /^\s*(?:#|\/\/|--|\/\*|<!--)\s*(?:file(?:name)?:\s*)?(\S+?)\s*(?:\*\/|-->)?\s*$/i.exec(line || "");
    return inner && named(inner[1]) === inner[1] ? inner[1] : null;
  }

  // One answer -> [{ path, text, guessed }]. guessed: the answer gave no name, so the part's name is used.
  function parse(answer, part) {
    let text = String(answer || "").replace(/\r\n/g, "\n");
    const cut = NOTES.exec(text);
    if (cut) text = text.slice(0, cut.index);
    const out = [], counts = {};
    for (const m of text.matchAll(/^=== FILE: (.+?) ===[ \t]*\n([\s\S]*?)^=== END FILE ===[ \t]*$/gm)) out.push({ path: m[1], text: m[2], guessed: false });
    if (!out.length) for (const m of text.matchAll(/^(`{3,})([^\n`]*)\n([\s\S]*?)^\1[ \t]*$/gm)) {
      const before = text.slice(0, m.index).trimEnd().split("\n").pop(), info = m[2].trim();
      const path = labelled(info) || named(before) || commented(m[3].split("\n")[0]);
      if (path) { out.push({ path, text: m[3], guessed: false }); continue; }
      const type = TYPES[info.split(/[\s:{]/)[0].toLowerCase()];
      if (!type) continue;       // Shell commands and sample output are not files.
      counts[type] = (counts[type] || 0) + 1;
      out.push({ path: `${part}${counts[type] > 1 ? "-" + counts[type] : ""}.${type}`, text: m[3], guessed: true });
    }
    return out;
  }

  // answers: [{ part, text }], earlier parts first. A later part's version of a file replaces the earlier one.
  function collect(answers) {
    const files = new Map(), refused = [];
    for (const { part, text } of answers) for (const f of parse(text, part)) {
      const path = safePath(f.path);
      if (!path) { refused.push(String(f.path).slice(0, 100)); continue; }
      const key = path.toLowerCase(), old = files.get(key);   // Windows sees A.py and a.py as one file.
      files.delete(key);
      files.set(key, { path, text: f.text, part, guessed: f.guessed, replaces: old && old.part !== part ? old.part : null });
    }
    return { files: [...files.values()], refused };
  }

  // --- .zip, uncompressed ---
  const TABLE = Array.from({ length: 256 }, (_, n) => { for (let i = 0; i < 8; i++) n = n & 1 ? (n >>> 1) ^ 0xedb88320 : n >>> 1; return n >>> 0; });
  const crc = (bytes) => { let c = 0xffffffff; for (const b of bytes) c = TABLE[(c ^ b) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
  const record = (size, fields) => {
    const v = new DataView(new ArrayBuffer(size));
    for (const [at, bytes, value] of fields) bytes === 4 ? v.setUint32(at, value, true) : v.setUint16(at, value, true);
    return new Uint8Array(v.buffer);
  };
  function zip(files) {
    const enc = new TextEncoder(), out = [], index = [];
    let at = 0;
    const day = 0x5c21;          // A fixed, valid date: 1 January 2026.
    for (const f of files) {
      const name = enc.encode(f.path), data = enc.encode(f.text), sum = crc(data);
      const shared = (o) => [[o, 2, 20], [o + 2, 2, 0x800], [o + 8, 2, day], [o + 10, 4, sum], [o + 14, 4, data.length], [o + 18, 4, data.length], [o + 22, 2, name.length]];
      const head = record(30, [[0, 4, 0x04034b50], ...shared(4)]);
      index.push(record(46, [[0, 4, 0x02014b50], [4, 2, 20], ...shared(6), [42, 4, at]]), name);
      out.push(head, name, data);
      at += 30 + name.length + data.length;
    }
    const size = index.reduce((n, b) => n + b.length, 0);
    const end = record(22, [[0, 4, 0x06054b50], [8, 2, files.length], [10, 2, files.length], [12, 4, size], [16, 4, at]]);
    return [...out, ...index, end];
  }

  const api = { safePath, parse, collect, zip };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.CodeFiles = api;
})(typeof window !== "undefined" ? window : globalThis);
