// A picture in the conversation is no taller than half the screen, and a
// press on it shows it large.
//
// The user, 2026-12-06: "채팅창에 이미지를 보여줄때, 세로를 기준으로 화면에
// 50퍼로 하고, 클릭하면 모달로 크게 볼 수 있게 하자". A tall picture — a
// phone screenshot, a 9:16 keyframe — was drawn at the width of the message
// and ran two screens down, with the words about it scrolled off; and there
// was no way to look at one closely.
// Not part of pytest. Run:  npm i playwright && node tests/browser/image.spec.mjs
import { chromium } from "playwright";
import http from "node:http"; import fs from "node:fs"; import path from "node:path";
import { fileURLToPath } from "node:url";
const here = path.dirname(fileURLToPath(import.meta.url));
const PAGE = fs.readFileSync(path.join(here, "../../src/scivo_harness/control_page.html"), "utf8");
const doc = (body) => `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"></head><body style="margin:0">${body}</body></html>`;
const DOT = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==", "base64");
const server = http.createServer((req, res) => {
  if (req.url.startsWith("/pic.png")) { res.writeHead(200, { "content-type": "image/png" }); res.end(DOT); return; }
  res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
  res.end(req.url.startsWith("/framed") ? doc('<iframe src="/page" style="border:0;width:440px;height:100vh;position:fixed;top:0;left:0"></iframe><div style="height:4000px"></div>') : doc(PAGE));
});
await new Promise((r) => server.listen(8808, "127.0.0.1", r));
const SHOTS = process.env.SHOTS || "";
const b = await chromium.launch({ channel: "chrome", args: ["--no-sandbox"] });
let failed = 0, ran = 0;
const check = (name, ok, got) => { ran++; console.log(`${ok ? "ok  " : "FAIL"}  ${name}` + (ok ? "" : `   got ${JSON.stringify(got)}`)); if (!ok) failed++; };
// A block that throws — a press that never lands, a thing that is not there —
// is a failed check; the blocks after it still run and the count is still said.
async function section(run) {
  try { await run(); }
  catch (e) { check("(a block of checks stopped: " + String(e.message || e).split("\n")[0].slice(0, 140) + ")", false); }
  finally { for (const c of b.contexts()) await c.close().catch(() => {}); }
}

