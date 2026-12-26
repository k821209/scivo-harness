// The session page on a phone.
//
// Measured in the dashboard's Connect tab (2026-11-28, "모바일 폰에서 쓰기가 약간
// 불편한 느낌"): on a 360x740 screen this page's header took 68px, the waiting
// bar 78px and the key hint 36px, and with the dashboard's own bars above them
// the conversation was left 186px — 86px on a 280px-wide screen. Buttons were
// 36px tall, the placeholder wrapped to three lines in a one-line box, and
// there was no way to attach a picture without a clipboard or a drag.
// Not part of pytest. Run:  npm i playwright && node tests/browser/narrow.spec.mjs
import { chromium } from "playwright";
import fs from "node:fs";
// The page is a fragment: the dashboard it is mounted in supplies the document,
// and with it the viewport declaration a phone lays out by. Without one a
// phone browser lays the page out 980px wide and every rule here is moot.
const SOURCE = fs.readFileSync(new URL("../../src/scivo_harness/control_page.html", import.meta.url), "utf8");
const DOCUMENT = '<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head><body style="margin:0">' + SOURCE + "</body></html>";
const PAGE = "http://scivo.test/page";
const b = await chromium.launch({ channel: "chrome", args: ["--no-sandbox"] });
let failed = 0;
const check = (name, ok, got) => { console.log(`${ok ? "ok  " : "FAIL"}  ${name}` + (ok ? "" : `   got ${JSON.stringify(got)}`)); if (!ok) failed++; };

async function open(width, height, phone) {
  const ctx = await b.newContext({ viewport: { width, height }, ...(phone ? { isMobile: true, hasTouch: true } : {}) });
  const p = await ctx.newPage();
  p.on("pageerror", (e) => { console.log("FAIL  page error: " + e.message); failed++; });
  await p.addInitScript(() => {
    const db = {}; const subs = new Map(); const key = (n, i) => n + "/" + i;
    const notify = (n, i) => { for (const cb of subs.get(key(n, i)) || []) cb(db[n]?.[i] ? { id: i, ...db[n][i] } : null); };
    window.__push = (n, i, doc) => { (db[n] = db[n] || {})[i] = doc; notify(n, i); };
    window.__db = db;
    window.scivo = { pid: "p", pubId: "pub", reviewer: "owner", list: async () => [],
      get: async (n, i) => (db[n]?.[i] ? { id: i, ...db[n][i] } : null),
      put: async (n, i, data) => { (db[n] = db[n] || {})[i] = { ...(db[n][i] || {}), ...data }; return data; }, update: async () => {},
      subscribeDoc: (n, i, cb) => { const k = key(n, i); if (!subs.has(k)) subs.set(k, new Set()); subs.get(k).add(cb); cb(db[n]?.[i] ? { id: i, ...db[n][i] } : null); return () => subs.get(k).delete(cb); },
      subscribe: (n, cb) => { cb([]); return () => {}; } };
    window.scivoReady = Promise.resolve(window.scivo);
  });
  await p.route(PAGE, (route) => route.fulfill({ contentType: "text/html; charset=utf-8", body: DOCUMENT }));
  await p.goto(PAGE, { waitUntil: "load" });
  await p.waitForTimeout(1100);
  return p;
}
const QUESTION = { i: 3, kind: "question", rid: "r3", state: "pending", t: 1, questions: [{ question: "run finished, exit 0 — pick it up?", header: "background task", multiSelect: false,
  options: [{ label: "Pick it up", description: "start a turn on it now" }, { label: "Not now", description: "leave it" }] }] };
