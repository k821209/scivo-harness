// "Send now" on a waiting message: hand it to the turn that is running, without
// waiting for the turn to end (the owner, 2026-12-30: "오 지금 전달 단추 좋네").
// The button is offered only where the session's head says a turn is running
// that takes one, never on an agent's message or a command, and what it writes
// is a document of its own beside the message — the message is left as written.
// Not part of pytest. Playwright is not installed here: link a copy in for the
// run and take the link away after —
//   ln -sfn ~/.cache/scivo-playwright/node_modules tests/browser/node_modules
//   node tests/browser/send_now.spec.mjs ; rm tests/browser/node_modules
import { chromium } from "playwright";
const PAGE = "file://" + new URL("../../src/scivo_harness/control_page.html", import.meta.url).pathname;
const b = await chromium.launch({ channel: "chrome", args: ["--no-sandbox"] });
let failed = 0;
const check = (name, ok, got) => { console.log(`${ok ? "ok  " : "FAIL"}  ${name}` + (ok ? "" : `   got ${JSON.stringify(got)}`)); if (!ok) failed++; };

async function open(width = 420, { failPut = false, touch = false, slowFailSend = false } = {}) {
  const p = await b.newPage({ viewport: { width, height: 800 }, hasTouch: touch });
  p.on("pageerror", (e) => { console.log("FAIL  page error: " + e.message); failed++; });
  p.on("dialog", (d) => { p.__alerts = (p.__alerts || []).concat(d.message()); d.dismiss(); });
  await p.addInitScript(([failPut, slowFailSend]) => {
    const db = {}; const subs = new Map(); const fetched = [];
    const key = (n, i) => n + "/" + i;
    const notify = (n, i) => { for (const cb of subs.get(key(n, i)) || []) cb(db[n]?.[i] ? { id: i, ...db[n][i] } : null); };
    window.__push = (n, i, doc) => { (db[n] = db[n] || {})[i] = doc; notify(n, i); };
    window.__db = db; window.__fetched = fetched; window.__failCancel = failPut; window.__slowFailSend = slowFailSend;
    window.scivo = {
      pid: "p", pubId: "pub", reviewer: "owner",
      list: async () => [], get: async (n, i) => { fetched.push(i); return db[n]?.[i] ? { id: i, ...db[n][i] } : null; },
      // As the real client: a write MERGES into the document that is there.
      put: async (n, i, data) => {
        if (window.__failCancel && data.cancelled) throw new Error("offline");
        // A send that is still on its way when it fails.
        if (window.__slowFailSend && !data.cancelled) { await new Promise((r) => setTimeout(r, 400)); throw new Error("offline"); }
        (db[n] = db[n] || {})[i] = { ...(db[n][i] || {}), ...data }; return data;
      },
      update: async () => {},
      subscribeDoc: (n, i, cb) => { fetched.push(i); const k = key(n, i); if (!subs.has(k)) subs.set(k, new Set()); subs.get(k).add(cb); cb(db[n]?.[i] ? { id: i, ...db[n][i] } : null); return () => subs.get(k).delete(cb); },
      subscribe: (n, cb) => { cb([]); return () => {}; },
    };
    window.scivoReady = Promise.resolve(window.scivo);
  }, [failPut, slowFailSend]);
  await p.goto(PAGE, { waitUntil: "load" });
  await p.waitForTimeout(1100);
  return p;
}
const head = (extra) => ({ sid: "s1", rev: 1, state: "live", events: 2, chunk: 20, beat: Date.now(), started: 1,
  project: "T", project_id: "p", model: "m", beat_every: 5, ...extra });
const BASE = [{ i: 0, kind: "user", via: "web", text: "정리해줘", t: 1 }, { i: 1, kind: "assistant", text: "정리하는 중입니다", t: 2 }];
const push = (p, events, h) => p.evaluate(({ events, h }) => {
  window.__push("content", "log-s1-0000", { sid: "s1", k: 0, events }); window.__push("content", "head", h);
}, { events, h });
const tray = (p) => p.evaluate(() => [...document.querySelectorAll("#sc-queue .sc-wait")].map((n) => ({
  via: n.querySelector(".sc-via").textContent, text: n.querySelector(".sc-wait-text").textContent,
  x: !!n.querySelector(".sc-wait-x"), off: n.querySelector(".sc-wait-x").disabled, mid: n.dataset.mid })));