async function open({ width = 900, height = 800, framed = false } = {}) {
  const ctx = await b.newContext({ viewport: { width, height } });
  const p = await ctx.newPage();
  p.setDefaultTimeout(4000);   // a press that cannot land says so soon
  p.on("pageerror", (e) => { console.log("FAIL  page error " + e.message); failed++; });
  await ctx.addInitScript(() => {
    if (location.pathname.startsWith("/framed")) return;
    const db = {}; const subs = new Map(); const key = (n, i) => n + "/" + i;
    window.__opened = []; window.__puts = []; window.open = (...a) => { window.__opened.push(a); return null; };
    window.__push = (n, i, d) => { (db[n] = db[n] || {})[i] = d; for (const cb of subs.get(key(n, i)) || []) cb({ id: i, ...d }); };
    window.scivo = { pid: "p", pubId: "pub", reviewer: "owner", list: async () => [], get: async (n, i) => (db[n]?.[i] ? { id: i, ...db[n][i] } : null),
      put: async (n, i, d) => { (window.__puts = window.__puts || []).push(d); return d; }, update: async () => {},
      subscribeDoc: (n, i, cb) => { const k = key(n, i); if (!subs.has(k)) subs.set(k, new Set()); subs.get(k).add(cb); cb(db[n]?.[i] ? { id: i, ...db[n][i] } : null); return () => subs.get(k).delete(cb); },
      subscribe: (n, cb) => { cb([]); return () => {}; } };
    window.scivoReady = Promise.resolve(window.scivo);
  });
  await p.goto("http://127.0.0.1:8808/" + (framed ? "framed" : "page"), { waitUntil: "load" });
  const f = framed ? p.frames().find((x) => x.url().endsWith("/page")) : p.mainFrame();
  await f.waitForFunction(() => !!window.__push); await p.waitForTimeout(800);
  // The pictures, made here: a tall one (a phone screenshot), a wide one (a
  // plot), a small one (an icon), one that is a link, and two a person attached.
  await f.evaluate(() => {
    const png = (w, h, colour) => { const c = document.createElement("canvas"); c.width = w; c.height = h; const x = c.getContext("2d"); x.fillStyle = colour; x.fillRect(0, 0, w, h);
      x.fillStyle = "#fff"; x.font = "40px sans-serif"; x.fillText(`${w}x${h}`, 20, 60); return c.toDataURL("image/png"); };
    const text = `세로로 긴 그림:\n\n![tall](${png(540, 2400, "#345")})\n\n가로로 긴 그림:\n\n![wide](${png(2400, 400, "#543")})\n\n작은 그림: ![small](${png(40, 40, "#383")})\n\n링크인 그림: [![linked](${png(300, 200, "#838")})](https://example.org/)\n\n벡터 그림: ![vector](data:image/svg+xml;base64,${btoa('<svg xmlns="http://www.w3.org/2000/svg" width="300" height="200"><rect width="300" height="200" fill="#268"/></svg>')})\n\n크기를 적은 그림: <img alt="sized" width="600" height="100" src="${png(540, 2400, "#662")}">\n\n다른 곳의 그림: ![remote](http://127.0.0.1:8808/pic.png)\n\n끝.`;
    const events = [{ i: 0, t: Date.now(), kind: "user", via: "web", text: "이 두 장 봐줘", images: [png(600, 1300, "#a33"), png(900, 500, "#33a")] },
                    { i: 1, t: Date.now(), kind: "assistant", text, done: true }];
    window.__push("content", "log-s1-0000", { events });
    window.__push("content", "head", { sid: "s1", rev: Date.now(), state: "live", events: 2, chunk: 20, beat: Date.now(), beat_every: 5, started: 1, project: "T", project_id: "p", model: "m" });
  });
  await p.waitForTimeout(700);
  return { p, f };
}
const pics = (f) => f.evaluate(() => {
  const r = (el) => { const x = el.getBoundingClientRect(); return { w: Math.round(x.width), h: Math.round(x.height), l: Math.round(x.left), r: Math.round(x.right) }; };
  const one = (img) => ({ alt: img.alt, ...r(img), nw: img.naturalWidth, nh: img.naturalHeight, cursor: getComputedStyle(img).cursor, linked: !!img.closest("a") });
  return { vw: innerWidth, vh: innerHeight, title: document.querySelector('.sc-md img[alt="tall"]')?.title, over: document.documentElement.scrollWidth - innerWidth,
    md: Object.fromEntries([...document.querySelectorAll(".sc-md img")].map((i) => [i.alt, one(i)])),
    thumbs: [...document.querySelectorAll(".sc-thumbs img")].map(one) };
});
const box = (f) => f.evaluate(() => {
  const el = document.querySelector(".sc-lightbox"); if (!el || !el.getBoundingClientRect().width) return null;
  const img = el.querySelector("img"); const x = img.getBoundingClientRect(); const o = el.getBoundingClientRect();
  return { src: img.src.slice(0, 40), alt: img.alt, w: Math.round(x.width), h: Math.round(x.height), l: Math.round(x.left), t: Math.round(x.top), r: Math.round(x.right), b: Math.round(x.bottom),
    nw: img.naturalWidth, nh: img.naturalHeight, over: { w: Math.round(o.width), h: Math.round(o.height) }, role: el.getAttribute("role"), vw: innerWidth, vh: innerHeight };
});
const near = (a, b, tol = 0.03) => Math.abs(a - b) <= Math.max(2, b * tol);