const APPROVAL = { i: 4, kind: "approval", rid: "r4", state: "pending", t: 1, tool: "Bash", detail: "rm -rf build/" };
async function seed(p, waiting, extra = []) {
  await p.evaluate(({ waiting, extra }) => {
    const events = [{ i: 0, kind: "user", via: "web", text: "진행확인", t: 1 },
      { i: 1, kind: "tool", name: "#1 12:00:00 Bash", detail: "done in 1.0s", t: 1 },
      { i: 2, kind: "assistant", done: true, text: "확인했습니다. **결과**는 다음과 같습니다.\n\n| 항목 | v60 | v61 |\n|---|---|---|\n| 유전자 모델 수 | 38,412 | 39,077 |\n\n```bash\npython scripts/summarize_annotation.py --gff out/v61/final.gff3 --genome ref/genome.fa --threads 32\n```", t: 1 },
      ...extra];
    window.__push("content", "log-s1-0000", { events });
    window.__push("content", "head", { sid: "s1", rev: 1, state: "live", events: events.length, chunk: 20, beat: Date.now(), started: 1,
      project: "CRE_genemodel_with_a_long_name", project_id: "p", model: "claude-opus-5-5", beat_every: 5, waiting });
  }, { waiting, extra });
  await p.waitForTimeout(700);
}
const measure = (p) => p.evaluate(() => {
  const r = (id) => { const el = typeof id === "string" ? document.querySelector(id) : id; if (!el) return null; const b = el.getBoundingClientRect(); return { h: Math.round(b.height), w: Math.round(b.width), top: Math.round(b.top), bottom: Math.round(b.bottom), shown: getComputedStyle(el).display !== "none" && b.height > 0 }; };
  const input = document.querySelector("#sc-input");
  return { vw: innerWidth, vh: innerHeight, head: r(".sc-head"), log: r("#sc-log"), foot: r(".sc-foot"), hint: r(".sc-hint"), waiting: r("#sc-waiting"), asks: r("#sc-asks"), asksHead: r("#sc-asks-head"),
    send: r("#sc-send"), stop: r("#sc-stop"), attach: r("#sc-attach"), input: r("#sc-input"), answer: r(".sc-btns .sc-btn, .sc-approval .sc-btn"),
    placeholder: input.placeholder, inputFont: getComputedStyle(input).fontSize, inputClipped: input.scrollHeight > input.clientHeight + 2,
    waitingText: [...document.querySelectorAll("#sc-waiting span")].filter((s) => getComputedStyle(s).display !== "none").map((s) => s.textContent).join("|"),
    asksText: [...document.querySelectorAll("#sc-asks-head span")].filter((s) => getComputedStyle(s).display !== "none").map((s) => s.textContent).join("|"),
    overflowX: document.documentElement.scrollWidth - document.documentElement.clientWidth,
    overscroll: getComputedStyle(document.querySelector("#sc-log")).overscrollBehaviorY };
});

for (const [name, width, height] of [["a 360px phone", 360, 740], ["a 280px cover screen", 280, 653]]) {
  const p = await open(width, height, true);
  await seed(p, [{ i: 3, kind: "question" }], [QUESTION]);
  const m = await measure(p);
  check(`${name}: the header is one line`, m.head.h <= 60, m.head);
  check(`${name}: the key hint is not shown — a phone has no Shift+Enter`, !m.hint.shown, m.hint);
  // The card is held over the message box (2026-12-26): its first line is one
  // line, the tray is under half the screen, and the conversation keeps a
  // third of it — most of it again once the tray is folded to that line.
  check(`${name}: the tray's first line is one line and says the session waits`, m.asksHead.h <= 46 && m.asksText === "Waiting for you — tap to hide ▾", [m.asksHead, m.asksText]);
  check(`${name}: the tray is under half the screen and the conversation keeps a third`, m.asks.h <= 0.46 * m.vh && m.log.h >= 0.3 * m.vh, [m.asks.h, m.log.h, m.vh]);
  check(`${name}: no bar points at a card that is right there`, !m.waiting.shown, m.waiting);
  await p.locator("#sc-asks-head").tap(); await p.waitForTimeout(300);
  const folded = await measure(p);
  check(`${name}: folded, it is one line that says what is needed`, folded.asks.h <= 52 && folded.asksText === "▴ Answer needed — tap to show", [folded.asks, folded.asksText]);
  check(`${name}: and the conversation gets most of the page`, folded.log.h >= 0.6 * folded.vh, [folded.log.h, folded.vh]);
  await p.locator("#sc-asks-head").tap(); await p.waitForTimeout(300);
  check(`${name}: everything a thumb presses is at least 44px tall`, [m.send, m.stop, m.attach, m.answer].every((x) => x && x.h >= 44) && m.input.h >= 44, [m.send, m.stop, m.attach, m.answer, m.input]);
  check(`${name}: the message box is 16px, which is what keeps iOS from zooming the page`, m.inputFont === "16px", m.inputFont);
  check(`${name}: the placeholder fits its one line`, m.placeholder === "Message…" && !m.inputClipped, [m.placeholder, m.inputClipped]);
  check(`${name}: nothing runs off the side`, m.overflowX <= 0, m.overflowX);
  check(`${name}: the bottom of the page is the bottom of the screen`, m.foot.bottom === m.vh, [m.foot.bottom, m.vh]);
  await p.close();
}

