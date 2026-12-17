// Every bubble says when it was said — the date and the time (the owner,
// 2026-12-18: "대화창에서 말풍선마다 날짜 시간이 붙어야 될 것 같아"). Every
// event has carried its time (`t`, ms) since the log was first written; the
// page drew none of it, so a conversation picked up the next morning read as
// one unbroken exchange.
// Not part of pytest. Playwright is not installed here: link a copy in for the
// run and take the link away after —
//   ln -sfn ~/.cache/scivo-playwright/node_modules tests/browser/node_modules
//   node tests/browser/when.spec.mjs ; rm tests/browser/node_modules
import { chromium } from "playwright";
const PAGE = "file://" + new URL("../../src/scivo_harness/control_page.html", import.meta.url).pathname;
const b = await chromium.launch({ channel: "chrome", args: ["--no-sandbox"] });
let failed = 0;
const check = (name, ok, got) => { console.log(`${ok ? "ok  " : "FAIL"}  ${name}` + (ok ? "" : `   got ${JSON.stringify(got)}`)); if (!ok) failed++; };

async function open(width = 420, { locale = "en-US", zone = "Asia/Seoul" } = {}) {
  const p = await b.newPage({ viewport: { width, height: 800 }, locale, timezoneId: zone });
  p.on("pageerror", (e) => { console.log("FAIL  page error: " + e.message); failed++; });
  await p.addInitScript(() => {
    const db = {}; const subs = new Map();
    const key = (n, i) => n + "/" + i;
    const notify = (n, i) => { for (const cb of subs.get(key(n, i)) || []) cb(db[n]?.[i] ? { id: i, ...db[n][i] } : null); };
    window.__push = (n, i, doc) => { (db[n] = db[n] || {})[i] = doc; notify(n, i); };
    window.__db = db;
    window.scivo = {
      pid: "p", pubId: "pub", reviewer: "owner",
      list: async () => [], get: async (n, i) => (db[n]?.[i] ? { id: i, ...db[n][i] } : null),
      put: async (n, i, data) => { (db[n] = db[n] || {})[i] = { ...(db[n][i] || {}), ...data }; return data; },
      update: async () => {},
      subscribeDoc: (n, i, cb) => { const k = key(n, i); if (!subs.has(k)) subs.set(k, new Set()); subs.get(k).add(cb); cb(db[n]?.[i] ? { id: i, ...db[n][i] } : null); return () => subs.get(k).delete(cb); },
      subscribe: (n, cb) => { cb([]); return () => {}; },
    };
    window.scivoReady = Promise.resolve(window.scivo);
  });
  await p.goto(PAGE, { waitUntil: "load" });
  await p.waitForTimeout(1100);
  return p;
}
let rev = 1;
const head = (extra) => ({ sid: "s1", rev: ++rev, state: "live", events: 2, chunk: 20, beat: Date.now(), started: 1,
  project: "T", project_id: "p", model: "m", beat_every: 5, ...extra });
const push = (p, events, h) => p.evaluate(({ events, h }) => {
  window.__push("content", "log-s1-0000", { sid: "s1", k: 0, events }); window.__push("content", "head", h);
}, { events, h });
// A date in the middle of a year: no zone puts it in another year. Seoul is
// nine hours ahead, so 05:32 UTC is 14:32 there.
const YEAR = new Date().getUTCFullYear();
const at = (minute = 32, year = YEAR) => Date.UTC(year, 5, 15, 5, minute, 0);
const flat = (s) => String(s || "").replace(/\s+/g, " ").trim();
// What one drawn event says: its whole text, its time element, its title.
const drawn = (p, i) => p.evaluate((i) => {
  const n = [...document.querySelectorAll("#sc-log > *")].filter((x) => x.tagName !== "BUTTON")[i]; if (!n) return null;
  const w = n.querySelector("time.sc-when");
  return { cls: n.className, text: n.innerText, title: n.getAttribute("title") || "", first: n.firstElementChild ? n.firstElementChild.className : "",
    via: n.querySelector(".sc-via") ? n.querySelector(".sc-via").textContent : "",
    when: w ? { text: w.textContent, iso: w.getAttribute("datetime"), title: w.getAttribute("title") || "" } : null };
}, i);