for (const [name, width, height] of [["desk", 900, 800], ["phone", 360, 700], ["fold cover", 280, 653]]) await section(async () => {
  const at = `${name} ${width}px`;
  const { p, f } = await open({ width, height });
  const m = await pics(f);
  const tall = m.md.tall, wide = m.md.wide, small = m.md.small;
  check(`${at}: a tall picture is no taller than half the screen`, !!tall && tall.h <= Math.ceil(m.vh * 0.5) + 1 && tall.h >= m.vh * 0.5 - 2, { tall, vh: m.vh });
  check(`${at}: and keeps its shape`, near(tall.w / tall.h, 540 / 2400), tall);
  check(`${at}: a wide picture is as wide as the message lets it be, in its shape, under half the screen`, !!wide && wide.r <= m.vw && wide.h < m.vh * 0.5 && near(wide.w / wide.h, 6), wide);
  check(`${at}: a small picture is not blown up`, small.w === 40 && small.h === 40, small);
  check(`${at}: a picture can be seen to be pressable`, tall.cursor === "zoom-in" && wide.cursor === "zoom-in", [tall.cursor, wide.cursor]);
  check(`${at}: and says what a press does`, m.title === "Show larger", m.title);
  check(`${at}: a picture whose HTML gives it another shape is drawn in its own`, near(m.md.sized.w / m.md.sized.h, 540 / 2400) && m.md.sized.h <= Math.ceil(m.vh * 0.5) + 1, m.md.sized);
  check(`${at}: attached pictures stay the small ones they were`, m.thumbs.length === 2 && m.thumbs.every((t) => t.h <= 120), m.thumbs);
  check(`${at}: nothing runs off the side`, m.over <= 0, m.over);
  if (SHOTS) await p.screenshot({ path: path.join(SHOTS, `image_${width}.png`) });

  // Pressed: large, whole, in its shape.
  check(`${at}: nothing is shown large before a press`, (await box(f)) === null);
  await f.locator('.sc-md img[alt="tall"]').click(); await p.waitForTimeout(250);
  let L = await box(f);
  check(`${at}: a press shows the picture over the whole page`, !!L && L.alt === "tall" && L.over.w === L.vw && L.over.h === L.vh && L.role === "dialog", L);
  check(`${at}: whole — inside the screen — and larger than it was in the message`, !!L && L.l >= 0 && L.t >= 0 && L.r <= L.vw && L.b <= L.vh && L.h > tall.h * 1.5, { L, was: tall.h });
  check(`${at}: in its shape`, !!L && near(L.w / L.h, 540 / 2400), L);
  check(`${at}: in the middle`, !!L && Math.abs(L.l + L.r - L.vw) <= 2, L);
  check(`${at}: its buttons are a thumb's size`, await f.evaluate(() => [...document.querySelectorAll(".sc-lightbox-bar button")].every((b) => { const r = b.getBoundingClientRect(); return r.width >= 44 && r.height >= 44 && r.right <= innerWidth; })));
  if (SHOTS) await p.screenshot({ path: path.join(SHOTS, `image_${width}_large.png`) });
  await p.keyboard.press("Escape"); await p.waitForTimeout(150);
  check(`${at}: Escape closes it`, (await box(f)) === null);
  await f.locator('.sc-md img[alt="wide"]').click(); await p.waitForTimeout(250);
  L = await box(f);
  check(`${at}: the wide one, pressed, fills the width and keeps its shape`, !!L && L.alt === "wide" && L.r <= L.vw && L.w >= L.vw * 0.85 && near(L.w / L.h, 6), L);
  await f.locator(".sc-lightbox").click({ position: { x: 5, y: 5 } }); await p.waitForTimeout(150);
  check(`${at}: a press beside the picture closes it`, (await box(f)) === null);
  await f.locator('.sc-md img[alt="tall"]').click(); await p.waitForTimeout(200);
  await f.locator(".sc-lightbox img").click(); await p.waitForTimeout(150);
  check(`${at}: a press ON the large picture leaves it open`, (await box(f)) !== null);
  await f.locator('.sc-lightbox button[aria-label="Close"]').click(); await p.waitForTimeout(150);
  check(`${at}: its close button closes it`, (await box(f)) === null);
  // A person's own attached picture.
  await f.locator(".sc-thumbs img").first().click(); await p.waitForTimeout(250);
  L = await box(f);
  check(`${at}: an attached picture is shown large the same way`, !!L && L.nw === 600 && L.nh === 1300 && L.h > 120 * 2, L);
  await p.keyboard.press("Escape"); await p.waitForTimeout(150);
  await p.context().close();
});