const logText = (p) => p.evaluate(() => document.getElementById("sc-log").innerText);
const say = async (p, text) => { await p.fill("#sc-input", text); await p.keyboard.press("Enter"); await p.waitForTimeout(150); };
const inbox = (p) => p.evaluate(() => Object.entries(window.__db.responses || {}).filter(([k]) => k.startsWith("inbox-")).map(([k, d]) => ({ k, ...d })));
let rev = 1;
const h = (extra) => head({ rev: ++rev, ...extra });

const nows = (p) => p.evaluate(() => Object.entries(window.__db.responses || {}).filter(([k]) => k.startsWith("now-")).map(([k, d]) => ({ k, ...d })));
const btn = (p, mid) => p.evaluate((mid) => { const n = document.querySelector('#sc-queue .sc-wait[data-mid="' + mid + '"] .sc-wait-now'); return n ? { there: true, hidden: n.hidden, off: n.disabled, text: n.textContent, shown: !n.hidden && n.offsetHeight > 0 } : { there: false }; }, mid);
const waiting = (mid, text, i, extra) => ({ i, kind: "user", via: "web", text, mid, state: "queued", t: 3, ...extra });

for (const width of [420, 280]) {
  const p = await open(width, { touch: width === 280 });
  await push(p, BASE, h({ turn_since: 5, takes_now: true }));
  await p.waitForTimeout(300);
  await say(p, "표 말고 그림으로");
  const sent = (await inbox(p))[0];
  let b1 = await btn(p, sent.id);
  check(width + "px: while the message is still on its way to the session the button is not offered", b1.there && !b1.shown, b1);
  await push(p, [...BASE, waiting(sent.id, "표 말고 그림으로", 2)], h({ events: 3, turn_since: 5, takes_now: true, queued: [{ mid: sent.id, i: 2, text: "표 말고 그림으로" }] }));
  await p.waitForTimeout(300);
  b1 = await btn(p, sent.id);
  check(width + "px: held by a session in a turn: Send now is offered", b1.shown && !b1.off && b1.text === "Send now", b1);
  const fits = await p.evaluate(() => { const row = document.querySelector("#sc-queue .sc-wait"); const n = row.querySelector(".sc-wait-now"); const r = n.getBoundingClientRect(), o = row.getBoundingClientRect(), x = row.querySelector(".sc-wait-x").getBoundingClientRect();
    return { inside: r.left >= o.left - 0.5 && r.right <= o.right + 0.5 && r.bottom <= o.bottom + 0.5, clearOfX: r.top >= x.bottom - 0.5 || r.right <= x.left + 0.5, page: document.documentElement.scrollWidth <= window.innerWidth, h: r.height }; });
  check(width + "px: the button is inside its bubble, clear of ✕, and the page does not scroll sideways", fits.inside && fits.clearOfX && fits.page, fits);
  if (width === 280) check("280px, touch: the button is a finger tall", fits.h >= 44, fits);

  await p.locator('#sc-queue .sc-wait[data-mid="' + sent.id + '"] .sc-wait-now').click();
  await p.waitForTimeout(150);
  const wrote = await nows(p);
  check(width + "px: the press writes its own document, naming the message", wrote.length === 1 && wrote[0].k === "now-" + sent.id && wrote[0].doc === "now" && wrote[0].mid === sent.id && wrote[0].sid === "s1" && wrote[0].seq > 0, wrote);
  const kept = (await inbox(p)).find((d) => d.k === "inbox-" + sent.id);
  check(width + "px: and the message's own document is as it was written", kept.text === "표 말고 그림으로" && !kept.cancelled, kept);
  let t = await tray(p);
  b1 = await btn(p, sent.id);
  check(width + "px: the bubble says it is on its way, and cannot be pressed twice", t[0].via.includes("sending into the turn that is running") && b1.off, [t, b1]);

  // The session took it: the event is an ordinary message, marked.
  await push(p, [...BASE, { i: 2, kind: "user", via: "web", mid: sent.id, state: "moved", t: 3 }, { i: 3, kind: "user", via: "web", text: "표 말고 그림으로", mid: sent.id, now: true, said: 3, t: 6 }],
    h({ events: 4, turn_since: 5, takes_now: true, queued: [] }));
  await p.waitForTimeout(300);
  check(width + "px: taken: nothing waits", (await tray(p)).length === 0, await tray(p));
  const log = await logText(p);
  check(width + "px: and it is in the conversation, said to have been sent into the turn", log.includes("표 말고 그림으로") && log.includes("sent into the turn that was running"), log);
  await p.close();
}

