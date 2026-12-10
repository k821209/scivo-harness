// A picture the session reduced for the conversation opens at the size it
// was made.
//
// The user, 2026-12-10, after zooming into a picture in the chat: "이미지가
// 화질이 떨어져보이던데 원 이미지가 화질이 낮은건가". What the page had was the
// copy in the conversation's document — at most 1400 px — however far it was
// zoomed. The session now stores the file where a video goes and the
// reference's title says where: `"scivo-original:media/<id>.jpg 4000x3000"`.
// Pressed, the picture is shown from the copy at once and from the file when
// it has loaded; the conversation itself never asks for the file.
// Not part of pytest. Run:  npm i playwright && node tests/browser/full_size.spec.mjs
import { chromium } from "playwright";
import http from "node:http"; import fs from "node:fs"; import path from "node:path";
import { fileURLToPath } from "node:url";
const here = path.dirname(fileURLToPath(import.meta.url));
const PAGE = fs.readFileSync(path.join(here, "../../src/scivo_harness/control_page.html"), "utf8");
const doc = (body) => `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"></head><body style="margin:0">${body}</body></html>`;
const hits = {};                       // how many times each file was fetched
const server = http.createServer((req, res) => {
  const u = new URL(req.url, "http://x");
  if (u.pathname === "/file") {        // the stored file: a picture of the size asked for, after a wait
    hits[u.search] = (hits[u.search] || 0) + 1;
    if (u.searchParams.get("missing")) { res.writeHead(404).end(); return; }
    const w = u.searchParams.get("w") || 4000, h = u.searchParams.get("h") || 3000;
    setTimeout(() => { res.writeHead(200, { "content-type": "image/svg+xml", "cache-control": "no-store" });
      res.end(`<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}"><rect width="${w}" height="${h}" fill="#264"/></svg>`); }, Number(u.searchParams.get("wait") || 0));
    return;
  }
  res.writeHead(200, { "content-type": "text/html; charset=utf-8" }); res.end(doc(PAGE));
});
await new Promise((r) => server.listen(8811, "127.0.0.1", r));
const b = await chromium.launch({ channel: "chrome", args: ["--no-sandbox"] });
let failed = 0, ran = 0;
const check = (name, ok, got) => { ran++; console.log(`${ok ? "ok  " : "FAIL"}  ${name}` + (ok ? "" : `   got ${JSON.stringify(got)}`)); if (!ok) failed++; };
async function section(run) {
  try { await run(); }
  catch (e) { check("(a block of checks stopped: " + String(e.message || e).split("\n")[0].slice(0, 160) + ")", false); }
  finally { for (const c of b.contexts()) await c.close().catch(() => {}); }
}
// The stand-in host. `mediaUrl` is what the dashboard gives the page: a path
// under media/ in, an address out. `host` says which host this is.
async function open({ width = 900, height = 800, host = "new" } = {}) {
  const ctx = await b.newContext({ viewport: { width, height } });
  const p = await ctx.newPage(); p.setDefaultTimeout(4000);
  p.on("pageerror", (e) => { console.log("FAIL  page error " + e.message); failed++; });
  await ctx.addInitScript((host) => {
    const db = {}; const subs = new Map(); const key = (n, i) => n + "/" + i;
    window.__opened = []; window.__asked = []; window.open = (...a) => { window.__opened.push(a); return null; };
    window.__push = (n, i, d) => { (db[n] = db[n] || {})[i] = d; for (const cb of subs.get(key(n, i)) || []) cb({ id: i, ...d }); };
    window.scivo = { pid: "p", pubId: "pub", reviewer: "owner", list: async () => [], get: async (n, i) => (db[n]?.[i] ? { id: i, ...db[n][i] } : null),
      put: async (n, i, d) => d, update: async () => {},
      subscribeDoc: (n, i, cb) => { const k = key(n, i); if (!subs.has(k)) subs.set(k, new Set()); subs.get(k).add(cb); cb(db[n]?.[i] ? { id: i, ...db[n][i] } : null); return () => subs.get(k).delete(cb); },
      subscribe: (n, cb) => { cb([]); return () => {}; } };
    if (host === "new") window.scivo.mediaUrl = async (path) => {
      window.__asked.push(path);
      if (path.includes("late-no")) { await new Promise((r) => setTimeout(r, 900)); throw new Error("storage: object not found"); }
      if (path.includes("refused")) throw new Error("storage: object not found");
      if (path.includes("slow")) return "/file?w=4000&h=3000&wait=1200";
      if (path.includes("broken")) return "/file?missing=1";
      return "/file?w=4000&h=3000&wait=250";
    };
    window.scivoReady = Promise.resolve(window.scivo);
  }, host);
  await p.goto("http://127.0.0.1:8811/page", { waitUntil: "load" });
  await p.waitForFunction(() => !!window.__push); await p.waitForTimeout(600);
  await p.evaluate(() => {
    const png = (w, h, colour) => { const c = document.createElement("canvas"); c.width = w; c.height = h; const x = c.getContext("2d"); x.fillStyle = colour; x.fillRect(0, 0, w, h); return c.toDataURL("image/png"); };
    const pic = (alt, colour, title) => `![${alt}](${png(1400, 1050, colour)}${title ? ` "${title}"` : ""})`;
    const text = [pic("field", "#345", "scivo-original:media/aaaa1111.jpg 4000x3000"), pic("plain", "#543"),
      pic("refused", "#353", "scivo-original:media/refused.jpg 4000x3000"), pic("slow", "#535", "scivo-original:media/slow.jpg 4000x3000"),
      pic("broken", "#355", "scivo-original:media/broken.png"), pic("elsewhere", "#553", "scivo-original:../../secrets/key.png 10x10"),
      pic("captioned", "#333", "a caption someone wrote"), pic("unmeasured", "#373", "scivo-original:media/unmeasured.png"), pic("late-no", "#377", "scivo-original:media/late-no.jpg 4000x3000"),
      `[${pic("linked", "#733", "scivo-original:media/linked.jpg 4000x3000")}](https://example.org/)`].join("\n\n");
    window.__push("content", "log-s1-0000", { events: [{ i: 0, t: Date.now(), kind: "assistant", text, done: true }] });
    window.__push("content", "head", { sid: "s1", rev: Date.now(), state: "live", events: 1, chunk: 20, beat: Date.now(), beat_every: 5, started: 1, project: "T", project_id: "p", model: "m" });
  });
  await p.waitForTimeout(600);
  return p;
}
const press = async (p, alt) => { await p.locator(`.sc-md img[alt="${alt}"]`).scrollIntoViewIfNeeded(); await p.locator(`.sc-md img[alt="${alt}"]`).click(); await p.waitForTimeout(80); };
const shut = async (p) => { await p.locator("#sc-lightbox-close").click(); await p.waitForTimeout(80); };
const up = (p) => p.evaluate(() => { const img = document.querySelector("#sc-lightbox-img"); const note = document.querySelector("#sc-lightbox-note");
  const r = (el) => { const x = el.getBoundingClientRect(); return { w: Math.round(x.width), h: Math.round(x.height), l: Math.round(x.left), r: Math.round(x.right) }; };
  return { hidden: document.querySelector("#sc-lightbox").hidden, copy: img.src.startsWith("data:"), src: img.src.startsWith("data:") ? "data:" : img.src.replace(location.origin, ""),
    natural: [img.naturalWidth, img.naturalHeight], shown: r(img), note: note ? note.textContent : null, error: !!note && note.classList.contains("error"),
    grow: document.querySelector("#sc-lightbox").classList.contains("can-grow"), actual: document.querySelector("#sc-lightbox").classList.contains("actual"),
    tab: !document.querySelector("#sc-lightbox-tab").hidden, asked: [...window.__asked], vw: innerWidth, over: document.documentElement.scrollWidth - innerWidth,
    bar: [...document.querySelectorAll(".sc-lightbox-bar button")].filter((x) => !x.hidden).map(r), noteBox: note ? r(note) : null }; });

