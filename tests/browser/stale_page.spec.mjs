// A tab that holds an older page than the session published finds out, and
// gets the current one.
//
// The user, 2026-12-05, three days after a fix to the message box shipped:
// "이거 그림 붙이는거 여전히 채팅창이 구석으로 밀리는데". The page the session
// had published held the fix; the tab had been opened before it and nothing
// ever told it. The dashboard reads the page's HTML once, when the tab opens.
//
// Served over http so a reload is a real one; the server decides which page
// a load gets, as the publication does. Not part of pytest.
// Run:  npm i playwright && node tests/browser/stale_page.spec.mjs
import { chromium } from "playwright";
import http from "node:http"; import fs from "node:fs"; import path from "node:path";
import { fileURLToPath } from "node:url";
const here = path.dirname(fileURLToPath(import.meta.url));
const SOURCE = fs.readFileSync(path.join(here, "../../src/scivo_harness/control_page.html"), "utf8");
const MARK = "__SCIVO_PAGE__";
const OLD = "aaaaaaaaaaaa", NEW = "bbbbbbbbbbbb";
const doc = (body) => `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"></head><body style="margin:0">${body}</body></html>`;
let served = OLD, hits = { page: 0, framed: 0 };
const server = http.createServer((req, res) => {
  if (!/^\/(empty|framed|page)$/.test(req.url)) { res.writeHead(404); return res.end(); }   // the favicon, a source map
  res.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" });
  if (req.url.startsWith("/empty")) return res.end(doc(""));
  if (req.url.startsWith("/framed")) { hits.framed++; return res.end(doc('<iframe src="/page" style="border:0;width:100vw;height:100vh"></iframe>')); }
  hits.page++;
  res.end(doc(served === "raw" ? SOURCE : SOURCE.replace(MARK, served)));
});
await new Promise((r) => server.listen(8795, "127.0.0.1", r));
const b = await chromium.launch({ channel: "chrome", args: ["--no-sandbox"] });
let failed = 0, ran = 0;
const check = (name, ok, got) => { ran++; console.log(`${ok ? "ok  " : "FAIL"}  ${name}` + (ok ? "" : `   got ${JSON.stringify(got)}`)); if (!ok) failed++; };
const head = (page) => ({ sid: "s1", rev: Date.now(), state: "live", events: 0, chunk: 20, beat: Date.now(), beat_every: 5, started: 1, project: "T", project_id: "p", model: "m", ...(page === undefined ? {} : { page }) });

async function open({ serve = OLD, first, width = 900, framed = false } = {}) {
  served = serve; hits = { page: 0, framed: 0 };
  const ctx = await b.newContext({ viewport: { width, height: 700 } });
  const p = await ctx.newPage();
  p.on("pageerror", (e) => { console.log("FAIL  page error " + e.message); failed++; });
  // The stand-in for the dashboard's client. The head lives in localStorage
  // so that it is still there for the page that comes back after a reload.
  await ctx.addInitScript(() => {
    if (!location.pathname.startsWith("/page")) return;
    const db = { content: {} }; const subs = new Map(); const key = (n, i) => n + "/" + i;
    const kept = localStorage.getItem("t-head"); if (kept) db.content.head = JSON.parse(kept);
    window.__push = (n, i, d) => { (db[n] = db[n] || {})[i] = d; if (i === "head") localStorage.setItem("t-head", JSON.stringify(d)); for (const cb of subs.get(key(n, i)) || []) cb({ id: i, ...d }); };
    window.scivo = { pid: "p", pubId: "pub", reviewer: "owner", list: async () => [], get: async (n, i) => (db[n]?.[i] ? { id: i, ...db[n][i] } : null),
      put: async (n, i, d) => d, update: async () => {},
      subscribeDoc: (n, i, cb) => { const k = key(n, i); if (!subs.has(k)) subs.set(k, new Set()); subs.get(k).add(cb); cb(db[n]?.[i] ? { id: i, ...db[n][i] } : null); return () => subs.get(k).delete(cb); },
      subscribe: (n, cb) => { cb([]); return () => {}; } };
    window.scivoReady = Promise.resolve(window.scivo);
  });
  await p.goto("http://127.0.0.1:8795/empty");
  await p.evaluate((h) => { localStorage.clear(); sessionStorage.clear(); if (h) localStorage.setItem("t-head", JSON.stringify(h)); }, first || null);
  // A page that reloads for ever interrupts its own load: for the checks to say, not for this line.
  await p.goto("http://127.0.0.1:8795/" + (framed ? "framed" : "page"), { waitUntil: "load", timeout: 10000 }).catch(() => {});
  const frame = () => (framed ? p.frames().find((x) => x.url().endsWith("/page")) : p.mainFrame());
  // A page that keeps reloading never settles: that is for the checks to say.
  const settled = () => frame().waitForFunction(() => !!window.__push, null, { timeout: 5000 }).catch(() => {});
  await settled(); await p.waitForTimeout(700);
  const say = async (h) => { await frame().evaluate((h) => window.__push("content", "head", h), h).catch(() => {}); await p.waitForTimeout(1500); await settled(); await p.waitForTimeout(500); };
  const bar = () => frame().evaluate(() => { const el = document.getElementById("sc-stale"); if (!el || el.hidden) return null;
    const r = el.getBoundingClientRect(); return { text: el.textContent, l: Math.round(r.left), r: Math.round(r.right), h: Math.round(r.height), tag: el.tagName }; }).catch(() => "no page");
  const mine = () => frame().evaluate(() => document.documentElement.innerHTML.match(/const PAGE_ID = "([^"]+)"/)?.[1]).catch(() => "no page");
  return { p, frame, say, bar, mine };
}