// 1. The conversation: every kind of bubble.
{
  const p = await open();
  const events = [
    { i: 0, kind: "user", via: "web", text: "표를 정리해줘", t: at(32) },
    { i: 1, kind: "assistant", text: "정리했습니다.\n\n- 하나\n- 둘", done: true, t: at(33) },
    { i: 2, kind: "user", via: "terminal", text: "터미널에서 친 말", t: at(34) },
    { i: 3, kind: "assistant", text: "아직 쓰는 중", done: false, t: at(35) },
    { i: 4, kind: "tool", name: "Bash", detail: "ls", t: at(36) },
    { i: 5, kind: "status", text: "context compacted", t: at(37) },
    { i: 6, kind: "result", turns: 3, cost: 0.0123, total: 1.5, t: at(38) },
    { i: 7, kind: "approval", rid: "r1", tool: "Bash", detail: "rm x", state: "allow", t: at(39) },
    { i: 8, kind: "question", rid: "q1", state: "answered", questions: [{ question: "어느 쪽?", header: "선택", options: [{ label: "A", description: "" }] }], answers: { "어느 쪽?": "A" }, t: at(40) },
    { i: 9, kind: "user", via: "agent", from: "발톱이", text: "에이전트의 말", t: at(41) },
    { i: 10, kind: "user", via: "web", text: "취소한 말", mid: "c1", state: "cancelled", t: at(42) },
  ];
  await push(p, events, head({ events: events.length }));
  await p.waitForTimeout(400);

  let d = await drawn(p, 0);
  check("a message typed on the page says the date and the time it was said", flat(d.via) === "you · web · 06/15, 02:32 PM", d);
  check("as a time element that carries the instant itself", !!d.when && d.when.iso === new Date(at(32)).toISOString(), d.when);
  check("whose title is the whole of it — the year and the seconds", !!d.when && d.when.title.includes(String(YEAR)) && /:32:00/.test(d.when.title), d.when);
  d = await drawn(p, 1);
  check("a reply says when it began", !!d.when && flat(d.when.text) === "06/15, 02:33 PM", d);
  check("on a small line of its own above the words, as a typed message's is", d.first.includes("sc-via") && d.text.includes("정리했습니다") && d.text.includes("하나"), d);
  const gap = await p.evaluate(() => {
    const n = document.querySelector("#sc-log .sc-assistant"), line = n.querySelector(".sc-via"), words = line.nextElementSibling;
    return { under: words.getBoundingClientRect().top - line.getBoundingClientRect().bottom, top: line.getBoundingClientRect().top - n.getBoundingClientRect().top };
  });
  check("and the words start right under it, not a paragraph's gap lower", gap.under >= 0 && gap.under <= 4 && gap.top <= 8, gap);
  d = await drawn(p, 2);
  check("a message typed at the terminal too", flat(d.via) === "you · terminal · 06/15, 02:34 PM", d);
  d = await drawn(p, 3);
  check("a reply still being written already says when it began", !!d.when && flat(d.when.text) === "06/15, 02:35 PM" && d.cls.includes("streaming"), d);
  d = await drawn(p, 4);
  check("a tool line stays one line: no time written on it", !d.when && flat(d.text) === "· Bash ls", d);
  check("and holds its time as its title", d.title.includes(String(YEAR)) && /:36:00/.test(d.title), d);
  d = await drawn(p, 5);
  check("a status line the same: nothing written, the time in its title", !d.when && flat(d.text) === "context compacted" && /:37:00/.test(d.title), d);
  d = await drawn(p, 6);
  check("the line that ends a turn says when the turn ended", flat(d.text) === "3 turns · $0.012 · $1.500 session · 06/15, 02:38 PM" && !!d.when, d);
  d = await drawn(p, 7);
  check("a card asking for approval says when it asked", !!d.when && flat(d.when.text) === "06/15, 02:39 PM" && d.text.includes("Allow Bash?"), d);
  d = await drawn(p, 8);
  check("a question card too", !!d.when && flat(d.when.text) === "06/15, 02:40 PM" && d.text.includes("어느 쪽?"), d);
  d = await drawn(p, 9);
  check("another agent's message: its name, then the time", flat(d.via) === "agent · 발톱이 · 06/15, 02:41 PM", d);
  d = await drawn(p, 10);
  check("a cancelled message: the time, then that it was cancelled", flat(d.via) === "you · web · 06/15, 02:42 PM · cancelled before the session read it", d);
  const all = await p.evaluate(() => document.getElementById("sc-log").innerText);
  check("nothing on the page reads as a broken date", !/Invalid Date|NaN/.test(all), all.slice(0, 200));
  await p.close();
}