// The conversation shows the copy and asks for nothing.
await section(async () => {
  const p = await open(); const before = await p.evaluate(() => ({ asked: window.__asked.length,
    titles: Object.fromEntries([...document.querySelectorAll(".sc-md img")].map((i) => [i.alt, i.title])),
    data: [...document.querySelectorAll(".sc-md img")].every((i) => i.src.startsWith("data:")) }));
  check("in the conversation every picture is the copy, and no file is asked for", before.asked === 0 && before.data, before);
  check("where the file is, is not what a pointer held over the picture says", before.titles.field === "Show larger" && before.titles.plain === "Show larger" && !/scivo-original/.test(JSON.stringify(before.titles)), before.titles);
});

// Pressed: the copy at once, then the file.
await section(async () => {
  const p = await open(); await press(p, "field"); let s = await up(p);
  check("pressed, the copy is up at once and the page says the file is coming", !s.hidden && s.copy && s.natural[0] === 1400 && /loading full size/.test(s.note) && !s.error, s);
  check("the file is asked for by the path in the reference, once", s.asked.join() === "media/aaaa1111.jpg", s.asked);
  await p.waitForTimeout(700); s = await up(p);
  check("when it has loaded, the picture is the file: 4000 px, where the copy was 1400", !s.copy && s.natural.join("x") === "4000x3000" && s.src.startsWith("/file?"), s);
  check("and the page says so, with its size", s.note === "full size · 4000×3000" && !s.error, s.note);
  check("it is fetched once — shown from what was just loaded, not downloaded again", hits["?w=4000&h=3000&wait=250"] === 1, hits);
  check("it still fits the screen until pressed", s.shown.w <= s.vw && s.grow && !s.actual, s);
  await p.locator("#sc-lightbox-img").click(); await p.waitForTimeout(150); s = await up(p);
  check("pressed again it is at its own size, which is now the file's", s.actual && s.shown.w === 4000, s.shown);
  await p.locator("#sc-lightbox-tab").click();
  check("a new tab is given the file, not the copy", (await p.evaluate(() => window.__opened[0]?.[0] || "")).includes("/file?w=4000"), await p.evaluate(() => window.__opened));
  await shut(p); await press(p, "field"); await p.waitForTimeout(500); s = await up(p);
  check("opened again, the host is not asked a second time", !s.copy && s.asked.join() === "media/aaaa1111.jpg" && s.note === "full size · 4000×3000", s);
});