// The card is on the screen however much was said after it, and comes back from a fold.
{
  const p = await open(360, 740, true);
  const filler = Array.from({ length: 30 }, (_, j) => ({ i: 10 + j, kind: "status", text: `event ${j}`, t: 1 }));
  await seed(p, [{ i: 3, kind: "question" }], [QUESTION, ...filler]);
  const onScreen = () => p.evaluate(() => { const c = document.querySelector("#sc-asks .sc-approval").getBoundingClientRect(); return c.height > 0 && c.top >= 0 && c.top < innerHeight; });
  check("thirty events later the card is still on the screen", (await onScreen()) === true);
  await p.locator("#sc-asks-head").tap(); await p.waitForTimeout(300);
  check("folded, the card is put away", (await onScreen()) === false);
  await p.locator("#sc-asks-head").tap(); await p.waitForTimeout(300);
  check("tapping the line again brings the card back", (await onScreen()) === true);
  await p.close();
}
// What is being waited for, and how many.
{
  const p = await open(360, 740, true);
  await seed(p, [{ i: 4, kind: "approval" }, { i: 3, kind: "question" }], [QUESTION, APPROVAL]);
  const m = await measure(p);
  check("two cards are counted", m.asksText === "Waiting for you (2) — tap to hide ▾", m.asksText);
  await p.locator("#sc-asks-head").tap(); await p.waitForTimeout(300);
  const f = await measure(p);
  check("folded, the older card is named and the other counted", f.asksText === "▴ Answer needed (+1) — tap to show", f.asksText);
  await p.close();
}
// A picture from the phone.
{
  const p = await open(360, 740, true);
  await seed(p, []);
  check("there is a button to attach a picture", (await measure(p)).attach.shown === true);
  const png = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAYAAABytg0kAAAAFElEQVR4nGP8z8Dwn4GBgYGJAQoAHxcCAnAnL9wAAAAASUVORK5CYII=", "base64");
  const chooser = await Promise.all([p.waitForEvent("filechooser", { timeout: 5000 }), p.locator("#sc-attach").tap()]).then(([c]) => c, () => null);
  check("tapping it opens the phone's own picker, for pictures, several at once", !!chooser && chooser.isMultiple() && (await p.getAttribute("#sc-file", "accept")) === "image/*");
  if (chooser) await chooser.setFiles({ name: "shot.png", mimeType: "image/png", buffer: png });
  await p.waitForTimeout(500);
  check("the picture chosen is attached to the message being written", (await p.locator(".sc-chip img").count()) === 1);
  // A browser does not announce a second choice of the same file unless the
  // field was emptied after the first.
  check("the field is emptied, so the same picture can be chosen again", (await p.evaluate(() => document.querySelector("#sc-file").value)) === "");
  await p.setInputFiles("#sc-file", { name: "shot.png", mimeType: "image/png", buffer: png });
  await p.waitForTimeout(500);
  check("a second one is added beside the first", (await p.locator(".sc-chip img").count()) === 2);
  await p.locator("#sc-input").fill("이 화면 확인"); await p.locator("#sc-send").tap(); await p.waitForTimeout(500);
  const sent = await p.evaluate(() => Object.entries(window.__db.responses || {}).filter(([k]) => k.startsWith("inbox-")).map(([, v]) => ({ text: v.text, images: (v.images || []).length })));
  check("and goes with the message", sent.length === 1 && sent[0].text === "이 화면 확인" && sent[0].images === 2, sent);
  await p.close();
}
// A flick past the end of the log does not scroll the dashboard this page sits in.
{
  const p = await open(360, 740, true);
  check("the log keeps its own overscroll", (await measure(p)).overscroll === "contain");
  await p.close();
}
// A wide screen with a mouse is as it was.
{
  const p = await open(1000, 800, false);
  await seed(p, [{ i: 3, kind: "question" }], [QUESTION]);
  const m = await measure(p);
  check("wide: the key hint is there", m.hint.shown === true, m.hint);
  check("wide: the tray's first line is the full sentence", m.asksText.startsWith("The session is waiting for you.") && m.asksText.includes("may not act on what you type"), m.asksText);
  check("wide: the placeholder says what the box takes", m.placeholder.includes("/ for commands") && m.placeholder.includes("paste or drop an image"), m.placeholder);
  check("wide: no attach button — paste and drop are there", m.attach.shown === false, m.attach);
  check("wide: the header keeps its two lines", m.head.h >= 60, m.head);
  check("wide: buttons keep their size", m.send.h < 44, m.send);
  await p.close();
}
await b.close();
console.log(failed ? `\n${failed} FAILED` : "\nall passed");
process.exit(failed ? 1 : 0);
