// The page says how far the conversation had got while someone was looking,
// so the dashboard's chat list can tell a session with something unseen from
// one that was read (the user, 2026-12-06: "챗목록에서 내가 확인안한 업뎃이
// 표시되게 하자").
//
// `viewer` is a browser's clock and is written every half minute; the list
// compares against the time of the session's last event, which is the
// session machine's clock. A phone a minute out, or a conversation that
// finished ten seconds after the last mark, would read as unseen. So beside
// `viewer` the page writes `seen`: the head's own `last_event_at`, as of the
// mark — and once more when the tab is left.
// Not part of pytest. Run:  npm i playwright && node tests/browser/seen.spec.mjs
import { chromium } from "playwright";
const PAGE = "file://" + new URL("../../src/scivo_harness/control_page.html", import.meta.url).pathname;
const b = await chromium.launch({ channel: "chrome", args: ["--no-sandbox"] });
let failed = 0, ran = 0;
const check = (name, ok, got) => { ran++; console.log(`${ok ? "ok  " : "FAIL"}  ${name}` + (ok ? "" : `   got ${JSON.stringify(got)}`)); if (!ok) failed++; };

async function open() {
  const p = await b.newPage({ viewport: { width: 420, height: 800 } });
  p.on("pageerror", (e) => { console.log("FAIL  page error " + e.message); failed++; });
  await p.clock.install({ time: new Date("2026-12-06T03:00:00Z") });
  await p.addInitScript(() => {
    const db = {}; const subs = new Map(); const key = (n, i) => n + "/" + i;
    const notify = (n, i) => { for (const cb of subs.get(key(n, i)) || []) cb(db[n]?.[i] ? { id: i, ...db[n][i] } : null); };
    window.__db = db; window.__puts = [];
    window.__push = (n, i, doc) => { (db[n] = db[n] || {})[i] = doc; notify(n, i); };
    window.scivo = { pid: "p", pubId: "pub", reviewer: "owner", list: async () => [], get: async (n, i) => (db[n]?.[i] ? { id: i, ...db[n][i] } : null),
      put: async (n, i, data) => { window.__puts.push([n, i, { ...data }]); (db[n] = db[n] || {})[i] = { ...(db[n][i] || {}), ...data }; notify(n, i); return data; },
      update: async () => {},
      subscribeDoc: (n, i, cb) => { const k = key(n, i); if (!subs.has(k)) subs.set(k, new Set()); subs.get(k).add(cb); cb(db[n]?.[i] ? { id: i, ...db[n][i] } : null); return () => subs.get(k).delete(cb); },
      subscribe: (n, cb) => { cb([]); return () => {}; } };
    window.scivoReady = Promise.resolve(window.scivo);
  });
  await p.goto(PAGE, { waitUntil: "load" });
  const settle = async (ms = 400) => { await p.clock.runFor(ms); await p.waitForTimeout(50); };
  await settle(900);
  // The session machine's clock: deliberately not the browser's (an hour behind it).
  const T = Date.parse("2026-12-06T02:00:00Z");
  const head = (last) => ({ sid: "s1", rev: last, state: "live", events: 0, chunk: 20, beat: Date.parse("2026-12-06T03:00:00Z"), started: 1, project: "T", project_id: "p", model: "m", beat_every: 5, last_event_at: last });
  const say = async (last) => { await p.evaluate((h) => window.__push("content", "head", h), head(last)); await settle(); };
  const puts = () => p.evaluate(() => window.__puts.filter((x) => x[1] === "control").map((x) => x[2]));
  const control = () => p.evaluate(() => window.__db.responses?.control || null);
  const hide = async (hidden) => { await p.evaluate((h) => { Object.defineProperty(document, "visibilityState", { get: () => (h ? "hidden" : "visible"), configurable: true }); document.dispatchEvent(new Event("visibilitychange")); }, hidden); await settle(200); };
  return { p, settle, say, puts, control, hide, T };
}

// 1. The mark that says someone is here also says how far they have read.
{
  const { p, say, puts, control, hide, T } = await open();
  await say(T);
  const first = (await puts())[0];
  check("the first mark carries the time of the session's last event, in the session's own clock", first && first.seen === T && typeof first.viewer === "number" && first.viewer !== T, first);
  check("it is one write, not two", (await puts()).length === 1, await puts());
  check("and it is the control document's", (await control())?.doc === "control" && (await control())?.sid === "s1", await control());
  await p.click("#sc-input"); await hide(true);
  check("leaving straight after, with nothing new since that mark, does not write it again", (await puts()).length === 1, await puts());
  await p.close();
}

// 2. The conversation moves on and the tab is left before the next half-minute mark.
{
  const { p, say, puts, control, hide, T } = await open();
  await say(T);
  await p.click("#sc-input");                       // someone is here
  await say(T + 12_000);                            // the answer finishes twelve seconds later
  check("inside the half minute, a new event writes nothing by itself", (await puts()).length === 1, await puts());
  await hide(true);
  const last = (await puts()).at(-1);
  check("leaving the tab writes how far the conversation had got", (await puts()).length === 2 && last.seen === T + 12_000, await puts());
  check("without claiming anyone is still here", !("viewer" in last), last);
  check("and the mark beside it is kept", typeof (await control()).viewer === "number" && (await control()).seen === T + 12_000, await control());
  await hide(false); await hide(true);
  check("leaving again with nothing new writes nothing", (await puts()).length === 2, await puts());
  await p.close();
}

// 2b. The page going away (the tab closed, another session picked in the list) says it too.
{
  const { p, say, puts, T, settle } = await open();
  await say(T);
  await p.click("#sc-input");
  await say(T + 5_000);
  await p.evaluate(() => window.dispatchEvent(new Event("pagehide"))); await settle(200);
  check("the page going away writes how far the conversation had got", (await puts()).length === 2 && (await puts()).at(-1).seen === T + 5_000, await puts());
  await p.close();
}

// 3. A tab nobody has touched for a long time is not someone reading.
{
  const { p, settle, say, puts, hide, T } = await open();
  await say(T);
  await p.click("#sc-input");
  await settle(5 * 60 * 1000);                      // five minutes with no touch
  const before = (await puts()).length;
  await say(T + 400_000);
  await hide(true);
  check("left open and untouched for five minutes, then hidden: nothing is claimed seen", (await puts()).length === before, (await puts()).slice(before));
  await p.close();
}

// 4. No session, or a head with no time of a last event: nothing to say.
{
  const { p, puts, hide, say } = await open();
  await hide(true); await hide(false);
  check("with no session there is nothing to mark", (await puts()).length === 0, await puts());
  await p.evaluate(() => window.__push("content", "head", { sid: "s1", rev: 1, state: "live", events: 0, chunk: 20, beat: Date.now(), started: 1, project: "T", project_id: "p", model: "m" }));
  await p.clock.runFor(400); await p.waitForTimeout(50);
  const first = (await puts())[0];
  check("a head that names no last event gets the presence mark and no `seen`", !!first && typeof first.viewer === "number" && !("seen" in first), first);
  await hide(true);
  check("and leaving it writes nothing", (await puts()).length === 1, await puts());
  await p.close();
}

await b.close();
console.log(`\n${ran - failed} of ${ran} checks passed`);
process.exit(failed ? 1 : 0);