// Looking closely: the large picture's own size, and back.
for (const [name, width, height] of [["desk", 900, 800], ["fold cover", 280, 653]]) await section(async () => {
  const at = `${name} ${width}px`;
  const { p, f } = await open({ width, height });
  const stage = () => f.evaluate(() => { const s = document.querySelector(".sc-lightbox-stage"), i = s.querySelector("img"); const r = i.getBoundingClientRect();
    return { w: Math.round(r.width), h: Math.round(r.height), nw: i.naturalWidth, nh: i.naturalHeight, cursor: getComputedStyle(i).cursor,
      sw: s.scrollWidth, cw: s.clientWidth, sh: s.scrollHeight, ch: s.clientHeight, left: Math.round(r.left), top: Math.round(r.top) }; });
  await f.locator('.sc-md img[alt="wide"]').click(); await p.waitForTimeout(250);
  const fit = await stage();
  check(`${at}: a large picture shown smaller than it is says it can be pressed`, fit.cursor === "zoom-in" && fit.w < fit.nw, fit);
  await f.locator(".sc-lightbox img").click(); await p.waitForTimeout(200);
  let own = await stage();
  check(`${at}: pressed, it is its own size`, own.w === 2400 && own.h === 400, own);
  check(`${at}: and all of it can be reached: it starts at its left edge and the rest scrolls`, own.left >= 0 && own.sw >= 2400 && own.sw > own.cw, own);
  const end = await f.evaluate(() => { const s = document.querySelector(".sc-lightbox-stage"); s.scrollLeft = 1e6; const r = s.querySelector("img").getBoundingClientRect(); return { right: Math.round(r.right), vw: innerWidth }; });
  check(`${at}: to its right edge`, end.right <= end.vw, end);
  check(`${at}: and says a press takes it back`, own.cursor === "zoom-out", own.cursor);
  check(`${at}: the buttons stay where they were while it is scrolled`, await f.evaluate(() => { const r = document.querySelector('.sc-lightbox button[aria-label="Close"]').getBoundingClientRect(); return r.right <= innerWidth && r.left >= 0 && r.top >= 0; }));
  await f.evaluate(() => { document.querySelector(".sc-lightbox-stage").scrollLeft = 0; });
  await f.locator(".sc-lightbox img").click({ position: { x: 20, y: 20 } }); await p.waitForTimeout(200);
  const back = await stage();
  check(`${at}: pressed again, it is fitted as before`, back.w === fit.w && back.h === fit.h, { back, fit });
  await p.keyboard.press("Escape"); await p.waitForTimeout(150);
  // The tall one at its own size scrolls down, from its top.
  await f.locator('.sc-md img[alt="tall"]').click(); await p.waitForTimeout(250);
  await f.locator(".sc-lightbox img").click(); await p.waitForTimeout(200);
  own = await stage();
  check(`${at}: a tall one at its own size starts at its top and scrolls down`, own.h === 2400 && own.sh >= 2400 && own.top >= 0, own);
  await p.keyboard.press("Escape"); await p.waitForTimeout(150);
  await f.locator('.sc-md img[alt="wide"]').click(); await p.waitForTimeout(250);
  check(`${at}: a picture opened after one was enlarged starts fitted`, (await stage()).w === fit.w, await stage());
  await p.keyboard.press("Escape"); await p.waitForTimeout(150);
  // A small picture is its own size already.
  await f.locator('.sc-md img[alt="small"]').click(); await p.waitForTimeout(250);
  let sm = await stage();
  check(`${at}: a small picture is not blown up when shown large`, sm.w === 40 && sm.h === 40, sm);
  check(`${at}: and does not offer to grow`, sm.cursor !== "zoom-in", sm.cursor);
  await f.locator(".sc-lightbox img").click(); await p.waitForTimeout(150);
  sm = await stage();
  check(`${at}: a press on it changes nothing`, sm.w === 40 && sm.cursor !== "zoom-out" && (await box(f)) !== null, sm);
  await p.context().close();
});

