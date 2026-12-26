// What the session asks its owner — a tool to approve, a question to answer —
// stays over the message box until it is answered, instead of riding up the
// conversation with everything said after it (user, 2026-12-26: "채팅에서 ai 가
// 유저에게 요청하는건 채팅으로 위로 밀리지말고, 하단에 queue처럼 고정되는게
// 어떨가"). Once answered it is a line of the conversation, where it was asked.
// Not part of pytest. Run:  node tests/browser/asks.spec.mjs   (playwright on the path)
import { chromium } from "playwright";
const PAGE = "file://" + new URL("../../src/scivo_harness/control_page.html", import.meta.url).pathname;
const b = await chromium.launch({ channel: "chrome", args: ["--no-sandbox"] });
let failed = 0;
const check = (name, ok, got) => { console.log(`${ok ? "ok  " : "FAIL"}  ${name}` + (ok ? "" : `   got ${JSON.stringify(got)}`)); if (!ok) failed++; };

async function open(width = 420, height = 800) {
  const p = await b.newPage({ viewport: { width, height } });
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
const QUESTION = "Which of the two should the default be?";
const question = (state, extra = {}) => ({ i: 3, kind: "question", rid: "r3", state, t: 1,
  questions: [{ question: QUESTION, header: "default", multiSelect: false,
    options: [{ label: "The first", description: "as it is now" }, { label: "The second", description: "the new one" }] }], ...extra });
const approval = (state, extra = {}) => ({ i: 5, kind: "approval", rid: "r5", tool: "Bash", detail: "git push origin main", state, t: 1, ...extra });
const said = (i, n = 1) => Array.from({ length: n }, (_, j) => ({ i: i + j, kind: "assistant", text: "line " + (i + j), done: true, t: 1 }));
const head = (events, extra) => ({ sid: "s1", rev: 1, state: "live", events, chunk: 20, beat: Date.now(), started: 1,
  project: "x", project_id: "p", model: "m", beat_every: 5, ...extra });
const push = (p, chunks, h) => p.evaluate(({ chunks, h }) => {
  for (const [k, events] of chunks) window.__push("content", "log-s1-" + String(k).padStart(4, "0"), { events });
  window.__push("content", "head", h);
}, { chunks, h }).then(() => p.waitForTimeout(500));
const where = (p) => p.evaluate((q) => {
  const tray = document.getElementById("sc-asks"), log = document.getElementById("sc-log");
  return { tray: !!tray && !tray.hidden && tray.innerText.includes(q), log: log.innerText.includes(q),
           cards: tray ? tray.querySelectorAll(".sc-approval").length : -1,
           logCards: log.querySelectorAll(".sc-approval").length };
}, QUESTION);

// 1. A question that waits is over the message box, not in the conversation —
//    and stays there however much is said after it.
{
  const p = await open();
  await push(p, [[0, [...said(0, 3), question("pending"), ...said(4, 16)]], [1, said(20, 20)], [2, said(40, 20)]],
             head(60, { waiting: [{ i: 3, kind: "question" }] }));
  let at = await where(p);
  check("a question that waits is in the tray over the message box", at.tray && at.cards === 1, at);
  check("and is not in the conversation", !at.log && at.logCards === 0, at);
  const box = await p.evaluate(() => {
    const tray = document.getElementById("sc-asks").getBoundingClientRect(), input = document.getElementById("sc-input").getBoundingClientRect();
    const log = document.getElementById("sc-log").getBoundingClientRect();
    return { above: tray.bottom <= input.top + 1, under: tray.top >= log.bottom - 1, seen: tray.top >= 0 && tray.bottom <= window.innerHeight };
  });
  check("the tray is between the conversation and the message box, on the screen", box.above && box.under && box.seen, box);
  check("the tray says the session is waiting", await p.evaluate(() => /waiting for you/i.test(document.getElementById("sc-asks").innerText)), "");
  check("the bar that pointed up at the card is not needed", await p.evaluate(() => document.getElementById("sc-waiting").hidden), "");
  check("the conversation still ends at its newest line", await p.evaluate(() => {
    const log = document.getElementById("sc-log"); return log.innerText.includes("line 59") && log.scrollHeight - log.scrollTop - log.clientHeight < 80; }), "");
  // Answered from the tray.
  await p.locator("#sc-asks button", { hasText: "The second" }).click();
  await p.waitForTimeout(300);
  const sent = await p.evaluate(() => window.__db.responses?.questions);
  check("answering it there reaches the session", !!sent && sent.sid === "s1" && JSON.stringify(sent.answers).includes("The second"), sent);
  // The session takes the answer.
  await push(p, [[0, [...said(0, 3), question("answered", { answers: { [QUESTION]: "The second" } }), ...said(4, 16)]]],
             head(60, { rev: 2, waiting: [] }));
  at = await where(p);
  check("answered, it leaves the tray", !at.tray && at.cards === 0, at);
  check("the tray takes no room when nothing waits", await p.evaluate(() => { const t = document.getElementById("sc-asks"); return t.hidden || t.getBoundingClientRect().height === 0; }), "");
  const order = await p.evaluate(() => {
    const log = document.getElementById("sc-log"), kids = [...log.children];
    const at = kids.findIndex((n) => n.classList.contains("sc-approval"));
    return { at, before: kids[at - 1]?.innerText || "", after: kids[at + 1]?.innerText || "", text: kids[at]?.innerText || "" };
  });
  check("and is a line of the conversation where it was asked", order.before.includes("line 2") && order.after.includes("line 4") && order.text.includes("✓ The second"), order);
  await p.close();
}
// 2. An approval, and two cards at once: both in the tray, oldest first.
{
  const p = await open();
  await push(p, [[0, [...said(0, 3), question("pending"), said(4)[0], approval("pending"), ...said(6, 4)]]],
             head(10, { waiting: [{ i: 3, kind: "question" }, { i: 5, kind: "approval" }] }));
  const got = await p.evaluate(() => [...document.querySelectorAll("#sc-asks .sc-approval")].map((n) => n.innerText.slice(0, 40)));
  check("two cards wait in the tray, the older first", got.length === 2 && got[0].includes("asking") && got[1].includes("Allow Bash"), got);
  await p.locator("#sc-asks button", { hasText: /^Allow$/ }).click();
  await p.waitForTimeout(300);
  const sent = await p.evaluate(() => Object.values(window.__db.responses || {}).map((r) => JSON.stringify(r)).join(" "));
  check("an approval is given from the tray", sent.includes("r5") && sent.includes("allow"), sent);
  await push(p, [[0, [...said(0, 3), question("pending"), said(4)[0], approval("allow"), ...said(6, 4)]]],
             head(10, { rev: 2, waiting: [{ i: 3, kind: "question" }] }));
  const after = await p.evaluate(() => ({ tray: document.querySelectorAll("#sc-asks .sc-approval").length,
    log: [...document.querySelectorAll("#sc-log .sc-approval")].map((n) => n.innerText).join("|") }));
  check("the one decided goes to the conversation, the other stays", after.tray === 1 && after.log.includes("✓ allowed"), after);
  await p.close();
}
// 3. A card the session set aside is a line of the conversation, with its reason.
{
  const p = await open();
  await push(p, [[0, [...said(0, 3), question("pending")]]], head(4, { waiting: [{ i: 3, kind: "question" }] }));
  await push(p, [[0, [...said(0, 3), question("skipped", { answers: null, note: "set aside — a message was typed instead of an answer." })]]],
             head(4, { rev: 2, waiting: [] }));
  const got = await p.evaluate(() => ({ tray: document.querySelectorAll("#sc-asks .sc-approval").length, log: document.getElementById("sc-log").innerText }));
  check("a card set aside leaves the tray and says why in the conversation", got.tray === 0 && got.log.includes("set aside — a message was typed"), got);
  await p.close();
}
// 4. A phone, 280px wide: the tray fits, scrolls inside itself, and leaves the message box on the screen.
{
  const p = await open(280, 560);
  const long = { ...question("pending"), questions: Array.from({ length: 4 }, (_, k) => ({ question: QUESTION + " (" + k + ") " + "and why, in a sentence long enough to wrap twice on a narrow screen",
    header: "q" + k, multiSelect: false, options: [{ label: "The first", description: "as it is now, with a description that wraps" }, { label: "The second", description: "the new one" }] })) };
  await push(p, [[0, [...said(0, 3), long, ...said(4, 10)]]], head(14, { waiting: [{ i: 3, kind: "question" }] }));
  const m = await p.evaluate(() => {
    const tray = document.getElementById("sc-asks"), r = tray.getBoundingClientRect(), input = document.getElementById("sc-input").getBoundingClientRect();
    const send = document.getElementById("sc-send").getBoundingClientRect();
    return { right: r.right <= window.innerWidth + 1, wide: tray.scrollWidth <= tray.clientWidth + 1, share: r.height / window.innerHeight,
             scrolls: tray.scrollHeight > tray.clientHeight, input: input.bottom <= window.innerHeight && input.top >= 0, send: send.right <= window.innerWidth + 1,
             log: document.getElementById("sc-log").getBoundingClientRect().height };
  });
  check("at 280px the tray is no wider than the screen", m.right && m.wide, m);
  check("it takes at most half the screen and scrolls inside itself", m.share <= 0.5 && m.scrolls, m);
  check("the message box and Send are still on the screen", m.input && m.send, m);
  check("and some of the conversation is still shown", m.log >= 60, m);
  await p.close();
}
// 4b. Folded to its first line and opened again; a card that arrives opens it.
{
  const p = await open(360, 740);
  await push(p, [[0, [...said(0, 3), question("pending"), ...said(4, 6)]]], head(10, { waiting: [{ i: 3, kind: "question" }] }));
  const sizes = () => p.evaluate(() => ({ tray: document.getElementById("sc-asks").getBoundingClientRect().height, log: document.getElementById("sc-log").getBoundingClientRect().height,
    card: document.querySelector("#sc-asks .sc-approval").getBoundingClientRect().height, open: document.getElementById("sc-asks-head").getAttribute("aria-expanded"),
    end: (() => { const l = document.getElementById("sc-log"); return l.scrollHeight - l.scrollTop - l.clientHeight < 80; })() }));
  const open0 = await sizes();
  await p.click("#sc-asks-head"); await p.waitForTimeout(200);
  const shut = await sizes();
  check("the tray's first line folds it to that line", shut.card === 0 && shut.tray <= 52 && shut.open === "false" && shut.log > open0.log + 100, [open0, shut]);
  check("folded, the line says what is behind it", await p.evaluate(() => /question to be answered|Answer needed/.test(document.getElementById("sc-asks-head").innerText)), "");
  check("the conversation is still at its end", shut.end, shut);
  await p.click("#sc-asks-head"); await p.waitForTimeout(200);
  const again = await sizes();
  check("and opens it again, the conversation still at its end", again.card > 0 && again.open === "true" && again.end, again);
  await p.click("#sc-asks-head"); await p.waitForTimeout(200);
  await push(p, [[0, [...said(0, 3), question("pending"), said(4)[0], approval("pending"), ...said(6, 4)]]],
             head(10, { rev: 2, waiting: [{ i: 3, kind: "question" }, { i: 5, kind: "approval" }] }));
  const arrived = await sizes();
  check("a card that arrives opens a folded tray", arrived.open === "true" && arrived.card > 0, arrived);
  // Another event of the conversation does not open what the reader folded.
  await p.click("#sc-asks-head"); await p.waitForTimeout(200);
  await push(p, [[0, [...said(0, 3), question("pending"), said(4)[0], approval("pending"), ...said(6, 5)]]],
             head(11, { rev: 3, waiting: [{ i: 3, kind: "question" }, { i: 5, kind: "approval" }] }));
  const stays = await sizes();
  check("something said in the conversation does not open it", stays.open === "false" && stays.card === 0, stays);
  await p.close();
}
// 4c. Folded, the line names what waits: an approval is called one.
{
  const p = await open(360, 740);
  await push(p, [[0, [...said(0, 5), approval("pending")]]], head(6, { waiting: [{ i: 5, kind: "approval" }] }));
  await p.click("#sc-asks-head"); await p.waitForTimeout(200);
  const line = await p.evaluate(() => [...document.querySelectorAll("#sc-asks-head span")].filter((s) => getComputedStyle(s).display !== "none").map((s) => s.textContent).join("|"));
  check("a folded approval is called an approval", line === "▴ Approval needed — tap to show", line);
  await p.close();
}
// 4d. Another session takes the page over: what the last one asked is not carried into it.
{
  const p = await open();
  await push(p, [[0, [...said(0, 3), question("pending")]]], head(4, { waiting: [{ i: 3, kind: "question" }] }));
  await p.evaluate(() => {
    window.__push("content", "log-s2-0000", { events: [{ i: 0, kind: "assistant", text: "a new session", done: true, t: 1 }] });
    window.__push("content", "head", { sid: "s2", rev: 1, state: "live", events: 1, chunk: 20, beat: Date.now(), started: 2, project: "x", project_id: "p", model: "m", beat_every: 5 });
  });
  await p.waitForTimeout(700);
  const got = await p.evaluate(() => ({ cards: document.querySelectorAll("#sc-asks .sc-approval").length, hidden: document.getElementById("sc-asks").hidden,
    head: !!document.getElementById("sc-asks-head"), log: document.getElementById("sc-log").innerText.includes("a new session"),
    stray: document.querySelectorAll("#sc-log .sc-approval").length }));
  check("a new session starts with nothing held over the message box", got.cards === 0 && got.hidden && got.head && got.log, got);
  check("and the last session's card is not left in its conversation either", got.stray === 0, got);
  await p.close();
}
// 5. An ended session asks nobody: its card is a line of the conversation again.
{
  const p = await open();
  await push(p, [[0, [...said(0, 3), question("pending")]]], head(4, { waiting: [{ i: 3, kind: "question" }] }));
  await p.evaluate((h) => window.__push("content", "head", h), head(4, { rev: 2, state: "ended", waiting: [{ i: 3, kind: "question" }] }));
  await p.waitForTimeout(400);
  const at = await where(p);
  check("an ended session's card is not held over the message box", !at.tray && at.cards === 0 && at.log, at);
  await p.close();
}
// 6. A head that does not list what waits (an older harness): the card's own state is enough.
{
  const p = await open();
  await push(p, [[0, [...said(0, 3), question("pending"), ...said(4, 6)]]], head(10, {}));
  const at = await where(p);
  check("a waiting card is in the tray though the head does not list it", at.tray && !at.log, at);
  await p.close();
}
await b.close();
console.log(failed ? `\n${failed} FAILED` : "\nall passed");
process.exit(failed ? 1 : 0);