// 2. What has no time says none; another year says which.
{
  const p = await open();
  const events = [
    { i: 0, kind: "user", via: "web", text: "시각이 없는 옛 기록" },
    { i: 1, kind: "assistant", text: "시각이 없는 답", done: true },
    { i: 2, kind: "user", via: "web", text: "시각이 아닌 숫자", t: 3 },
    { i: 3, kind: "result", turns: 1, cost: 0.01, total: 0.01 },
    { i: 4, kind: "user", via: "web", text: "작년의 말", t: at(32, YEAR - 1) },
    // Waited, and written again where the session started on it: the time it
    // was SAID, not the later one it was written again at.
    { i: 5, kind: "user", via: "web", mid: "m1", state: "moved", t: at(10) },
    { i: 6, kind: "user", via: "web", text: "기다렸던 말", mid: "m1", said: at(10), t: at(31) },
    { i: 7, kind: "tool", name: "Read", detail: "", },
  ];
  await push(p, events, head({ events: events.length }));
  await p.waitForTimeout(400);
  let d = await drawn(p, 0);
  check("an event with no time: the label as it was, no time made up", !d.when && d.via === "you · web", d);
  d = await drawn(p, 1);
  check("a reply with no time: no empty line above its words", !d.when && !d.first.includes("sc-via") && flat(d.text) === "시각이 없는 답", d);
  d = await drawn(p, 2);
  check("a number that is not a time is not drawn as 1970", !d.when && d.via === "you · web", d);
  d = await drawn(p, 3);
  check("a turn's last line with no time ends where it did", flat(d.text) === "1 turns · $0.010 · $0.010 session", d);
  d = await drawn(p, 4);
  check("a message from another year says the year", flat(d.via) === `you · web · 06/15/${YEAR - 1}, 02:32 PM`, d);
  d = await drawn(p, 6);
  check("a message that waited says when it was said, not when the session got to it", flat(d.via) === "you · web · 06/15, 02:10 PM" && d.when.iso === new Date(at(10)).toISOString(), d);
  d = await drawn(p, 7);
  check("a line with no time has no title", d.title === "", d);
  await p.close();
}

// 3. Waiting over the message box.
{
  const p = await open();
  const BASE = [{ i: 0, kind: "user", via: "web", text: "정리해줘", t: at(1) }, { i: 1, kind: "assistant", text: "하는 중", t: at(2) }];
  const queued = { i: 2, kind: "user", via: "web", text: "그리고 표도", mid: "q1", state: "queued", t: at(5) };
  await push(p, [...BASE, queued], head({ events: 3, queued: [{ mid: "q1", i: 2, text: "그리고 표도", t: at(5) }, { mid: "far", i: 99, text: "한참 위에서 친 말", t: at(3) }] }));
  await p.waitForTimeout(400);
  const tray = () => p.evaluate(() => [...document.querySelectorAll("#sc-queue .sc-wait")].map((n) => ({ via: n.querySelector(".sc-via").textContent, text: n.querySelector(".sc-wait-text").textContent })));
  let t = await tray();
  const near = t.find((r) => r.text === "그리고 표도"), far = t.find((r) => r.text === "한참 위에서 친 말");
  check("a waiting message says when it was said", !!near && flat(near.via) === "you · web · 06/15, 02:05 PM · waiting — the session reads it when this turn ends", t);
  check("and one the head lists from outside what is loaded", !!far && flat(far.via) === "you · web · 06/15, 02:03 PM · waiting — the session reads it when this turn ends", t);
  await p.fill("#sc-input", "방금 친 말"); await p.keyboard.press("Enter"); await p.waitForTimeout(200);
  t = await tray();
  const fresh = t.find((r) => r.text === "방금 친 말");
  check("one just typed says the time it was typed, before the session has it", !!fresh && /^you · web · \d\d\/\d\d, \d\d:\d\d [AP]M · sending…/.test(flat(fresh.via)), t);
  await p.close();
}

// 4. The reader's own zone and language.
{
  const events = [{ i: 0, kind: "user", via: "web", text: "hello", t: at(32) }, { i: 1, kind: "assistant", text: "hi", done: true, t: at(33) }];
  let p = await open(420, { zone: "America/New_York" });
  await push(p, events, head({})); await p.waitForTimeout(400);
  let d = await drawn(p, 0);
  check("the time is the reader's own: the same instant in New York", flat(d.via) === "you · web · 06/15, 01:32 AM", d);
  await p.close();
  p = await open(420, { locale: "ko-KR" });
  await push(p, events, head({})); await p.waitForTimeout(400);
  d = await drawn(p, 0);
  check("and in the reader's language", /06\. 15\. 오후 02:32/.test(flat(d.via)), d);
  await p.close();
}

// 5. A narrow screen: the line wraps inside the bubble.
for (const width of [360, 280]) {
  const p = await open(width);
  const events = [
    { i: 0, kind: "user", via: "web", text: "짧은 말", mid: "c", state: "cancelled", t: at(32) },
    { i: 1, kind: "assistant", text: "답", done: true, t: at(33) },
    { i: 2, kind: "result", turns: 12, cost: 1.2345, total: 123.456, error: "interrupted", t: at(34) },
  ];
  await push(p, events, head({ events: 3 })); await p.waitForTimeout(400);
  const fit = await p.evaluate(() => {
    const log = document.getElementById("sc-log");
    const over = [...log.querySelectorAll("#sc-log > *, time.sc-when")].filter((n) => n.getBoundingClientRect().right > log.getBoundingClientRect().right + 0.5).length;
    return { over, wide: log.scrollWidth - log.clientWidth, page: document.documentElement.scrollWidth - window.innerWidth };
  });
  check(`at ${width}px nothing runs past the side of the conversation`, fit.over === 0 && fit.wide <= 0 && fit.page <= 0, fit);
  await p.close();
}

await b.close();
console.log(failed ? `\n${failed} FAILED` : "\nall passed");
process.exit(failed ? 1 : 0);