// Looking at a picture does not move the conversation.
await section(async () => {
  const { p, f } = await open();
  const top = () => f.evaluate(() => document.getElementById("sc-log").scrollTop);
  // The tall picture, its upper part scrolled out of sight.
  await f.evaluate(() => { const log = document.getElementById("sc-log"), img = document.querySelector('.sc-md img[alt="tall"]');
    log.scrollTop += img.getBoundingClientRect().top - (log.getBoundingClientRect().top - 150); });
  await p.waitForTimeout(150);
  const was = await top();
  await f.evaluate(() => { const r = document.querySelector('.sc-md img[alt="tall"]').getBoundingClientRect(); document.elementFromPoint(r.left + 10, r.bottom - 10).click(); });
  await p.waitForTimeout(250);
  await p.keyboard.press("Escape"); await p.waitForTimeout(250);
  check("a picture half out of sight, looked at and put away, leaves the conversation where it was", (await top()) === was && was > 0, { was, now: await top() });
  await p.keyboard.press("Space"); await p.waitForTimeout(400);
  await p.keyboard.press("Escape"); await p.waitForTimeout(250);
  check("and so does opening it with Space", (await top()) === was, { was, now: await top() });
  await p.context().close();
});

// Escape, with a picture up, puts the picture away and does not stop the turn.
await section(async () => {
  const { p, f } = await open();
  await f.locator('.sc-md img[alt="tall"]').click(); await p.waitForTimeout(250);
  await p.keyboard.press("Escape"); await p.waitForTimeout(250);
  const first = await f.evaluate(() => window.__puts.filter((d) => "interrupt" in d).length);
  check("Escape with a picture up stops nothing", (await box(f)) === null && first === 0, first);
  await p.keyboard.press("Escape"); await p.waitForTimeout(250);
  check("and Escape with no picture up still stops the turn", await f.evaluate(() => window.__puts.filter((d) => "interrupt" in d).length) === 1);
  await p.context().close();
});

// While a picture is up, the page behind it is out of reach.
await section(async () => {
  const { p, f } = await open();
  await f.locator('.sc-md img[alt="tall"]').click(); await p.waitForTimeout(250);
  const during = await f.evaluate(() => { const i = document.getElementById("sc-input"); i.focus(); return document.activeElement === i; });
  check("with a picture up, the message box cannot be typed in by accident", during === false, during);
  for (let i = 0; i < 6; i++) await p.keyboard.press("Tab");
  check("and Tab stays among the picture's buttons", await f.evaluate(() => !!document.activeElement?.closest(".sc-lightbox")), await f.evaluate(() => document.activeElement?.id));
  await p.keyboard.press("Escape"); await p.waitForTimeout(150);
  const after = await f.evaluate(() => { const i = document.getElementById("sc-input"); i.focus(); return document.activeElement === i; });
  check("and afterwards the message box works again", after === true, after);
  await p.context().close();
});

// A picture that is a link is still a link.
await section(async () => {
  const { p, f } = await open();
  await f.evaluate(() => { document.addEventListener("click", (e) => { if (e.target.closest("a")) e.preventDefault(); }, true); });
  await f.locator('.sc-md img[alt="linked"]').click(); await p.waitForTimeout(250);
  check("a picture that is a link is not taken over: pressing it shows nothing large", (await box(f)) === null);
  const m = await pics(f);
  check("and it does not offer to be", m.md.linked.cursor !== "zoom-in", m.md.linked.cursor);
  await p.context().close();
});

// From the keyboard.
await section(async () => {
  const { p, f } = await open();
  await f.locator('.sc-md img[alt="wide"]').focus(); await p.keyboard.press("Enter"); await p.waitForTimeout(250);
  check("a picture can be reached and opened from the keyboard", (await box(f))?.alt === "wide", await box(f));
  check("with the close button where the keyboard is", await f.evaluate(() => document.activeElement?.getAttribute("aria-label") === "Close"));
  await p.keyboard.press("Escape"); await p.waitForTimeout(150);
  check("and closing gives the place back to the picture", await f.evaluate(() => document.activeElement?.alt === "wide"));
  await p.keyboard.press("Space"); await p.waitForTimeout(250);
  check("Space opens it too", (await box(f))?.alt === "wide");
  await p.keyboard.press("Escape"); await p.waitForTimeout(150);
  check("an ordinary key on a picture opens nothing", await (async () => { await p.keyboard.press("a"); await p.waitForTimeout(150); return (await box(f)) === null; })());
  await p.context().close();
});

