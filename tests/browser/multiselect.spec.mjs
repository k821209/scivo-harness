// A question that allows several answers can be given several, on the page.
// The user, 2026-11-29: "askquestion 에서 복수 선택 기능이 지원 안되는거 같네?"
// The card drew every option as a button that answered on the first tap,
// whether or not the question said `multiSelect` — so the first choice
// tapped was the whole answer.
// Not part of pytest. Run:  npm i playwright && node tests/browser/multiselect.spec.mjs
import { chromium } from "playwright";
const PAGE = "file://" + new URL("../../src/scivo_harness/control_page.html", import.meta.url).pathname;
const b = await chromium.launch({ channel: "chrome", args: ["--no-sandbox"] });
let failed = 0;
const check = (name, ok, got) => { console.log(`${ok ? "ok  " : "FAIL"}  ${name}` + (ok ? "" : `   got ${JSON.stringify(got)}`)); if (!ok) failed++; };

async function open(questions, viewport = { width: 420, height: 800 }, touch = false) {
  const ctx = await b.newContext({ viewport, hasTouch: touch, isMobile: touch });
  const p = await ctx.newPage();
  p.on("pageerror", (e) => { console.log("FAIL  page error " + e.message); failed++; });
  await p.addInitScript(() => {
    const db = {}; const subs = new Map();
    const key = (n, i) => n + "/" + i;
    const notify = (n, i) => { for (const cb of subs.get(key(n, i)) || []) cb(db[n]?.[i] ? { id: i, ...db[n][i] } : null); };
    window.__db = db; window.__puts = [];
    window.__push = (n, i, doc) => { (db[n] = db[n] || {})[i] = doc; notify(n, i); };
    window.scivo = {
      pid: "p", pubId: "pub", reviewer: "owner",
      list: async () => [], get: async (n, i) => (db[n]?.[i] ? { id: i, ...db[n][i] } : null),
      put: async (n, i, data) => { window.__puts.push([n, i, JSON.parse(JSON.stringify(data))]); (db[n] = db[n] || {})[i] = { ...(db[n][i] || {}), ...data }; return data; },
      update: async () => {},
      subscribeDoc: (n, i, cb) => { const k = key(n, i); if (!subs.has(k)) subs.set(k, new Set()); subs.get(k).add(cb); cb(db[n]?.[i] ? { id: i, ...db[n][i] } : null); return () => subs.get(k).delete(cb); },
      subscribe: (n, cb) => { cb([]); return () => {}; },
    };
    window.scivoReady = Promise.resolve(window.scivo);
  });
  await p.goto(PAGE, { waitUntil: "load" });
  await p.waitForTimeout(900);
  await p.evaluate((questions) => {
    window.__push("content", "log-s1-0000", { events: [{ i: 0, t: Date.now(), kind: "question", rid: "q1", state: "pending", questions }] });
    window.__push("content", "head", { sid: "s1", rev: 1, state: "live", events: 1, chunk: 20, beat: Date.now(), beat_every: 5, started: 1, project: "T", project_id: "p", model: "m", waiting: [{ i: 0, kind: "question" }] });
  }, questions);
  await p.waitForTimeout(500);
  return p;
}
const sent = (p) => p.evaluate(() => window.__puts.filter((x) => x[1] === "questions").map((x) => x[2].answers));
const MULTI = { header: "Checks", question: "Which checks should run?", multiSelect: true,
  options: [{ label: "Lint", description: "fast" }, { label: "Unit tests", description: "" }, { label: "Browser tests", description: "slow" }] };
const SINGLE = { header: "Paper", question: "Which paper?", multiSelect: false, options: [{ label: "A", description: "" }, { label: "B", description: "" }] };

