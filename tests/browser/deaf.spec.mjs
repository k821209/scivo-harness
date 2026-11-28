// A session that beats and cannot read what is typed to it is not "connected".
// 2026-11-29: six sessions on one machine lost the reads of their inboxes while
// some heartbeats still got through; each said so in its log and each showed a
// green dot. The head now carries `deaf_since`, and this page reads it.
// Not part of pytest. Run:  npm i playwright && node tests/browser/deaf.spec.mjs
import { chromium } from "playwright";
const PAGE = "file://" + new URL("../../src/scivo_harness/control_page.html", import.meta.url).pathname;
const b = await chromium.launch({ channel: "chrome", args: ["--no-sandbox"] });
let failed = 0;
const check = (name, ok, got) => { console.log(`${ok ? "ok  " : "FAIL"}  ${name}` + (ok ? "" : `   got ${JSON.stringify(got)}`)); if (!ok) failed++; };
const T0 = new Date("2026-11-28T15:30:00Z").getTime();

async function open(viewport = { width: 420, height: 800 }) {
  const p = await b.newPage({ viewport });
  await p.clock.install({ time: new Date(T0) });
  await p.addInitScript(() => {
    const db = {}; const subs = new Map();
    const key = (n, i) => n + "/" + i;
    const notify = (n, i) => { for (const cb of subs.get(key(n, i)) || []) cb(db[n]?.[i] ? { id: i, ...db[n][i] } : null); };
    window.__push = (n, i, doc) => { (db[n] = db[n] || {})[i] = doc; notify(n, i); };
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
  await p.clock.runFor(900); await p.waitForTimeout(50);
  return p;
}
const head = (extra) => ({ sid: "s1", rev: 1, state: "live", events: 0, chunk: 20, beat: 1, beat_every: 5, started: 1, project: "T", project_id: "p", model: "m", ...extra });
const push = (p, h) => p.evaluate((h) => window.__push("content", "head", h), h);
const dot = (p) => p.evaluate(() => document.getElementById("sc-dot").className.replace("sc-dot", "").trim());
const sub = (p) => p.evaluate(() => document.getElementById("sc-sub").textContent);
const pass = async (p, ms) => { await p.clock.runFor(ms); await p.waitForTimeout(50); };
// A session that is there: it answers with a new beat every five seconds.
async function beats(p, n, extra, from = 2) {
  for (let k = 0; k < n; k++) { await push(p, head({ rev: from + k, beat: from + k, ...extra })); await pass(p, 5000); }
}

// 1. Beating, and its reads have been failing for four minutes.
{
  const p = await open();
  await beats(p, 3, { deaf_since: T0 - 4 * 60_000 });
  check("a beating session that cannot read its inbox is not 'live'", (await dot(p)) === "deaf", await dot(p));
  const text = await sub(p);
  check("the line says it is running and not receiving, and for how long", /^not receiving for 4 min — the session is running but cannot read its inbox/.test(text), text);
  check("and that what is typed is kept, not lost", /what you type is kept until it can/.test(text), text);
  check("the whole line is shown, not cut at one line", (await p.evaluate(() => document.getElementById("sc-sub").style.whiteSpace)) === "normal");
  const colour = await p.evaluate(() => getComputedStyle(document.getElementById("sc-dot")).backgroundColor);
  const green = await p.evaluate(() => { const d = document.createElement("span"); d.className = "sc-dot live"; document.body.append(d); const c = getComputedStyle(d).backgroundColor; d.remove(); return c; });
  check("the dot is not the green one", colour !== green, [colour, green]);

  // 2. A message typed now.
  await p.locator("#sc-input").fill("들리니"); await p.locator("#sc-send").click();
  await beats(p, 1, { deaf_since: T0 - 4 * 60_000 }, 10);
  const via = await p.evaluate(() => document.querySelector(".sc-pending .sc-via")?.textContent);
  check("a message typed at it says it has not been read, and that it is kept", /not read yet/.test(via || "") && /kept/.test(via || ""), via);
  check("and does not say the session is gone", !/not delivered/.test(via || ""), via);

  // 3. The reads work again.
  await beats(p, 2, { deaf_since: null }, 20);
  check("reads working again: connected", (await dot(p)) === "live" && /^connected/.test(await sub(p)), [await dot(p), await sub(p)]);
  const back = await p.evaluate(() => document.querySelector(".sc-pending .sc-via")?.textContent);
  check("the waiting message goes back to its own label", /sending/.test(back || ""), back);
  await p.close();
}
// 4. Deaf and then silent as well: gone wins — "restart it" is the thing to do.
{
  const p = await open();
  await beats(p, 2, { deaf_since: T0 - 60_000 });
  await pass(p, 30000);
  check("no beat for 30 s at a promised 5 s: gone, whatever it last said of its inbox", (await dot(p)) === "stale" && /not answering/.test(await sub(p)), [await dot(p), await sub(p)]);
  await p.close();
}
// 5. Ended.
{
  const p = await open();
  await push(p, head({ rev: 2, beat: 2, state: "ended", deaf_since: T0 - 60_000 }));
  await pass(p, 1000);
  check("an ended session is ended", (await dot(p)) === "ended", await dot(p));
  await p.close();
}
// 6. A session from before the field.
{
  const p = await open();
  await beats(p, 3, {});
  check("no deaf_since in the head: connected, as before", (await dot(p)) === "live", await dot(p));
  await p.close();
}
// 7. On a phone the line fits the screen.
{
  const p = await open({ width: 280, height: 653 });
  await beats(p, 3, { deaf_since: T0 - 4 * 60_000 });
  const wide = await p.evaluate(() => document.documentElement.scrollWidth);
  check("280px wide: the page is no wider than the phone", wide <= 280, wide);
  await p.screenshot({ path: "/tmp/hreview/deaf_280.png" });
  await p.close();
}
await b.close();
process.exit(failed ? 1 : 0);