// Where it is not offered.
{
  const p = await open();
  await push(p, BASE, h({ turn_since: 5, takes_now: true }));
  await p.waitForTimeout(300);
  const rows = [waiting("m-own", "그림은 빼고", 2), waiting("m-cmd", "/update", 3), waiting("m-agent", "do this", 4, { via: "agent", from: "someone" })];
  const listed = rows.map((r) => ({ mid: r.mid, i: r.i, text: r.text, ...(r.via === "agent" ? { agent: "someone" } : {}) }));
  await push(p, [...BASE, ...rows], h({ events: 5, turn_since: 5, takes_now: true, queued: listed }));
  await p.waitForTimeout(300);
  check("the owner's own waiting message: offered", (await btn(p, "m-own")).shown, await btn(p, "m-own"));
  check("a command: not offered", !(await btn(p, "m-cmd")).shown, await btn(p, "m-cmd"));
  check("an agent's message: no such button at all", (await btn(p, "m-agent")).there === false, await btn(p, "m-agent"));

  // The turn is an agent's, or there is none: the head says so, and nothing is offered.
  await push(p, [...BASE, ...rows], h({ events: 5, turn_since: 5, takes_now: false, queued: listed }));
  await p.waitForTimeout(300);
  check("a head that says the turn takes none: not offered", !(await btn(p, "m-own")).shown, await btn(p, "m-own"));
  // A head from a session that does not say (an older harness): not offered.
  await push(p, [...BASE, ...rows], h({ events: 5, turn_since: 5, queued: listed }));
  await p.waitForTimeout(300);
  check("a head that does not say: not offered", !(await btn(p, "m-own")).shown, await btn(p, "m-own"));

  // Asked, and the session said why not: the bubble says it, and it may be pressed again.
  await push(p, [...BASE, ...rows], h({ events: 5, turn_since: 5, takes_now: true, queued: listed }));
  await p.waitForTimeout(200);
  await p.locator('#sc-queue .sc-wait[data-mid="m-own"] .sc-wait-now').click();
  await p.waitForTimeout(150);
  const refused = rows.map((r) => r.mid === "m-own" ? { ...r, note: "not sent now — no turn is running. It waits its turn." } : r);
  await push(p, [...BASE, ...refused], h({ events: 5, turn_since: 5, takes_now: true, queued: listed.map((q) => q.mid === "m-own" ? { ...q, note: refused[0].note } : q) }));
  await p.waitForTimeout(300);
  const t = (await tray(p)).find((r) => r.mid === "m-own");
  const again = await btn(p, "m-own");
  check("refused: the bubble carries the session's reason", t.via.includes("not sent now — no turn is running"), t);
  check("and the button can be pressed again", again.shown && !again.off, again);
  await p.close();
}

// The write fails: said, and the button comes back.
{
  const p = await open(420);
  await p.evaluate(() => { const put = window.scivo.put; window.scivo.put = async (n, i, d) => { if (d.doc === "now") throw new Error("offline"); return put(n, i, d); }; });
  await push(p, [...BASE, waiting("m-own", "그림은 빼고", 2)], h({ events: 3, turn_since: 5, takes_now: true, queued: [{ mid: "m-own", i: 2, text: "그림은 빼고" }] }));
  await p.waitForTimeout(300);
  await p.locator('#sc-queue .sc-wait[data-mid="m-own"] .sc-wait-now').click();
  await p.waitForTimeout(200);
  check("a press that could not be written says so", (p.__alerts || []).some((a) => a.includes("Not sent")), p.__alerts);
  const again = await btn(p, "m-own");
  check("and the button is there to press again", again.shown && !again.off, again);
  await p.close();
}

await b.close();
console.log(failed ? `\n${failed} FAILED` : "\nall passed");
process.exit(failed ? 1 : 0);