// A bar that cannot be pressed is a failed check, not a script that stops.
async function press(t) {
  const ok = await t.frame().locator("#sc-stale").click({ timeout: 3000 }).then(() => true, () => false);
  check("(the bar could be pressed)", ok);
  await t.p.waitForTimeout(1500);
}

// 1. The session publishes a newer page while the tab is open and nothing is being typed.
{
  const t = await open({ serve: OLD, first: head(OLD) });
  check("a page that matches what the session published does nothing", hits.page === 1 && (await t.bar()) === null, { hits, bar: await t.bar() });
  served = NEW;                           // the session restarted on a newer harness: new page under the same address,
  await t.say(head(NEW));                 // and a head that says so
  check("the tab loads the page again, once", hits.page === 2, hits);
  check("and what it holds now is the page the session published", (await t.mine()) === NEW, await t.mine());
  check("with nothing left to say about it", (await t.bar()) === null, await t.bar());
  await t.say(head(NEW));
  check("and it does not load again on the next head", hits.page === 2, hits);
  await t.p.context().close();
}

// 2. A tab opened onto an old page that is already behind — the case reported.
{
  const t = await open({ serve: OLD, first: head(NEW) });
  check("a tab that opens behind reloads once, by itself", hits.page === 2, hits);
  await t.p.waitForTimeout(2500);
  check("and when the reload brings the same old page back, it does not go round again", hits.page === 2, hits);
  const bar = await t.bar();
  check("it says so instead, on a bar that is a button", !!bar && bar.tag === "BUTTON" && /reload/i.test(bar.text), bar);
  served = NEW;
  await press(t);
  check("pressing it loads the page again", hits.page === 3 && (await t.mine()) === NEW, { hits, mine: await t.mine().catch(() => null) });
  check("and the bar is gone", (await t.bar()) === null, await t.bar());
  await t.p.context().close();
}

// 3. Something is being typed: the page is not pulled from under it.
for (const width of [900, 280]) {
  const t = await open({ serve: OLD, first: head(OLD), width });
  await t.frame().locator("#sc-input").fill("반쯤 쓴 문장");
  served = NEW; await t.say(head(NEW));
  check(`${width}px: with a message half written, the page is not reloaded`, hits.page === 1, hits);
  const bar = await t.bar();
  check(`${width}px: the bar says a newer page is ready`, !!bar && /newer/i.test(bar.text), bar);
  check(`${width}px: and is inside the screen`, !!bar && bar.l >= 0 && bar.r <= width, bar);
  check(`${width}px: with all of its words showing`, await t.frame().evaluate(() => { const el = document.getElementById("sc-stale"); return el.scrollWidth <= el.clientWidth && getComputedStyle(el).whiteSpace === "normal"; }));
  check(`${width}px: nothing runs off the side`, await t.frame().evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth) <= 0);
  check(`${width}px: what was typed is still in the box`, (await t.frame().locator("#sc-input").inputValue()) === "반쯤 쓴 문장");
  await press(t);
  check(`${width}px: pressing the bar reloads`, hits.page === 2 && (await t.mine()) === NEW, hits);
  check(`${width}px: and what was typed came with it`, (await t.frame().locator("#sc-input").inputValue()) === "반쯤 쓴 문장", await t.frame().locator("#sc-input").inputValue());
  await t.frame().locator("#sc-input").fill(""); await t.p.reload(); await t.p.waitForTimeout(900);
  check(`${width}px: once only — a later load does not bring the old words back`, (await t.frame().locator("#sc-input").inputValue()) === "", await t.frame().locator("#sc-input").inputValue());
  await t.p.context().close();
}

