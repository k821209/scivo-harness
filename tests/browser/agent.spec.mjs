// A message another agent sent into this chat is shown as an agent's, never
// as the owner's (the owner, 2026-12-16, on how a session should take one:
// "에이전트 말로 표시"). It waits in the same tray as a typed message and is
// taken back with the same ✕ — and every label on it says "agent · <name>",
// because the one thing this page must not do is put another agent's words
// under "you".
// Not part of pytest. Playwright is not installed here: link a copy in for the
// run and take the link away after —
//   ln -sfn ~/.cache/scivo-playwright/node_modules tests/browser/node_modules
//   node tests/browser/agent.spec.mjs ; rm tests/browser/node_modules
import { chromium } from "playwright";
const PAGE = "file://" + new URL("../../src/scivo_harness/control_page.html", import.meta.url).pathname;
const b = await chromium.launch({ channel: "chrome", args: ["--no-sandbox"] });
let failed = 0;
const check = (name, ok, got) => { console.log(`${ok ? "ok  " : "FAIL"}  ${name}` + (ok ? "" : `   got ${JSON.stringify(got)}`)); if (!ok) failed++; };

async function open(width = 420) {
  const p = await b.newPage({ viewport: { width, height: 800 } });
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
const BASE = [{ i: 0, kind: "user", via: "web", text: "정리해줘", t: 1 }, { i: 1, kind: "assistant", text: "정리하는 중입니다", t: 2 }];
const push = (p, events, h) => p.evaluate(({ events, h }) => {
  window.__push("content", "log-s1-0000", { sid: "s1", k: 0, events }); window.__push("content", "head", h);
}, { events, h });
const tray = (p) => p.evaluate(() => [...document.querySelectorAll("#sc-queue .sc-wait")].map((n) => ({
  via: n.querySelector(".sc-via").textContent, text: n.querySelector(".sc-wait-text").textContent,
  agent: n.classList.contains("sc-agent"), label: n.querySelector(".sc-wait-x").getAttribute("aria-label"),
  off: n.querySelector(".sc-wait-x").disabled, mid: n.dataset.mid })));
const bubbles = (p) => p.evaluate(() => [...document.querySelectorAll("#sc-log .sc-user")]
  .filter((n) => !n.hidden && n.getBoundingClientRect().height > 0)
  .map((n) => ({ via: n.querySelector(".sc-via").textContent, text: n.innerText, agent: n.classList.contains("sc-agent"),
    struck: !!n.querySelector(".sc-struck"), border: getComputedStyle(n).borderTopStyle, bg: getComputedStyle(n).backgroundColor })));
const sub = (p) => p.evaluate(() => document.getElementById("sc-sub").textContent);

// 1. The header says the chat is open to agents only while the session says so.
{
  const p = await open();
  await push(p, BASE, head({}));
  await p.waitForTimeout(300);
  check("a session that takes no agents' messages does not say it does", !(await sub(p)).includes("agents"), await sub(p));
  await push(p, BASE, head({ agents: true }));
  await p.waitForTimeout(300);
  check("one that does says so beside 'connected'", (await sub(p)).startsWith("connected · open to agents"), await sub(p));
  check("and, asking its owner, does not say it is not", !(await sub(p)).includes("not asking"), await sub(p));
  await push(p, BASE, head({ agents: true, agents_ask: true }));
  await p.waitForTimeout(300);
  check("nor when the head says it asks", (await sub(p)).startsWith("connected · open to agents · "), await sub(p));
  await push(p, BASE, head({ agents: true, agents_ask: false }));
  await p.waitForTimeout(300);
  check("one that acts on them unasked says that too", (await sub(p)).startsWith("connected · open to agents, not asking you · "), await sub(p));
  await push(p, BASE, head({ agents: true, agents_ask: null }));
  await p.waitForTimeout(300);
  check("only the word false is 'not asking'", !(await sub(p)).includes("not asking"), await sub(p));
  await push(p, BASE, head({ agents: false, agents_ask: false }));
  await p.waitForTimeout(300);
  check("a session that takes none says nothing of agents or of asking, whatever else is in the head", !/agents|asking/.test(await sub(p)), await sub(p));
  await push(p, BASE, head({ agents: false }));
  await p.waitForTimeout(300);
  check("and stops saying it when the owner turns it off", !(await sub(p)).includes("agents"), await sub(p));
  await p.close();
}

// 2. Waiting: in the tray, as an agent's, and the owner can take it back.
{
  const p = await open();
  const waiting = { i: 2, kind: "user", via: "agent", from: "talon", text: "표 3의 단위가 무엇인가요?", mid: "a1", state: "queued", t: 3 };
  await push(p, [...BASE, waiting], head({ agents: true, events: 3, queued: [{ mid: "a1", i: 2, text: "표 3의 단위가 무엇인가요?", agent: "talon" }] }));
  await p.waitForTimeout(300);
  let t = await tray(p);
  check("an agent's waiting message is in the tray under the agent's name",
    t.length === 1 && t[0].via === "agent · talon · waiting — the session reads it when this turn ends" && t[0].agent, t);
  check("no label on it says 'you'", !t[0].via.includes("you") && t[0].label === "Cancel this agent's message", t);
  check("and it is not in the conversation while it waits", (await bubbles(p)).length === 1, await bubbles(p));

  // Listed by the head before its chunk has loaded: still the agent's.
  const q = await open();
  await push(q, BASE, head({ agents: true, events: 23, queued: [{ mid: "a9", i: 22, text: "먼 곳의 메시지", agent: "talon" }] }));
  await q.waitForTimeout(300);
  const far = await tray(q);
  check("known only from the head, it is already the agent's", far.length === 1 && far[0].via.startsWith("agent · talon · ") && far[0].agent, far);
  await q.close();

  // The owner presses ✕.
  await p.locator('#sc-queue .sc-wait[data-mid="a1"] .sc-wait-x').click();
  await p.waitForTimeout(150);
  const doc = await p.evaluate(() => window.__db.responses?.["inbox-a1"]);
  check("✕ writes the same cancel a typed message gets", !!doc && doc.cancelled === true && doc.id === "a1" && doc.sid === "s1" && doc.text === "", doc);
  t = await tray(p);
  check("and the bubble says whose is being cancelled", t.length === 1 && t[0].via === "agent · talon · cancelling…" && t[0].off, t);
  await push(p, [...BASE, { ...waiting, state: "cancelled" }], head({ agents: true, events: 3, queued: [] }));
  await p.waitForTimeout(300);
  check("dropped by the session: out of the tray", (await tray(p)).length === 0, await tray(p));
  const kept = (await bubbles(p)).find((n) => n.agent);
  check("kept in the conversation, struck, still the agent's",
    !!kept && kept.struck && kept.via === "agent · talon · cancelled before the session read it", kept);
  await p.close();
}

// 3. Taken: in the conversation as the agent's, told apart from the owner's.
{
  const p = await open();
  const events = [...BASE, { i: 2, kind: "assistant", done: true, text: "정리했습니다.", t: 3 },
    { i: 3, kind: "user", via: "agent", from: "talon", text: "표 3의 단위가 무엇인가요?", mid: "a1", t: 4 },
    { i: 4, kind: "assistant", done: true, text: "mg/L 입니다.", t: 5 },
    { i: 5, kind: "user", via: "terminal", text: "고마워", t: 6 }];
  await push(p, events, head({ agents: true, events: 6 }));
  await p.waitForTimeout(300);
  const all = await bubbles(p);
  const mine = all.filter((n) => !n.agent), theirs = all.filter((n) => n.agent);
  check("one agent's message, two of the owner's", theirs.length === 1 && mine.length === 2, all);
  check("the agent's says whose it is", theirs[0].via === "agent · talon" && theirs[0].text.includes("표 3의 단위가 무엇인가요?"), theirs);
  check("the owner's still say 'you'", mine[0].via === "you · web" && mine[1].via === "you · terminal", mine);
  check("and it does not look like the owner's: another border, another ground",
    theirs[0].border === "dashed" && mine[0].border === "solid" && theirs[0].bg !== mine[0].bg, [theirs[0], mine[0]]);
  await p.close();
}

// 4. A name that came with nothing in it is still not "you".
{
  const p = await open();
  await push(p, [...BASE, { i: 2, kind: "user", via: "agent", from: "", text: "hello", mid: "a2", t: 3 }], head({ events: 3 }));
  await p.waitForTimeout(300);
  const theirs = (await bubbles(p)).filter((n) => n.agent);
  check("no name: 'agent · unnamed'", theirs.length === 1 && theirs[0].via === "agent · unnamed", theirs);
  await p.close();
}

// 5. A name is text, whatever is in it.
{
  const p = await open();
  await push(p, [...BASE, { i: 2, kind: "user", via: "agent", from: "<img src=x onerror=window.__x=1>", text: "<b>bold</b>", mid: "a3", t: 3 }], head({ events: 3 }));
  await p.waitForTimeout(300);
  const got = await p.evaluate(() => ({ ran: window.__x === 1, imgs: document.querySelectorAll("#sc-log .sc-agent img, #sc-log .sc-agent b").length,
    text: document.querySelector("#sc-log .sc-agent").innerText }));
  check("markup in a name or a message is shown, not run", !got.ran && got.imgs === 0 && got.text.includes("<b>bold</b>") && got.text.includes("<img"), got);
  await p.close();
}

// 6. A phone's cover screen.
{
  const p = await open(280);
  await push(p, [...BASE, { i: 2, kind: "user", via: "agent", from: "a rather long agent name here", text: "표 3의 단위가 무엇인가요? 그리고 그림 2의 축도 알려 주세요.", mid: "a4", state: "queued", t: 3 }],
    head({ agents: true, events: 3, queued: [{ mid: "a4", i: 2, text: "…", agent: "a rather long agent name here" }] }));
  await p.waitForTimeout(300);
  const fit = await p.evaluate(() => { const n = document.querySelector("#sc-queue .sc-wait"); const r = n.getBoundingClientRect(); const x = n.querySelector(".sc-wait-x").getBoundingClientRect();
    return { right: Math.round(r.right), left: Math.round(r.left), w: window.innerWidth, over: document.documentElement.scrollWidth > window.innerWidth, x: Math.round(x.right) }; });
  check("at 280px the agent's bubble and its ✕ are inside the screen", fit.left >= 0 && fit.right <= fit.w && fit.x <= fit.w && !fit.over, fit);
  await p.close();
}

await b.close();
console.log(failed ? `\n${failed} FAILED` : "\nall passed");
process.exit(failed ? 1 : 0);