// 1. Several answers to a question that takes several.
{
  const p = await open([MULTI]);
  const before = await p.evaluate(() => ({ hint: document.querySelector(".sc-question")?.innerText, done: [...document.querySelectorAll(".sc-question button")].find((x) => /^Done/.test(x.textContent))?.disabled }));
  check("the card says several may be chosen, and has something to press when they are", /any that apply|several/i.test(before.hint || "") && before.done === true, before);
  await p.locator(".sc-question button", { hasText: "Lint" }).click();
  check("tapping one choice does not answer the question", (await sent(p)).length === 0, await sent(p));
  await p.locator(".sc-question button", { hasText: "Browser tests" }).click();
  const mid = await p.evaluate(() => ({ pressed: [...document.querySelectorAll('.sc-question button[aria-pressed="true"]')].map((x) => x.textContent.replace(/^[☑☐✓]\s*/, "").split("  —")[0]),
    done: [...document.querySelectorAll(".sc-question button")].find((x) => /^Done/.test(x.textContent))?.textContent }));
  check("both show as chosen, and the button counts them", JSON.stringify(mid.pressed) === JSON.stringify(["Lint", "Browser tests"]) && /2/.test(mid.done || ""), mid);
  await p.locator(".sc-question button", { hasText: "Lint" }).click();           // changed their mind
  await p.locator(".sc-question button", { hasText: "Unit tests" }).click();
  await p.locator(".sc-question button", { hasText: /^Done/ }).click();
  await p.waitForTimeout(200);
  const got = await sent(p);
  check("Done sends every choice still chosen, in the order they are listed", got.length === 1 && JSON.stringify(got[0]) === JSON.stringify({ q1: { 0: ["Unit tests", "Browser tests"] } }), got);
  const after = await p.evaluate(() => ({ decided: document.querySelector(".sc-question .sc-decided")?.textContent, enabled: [...document.querySelectorAll(".sc-question button, .sc-question textarea")].filter((x) => !x.disabled).length }));
  check("the card then shows what was sent and takes no more taps", /Unit tests, Browser tests/.test(after.decided || "") && after.enabled === 0, after);
  await p.screenshot({ path: "/tmp/hreview/multiselect_420.png" });
  await p.context().close();
}
// 2. Their own words, with or without choices.
{
  const p = await open([MULTI]);
  await p.locator(".sc-question button", { hasText: "Lint" }).click();
  await p.locator(".sc-question-text").fill("and the docs build");
  await p.locator(".sc-question-text").press("Enter");
  await p.waitForTimeout(200);
  check("their own words are added to what was chosen", JSON.stringify(await sent(p)) === JSON.stringify([{ q1: { 0: ["Lint", "and the docs build"] } }]), await sent(p));
  await p.context().close();
  const q = await open([MULTI]);
  await q.locator(".sc-question-text").fill("none of these");
  await q.locator(".sc-question-text").press("Enter");
  await q.waitForTimeout(200);
  check("their own words alone are an answer", JSON.stringify(await sent(q)) === JSON.stringify([{ q1: { 0: ["none of these"] } }]), await sent(q));
  await q.context().close();
}
// 3. Nothing chosen: Done does nothing; skip still skips.
{
  const p = await open([MULTI]);
  await p.locator(".sc-question button", { hasText: /^Done/ }).click({ force: true }).catch(() => {});
  check("Done with nothing chosen sends nothing", (await sent(p)).length === 0, await sent(p));
  await p.locator(".sc-question button", { hasText: "skip this question" }).click();
  await p.waitForTimeout(200);
  check("skip sends that nobody answered", JSON.stringify(await sent(p)) === JSON.stringify([{ q1: null }]), await sent(p));
  await p.context().close();
}
// 4. A single-choice question is as it was: one tap answers.
{
  const p = await open([SINGLE]);
  const has = await p.evaluate(() => ({ done: [...document.querySelectorAll(".sc-question button")].some((x) => /^Done/.test(x.textContent)), pressed: document.querySelectorAll(".sc-question button[aria-pressed]").length }));
  await p.locator(".sc-question button", { hasText: "B" }).first().click();
  await p.waitForTimeout(200);
  check("a single-choice question has no Done and answers on the tap", !has.done && has.pressed === 0 && JSON.stringify(await sent(p)) === JSON.stringify([{ q1: { 0: "B" } }]), [has, await sent(p)]);
  await p.context().close();
}
// 5. One of each on a card: sent together, each in its own shape.
{
  const p = await open([SINGLE, MULTI]);
  await p.locator(".sc-question", { hasText: "Which paper?" }).locator("button", { hasText: "A" }).first().click();
  check("the first answer alone does not send the card", (await sent(p)).length === 0, await sent(p));
  const second = p.locator(".sc-question", { hasText: "Which checks" });
  await second.locator("button", { hasText: "Lint" }).click();
  await second.locator("button", { hasText: "Unit tests" }).click();
  await second.locator("button", { hasText: /^Done/ }).click();
  await p.waitForTimeout(200);
  check("a single and a multiple answer go together, a word and a list", JSON.stringify(await sent(p)) === JSON.stringify([{ q1: { 0: "A", 1: ["Lint", "Unit tests"] } }]), await sent(p));
  await p.context().close();
}
// 6. Answered earlier: shown as what was chosen.
{
  const p = await open([MULTI]);
  await p.evaluate((q) => window.__push("content", "log-s1-0000", { events: [{ i: 0, t: Date.now(), kind: "question", rid: "q1", state: "answered", questions: [q], answers: { "Which checks should run?": ["Lint", "Unit tests"] } }] }), MULTI);
  await p.evaluate(() => window.__push("content", "head", { sid: "s1", rev: 2, state: "live", events: 1, chunk: 20, beat: Date.now(), beat_every: 5, started: 1, project: "T", project_id: "p", model: "m", waiting: [] }));
  await p.waitForTimeout(400);
  check("once answered the card lists the choices", /✓ Lint, Unit tests/.test(await p.evaluate(() => document.querySelector(".sc-question")?.innerText || "")), await p.evaluate(() => document.querySelector(".sc-question")?.innerText));
  await p.context().close();
}
// 7. A phone: things to tap are 44px, and nothing is wider than the screen.
{
  // A 280px-wide window, not a "mobile" context: the page is a fragment with no
  // viewport meta of its own (its host supplies one), and a mobile context
  // lays such a page out 980px wide — which is what this would then measure.
  const p = await open([MULTI], { width: 280, height: 653 });
  const m = await p.evaluate(() => ({ heights: [...document.querySelectorAll(".sc-question button")].map((x) => Math.round(x.getBoundingClientRect().height)), wide: document.documentElement.scrollWidth - innerWidth }));
  check("280px: every button is 44px or more to a thumb and the page is no wider than the phone", m.heights.length === 5 && m.heights.every((h) => h >= 44) && m.wide <= 0, m);
  await p.locator(".sc-question button", { hasText: "Lint" }).click();
  await p.locator(".sc-question button", { hasText: "Unit tests" }).click();
  const inside = await p.evaluate(() => { const c = document.querySelector(".sc-approval").getBoundingClientRect(); return [...document.querySelectorAll(".sc-question button, .sc-question textarea")].every((x) => { const r = x.getBoundingClientRect(); return r.left >= c.left - 1 && r.right <= c.right + 1; }); });
  check("280px: every choice, the box and Done stay inside the card", inside === true, inside);
  await p.screenshot({ path: "/tmp/hreview/multiselect_280.png" });
  await p.context().close();
}
await b.close();
process.exit(failed ? 1 : 0);