// The full-size file, for a frame too small to show it in.
await section(async () => {
  const { p, f } = await open();
  await f.locator('.sc-md img[alt="tall"]').click(); await p.waitForTimeout(250);
  await f.locator(".sc-lightbox").getByRole("button", { name: /new tab/i }).click(); await p.waitForTimeout(400);
  const tab = await f.evaluate(async () => { const [url, target, features] = window.__opened[0] || []; if (!url) return null;
    const blob = await (await fetch(url)).blob(); return { scheme: String(url).split(":")[0], target, features, type: blob.type, big: blob.size > 1000 }; });
  check("and the picture is still up afterwards", (await box(f))?.alt === "tall");
  check("it can be opened in a tab of its own, as the picture it is", !!tab && tab.scheme === "blob" && tab.target === "_blank" && tab.type === "image/png" && tab.big && /noopener/.test(tab.features || ""), tab);
  // A vector picture is shown large, but is not handed to a tab: opened as a
  // page of its own, an SVG runs what is in it.
  await p.keyboard.press("Escape"); await p.waitForTimeout(150);
  await f.locator('.sc-md img[alt="vector"]').click(); await p.waitForTimeout(250);
  const L = await box(f);
  check("a vector picture is shown large like any other", !!L && L.alt === "vector" && L.w === 300, L);
  await p.keyboard.press("Escape"); await p.waitForTimeout(150);
  await f.locator('.sc-md img[alt="remote"]').click(); await p.waitForTimeout(300);
  await f.locator(".sc-lightbox").getByRole("button", { name: /new tab/i }).click({ timeout: 2000 }).catch(() => {}); await p.waitForTimeout(200);
  check("a picture from another address goes to a tab by that address", await f.evaluate(() => window.__opened.at(-1)?.[0] === "http://127.0.0.1:8808/pic.png" && window.__opened.length === 2), await f.evaluate(() => window.__opened.map((o) => String(o[0]).slice(0, 40))));
  await p.keyboard.press("Escape"); await p.waitForTimeout(150);
  await f.locator('.sc-md img[alt="vector"]').click(); await p.waitForTimeout(250);
  check("but is not offered a tab of its own", await f.evaluate(() => { const b = document.getElementById("sc-lightbox-tab"); return b.hidden && b.getBoundingClientRect().width === 0; }));
  await p.context().close();
});

// In the dashboard's dock: a 440px frame.
await section(async () => {
  const { p, f } = await open({ width: 1366, height: 800, framed: true });
  const m = await pics(f);
  check("in the dock's frame, half the screen is half the FRAME", m.vw === 440 && m.md.tall.h <= Math.ceil(m.vh * 0.5) + 1, { vw: m.vw, tall: m.md.tall });
  await f.locator('.sc-md img[alt="tall"]').click(); await p.waitForTimeout(250);
  const L = await box(f);
  check("and the large picture fills the frame, not more", !!L && L.over.w === 440 && L.r <= 440 && L.h > m.md.tall.h * 1.5, L);
  // The wheel over a picture does not scroll the dashboard under the frame.
  await p.mouse.move(220, 400);
  for (let i = 0; i < 3; i++) { await p.mouse.wheel(0, 600); await p.waitForTimeout(700); }
  check("the wheel over a fitted picture does not scroll the page the frame is in", (await p.evaluate(() => scrollY)) === 0, await p.evaluate(() => scrollY));
  await f.locator(".sc-lightbox img").click(); await p.waitForTimeout(200);
  for (let i = 0; i < 8; i++) { await p.mouse.wheel(0, 900); await p.waitForTimeout(400); }
  check("nor past the end of one at its own size", (await p.evaluate(() => scrollY)) === 0 && await f.evaluate(() => document.querySelector(".sc-lightbox-stage").scrollTop > 0), await p.evaluate(() => scrollY));
  await p.context().close();
});

await b.close(); server.close();
console.log(`\n${ran - failed} of ${ran} checks passed`);
process.exit(failed ? 1 : 0);