// 4. A picture is waiting to be sent: same.
{
  const t = await open({ serve: OLD, first: head(OLD) });
  const png = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==", "base64");
  await t.frame().locator("#sc-file").setInputFiles([{ name: "a.png", mimeType: "image/png", buffer: png }]);
  await t.p.waitForTimeout(600);
  served = NEW; await t.say(head(NEW));
  check("with a picture waiting, the page is not reloaded", hits.page === 1 && (await t.frame().locator(".sc-chip").count()) === 1, hits);
  check("and the bar says the picture will not come along", /picture/i.test((await t.bar())?.text || ""), await t.bar());
  await t.p.context().close();
}

// 5. Pages that cannot compare.
{
  let t = await open({ serve: "raw", first: head(NEW) });
  check("the file as it is on disk, with no id of its own, never reloads", hits.page === 1 && (await t.bar()) === null, { hits, bar: await t.bar() });
  await t.p.context().close();
  t = await open({ serve: OLD, first: head(undefined) });
  check("a session that names no page (an older harness) is not compared with", hits.page === 1 && (await t.bar()) === null, { hits, bar: await t.bar() });
  await t.say(head(null));
  check("nor one whose page is null", hits.page === 1 && (await t.bar()) === null, hits);
  await t.p.context().close();
}

// 6. In the dashboard's frame: the frame reloads, the dashboard around it does not.
{
  const t = await open({ serve: OLD, first: head(OLD), framed: true });
  served = NEW; await t.say(head(NEW));
  check("inside a frame, the frame loads again", hits.page === 2 && (await t.mine()) === NEW, hits);
  check("and the page around it does not", hits.framed === 1, hits);
  await t.p.context().close();
}

// 7. The bar goes away when the session and the page agree again.
{
  const t = await open({ serve: OLD, first: head(OLD) });
  await t.frame().locator("#sc-input").fill("x");
  await t.say(head(NEW));
  check("(a bar is up)", (await t.bar()) !== null);
  await t.say(head(OLD));
  check("a head that names this page again takes the bar down", (await t.bar()) === null, await t.bar());
  await t.p.context().close();
}

// 8. A browser that keeps nothing for the tab (storage refused): there is
// nowhere to note "already reloaded for that one", so it is not tried.
{
  const t = await open({ serve: OLD, first: head(OLD) });
  await t.frame().evaluate(() => { Object.defineProperty(window, "sessionStorage", { get() { throw new Error("denied"); }, configurable: true }); });
  await t.say(head(NEW));
  check("with nowhere to note a reload, the page does not reload by itself", hits.page === 1, hits);
  check("it puts the bar up", (await t.bar()) !== null, await t.bar());
  await t.p.context().close();
}

// 9. A box restored after a reload is as tall as its words.
{
  const t = await open({ serve: OLD, first: head(OLD) });
  const one = await t.frame().evaluate(() => document.getElementById("sc-input").getBoundingClientRect().height);
  await t.frame().locator("#sc-input").fill("첫 줄\n둘째 줄\n셋째 줄\n넷째 줄");
  served = NEW; await t.say(head(NEW));
  await press(t);
  const tall = await t.frame().evaluate(() => document.getElementById("sc-input").getBoundingClientRect().height);
  check("four lines brought back are shown as four lines", tall > one * 2, { one, tall });
  await t.p.context().close();
}

await b.close(); server.close();
console.log(`\n${ran - failed} of ${ran} checks passed`);
process.exit(failed ? 1 : 0);