// A picture that was not reduced, and titles that are not ours.
await section(async () => {
  const p = await open(); await press(p, "plain"); await p.waitForTimeout(400); let s = await up(p);
  check("a picture that is its own file says nothing and asks for nothing", s.copy && s.note === "" && s.asked.length === 0, s);
  await shut(p); await press(p, "captioned"); await p.waitForTimeout(300); s = await up(p);
  check("a title someone wrote is not taken for a place to look", s.copy && s.note === "" && s.asked.length === 0, s);
  await shut(p); await press(p, "elsewhere"); await p.waitForTimeout(300); s = await up(p);
  check("a reference to anything but a file under media/ is not asked for", s.copy && s.note === "" && s.asked.length === 0, s);
  const linked = await p.evaluate(() => { const i = document.querySelector('.sc-md img[alt="linked"]'); return { title: i.title, zoom: i.classList.contains("sc-zoom") }; });
  check("a picture that is a link stays a link, and does not carry the reference as its tooltip", !linked.zoom && !/scivo-original/.test(linked.title), linked);
});

// When the file cannot be had, the copy stays and the reason is said.
await section(async () => {
  const p = await open(); await press(p, "refused"); await p.waitForTimeout(300); let s = await up(p);
  check("a file the host will not give: the copy stays, and why is said", s.copy && s.error && s.note === "reduced copy — full size not available: storage: object not found", s);
  await shut(p); await press(p, "refused"); await p.waitForTimeout(300); s = await up(p);
  check("… and it is asked for again the next time, not remembered as gone", s.asked.join() === "media/refused.jpg,media/refused.jpg", s.asked);
  await shut(p); await press(p, "broken"); await p.waitForTimeout(500); s = await up(p);
  check("an address that does not load: the copy stays, and that is said", s.copy && s.error && /full size not available/.test(s.note), s);
  await shut(p); await press(p, "plain"); await p.waitForTimeout(200); s = await up(p);
  check("the next picture does not inherit the last one's note", s.note === "" && !s.error, s);
});

// A file that arrives after the picture was put away belongs to nobody.
await section(async () => {
  let p = await open(); await press(p, "slow"); await shut(p); await press(p, "plain"); await p.waitForTimeout(1700); let s = await up(p);
  check("a file that arrives late is not put in place of the picture now up", s.copy && s.natural[0] === 1400 && s.note === "", s);
  await p.context().close();
  p = await open(); await press(p, "late-no"); await shut(p); await press(p, "plain"); await p.waitForTimeout(1400); s = await up(p);
  check("a refusal that arrives late is not said about the picture now up", s.copy && s.note === "" && !s.error, s);
  await p.context().close();
  p = await open(); await press(p, "slow"); await shut(p); await p.waitForTimeout(1700); s = await up(p);
  check("nor put anywhere when nothing is up: the picture put away is still the copy", s.hidden && s.copy && !/^full size/.test(s.note), s);
});

// A file whose size the session could not read.
await section(async () => {
  const p = await open(); await press(p, "unmeasured"); await p.waitForTimeout(700); const s = await up(p);
  check("with no size in the reference the file is shown all the same, and no size is made up", !s.copy && s.note === "full size", s);
});

// A dashboard loaded before it could hand out an address.
await section(async () => {
  const p = await open({ host: "old" }); await press(p, "field"); await p.waitForTimeout(300); const s = await up(p);
  check("where the host cannot give an address, the copy stays and the page says what to do", s.copy && s.error && /reload the dashboard/.test(s.note), s);
});

// On the narrowest screen the note does not push the buttons off.
await section(async () => {
  const p = await open({ width: 280, height: 653 }); await press(p, "field"); await p.waitForTimeout(700); const s = await up(p);
  check("at 280px: the file is shown, the buttons are 44px and inside the screen, and nothing runs off the side", !s.copy && s.over <= 0 && s.bar.length === 2 && s.bar.every((x) => x.w >= 44 && x.h >= 44 && x.r <= s.vw) && s.noteBox.r <= s.bar[0].l, s);
  if (process.env.SHOTS) await p.screenshot({ path: path.join(process.env.SHOTS, "full_size_280.png") });
  await shut(p); await press(p, "refused"); await p.waitForTimeout(300); const long = await up(p);
  check("at 280px: a note longer than the room is cut short, and the buttons stay where they were", long.error && long.over <= 0 && long.bar.length === 2 && long.bar.every((x) => x.w >= 44 && x.r <= long.vw) && long.noteBox.r <= long.bar[0].l, long);
});

await b.close(); server.close();
console.log(`\n${ran - failed} of ${ran} checks passed`);
process.exit(failed ? 1 : 0);
