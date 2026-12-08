// The place to answer a question in one's own words is a place one can see.
// The user, 2026-12-08: "AskQuestion에서 내가 선택지말고 다른 의견을 쓰는자리가 눈에 잘 안띈다."
// It was a bare text box under the options: the browser's own 21px field, no
// label but a grey placeholder, and nothing to press — Enter was the only way
// to send, and Enter in the middle of composing a Korean syllable sent too.
// Not part of pytest. Run:  npm i playwright && node tests/browser/own_answer.spec.mjs
import { chromium } from "playwright";
import fs from "node:fs"; import path from "node:path"; import os from "node:os";
// The page is a fragment; the dashboard it is mounted in supplies the document and its viewport declaration.
const SOURCE = fs.readFileSync(new URL("../../src/scivo_harness/control_page.html", import.meta.url), "utf8");
const DOCUMENT = '<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head><body style="margin:0">' + SOURCE + "</body></html>";
// And as the dashboard frames it: under the dashboard's own stylesheet, whose
// reset takes the border and the padding off every text box. That is where
// the old field was not merely small but invisible — a line of grey words
// (user, 2026-12-08, a screenshot from a phone). The stylesheet is the
// dashboard's build, on a machine that has one.
const DASH_DIR = path.join(os.homedir(), "works/co-scientists-web/apps/web/dist/assets");
const DASH_CSS = fs.existsSync(DASH_DIR) ? fs.readdirSync(DASH_DIR).find((f) => f.endsWith(".css")) : null;
const FRAMED = DASH_CSS ? '<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"><style>' + fs.readFileSync(path.join(DASH_DIR, DASH_CSS), "utf8")
  + '</style></head><body><div id="root"><div data-scivo-published>' + SOURCE + "</div></div></body></html>" : null;
let notAssessed = 0;
const PAGE = "http://scivo.test/page";
const b = await chromium.launch({ channel: "chrome", args: ["--no-sandbox"] });
let failed = 0;
const check = (name, ok, got) => { console.log(`${ok ? "ok  " : "FAIL"}  ${name}` + (ok ? "" : `   got ${JSON.stringify(got)}`)); if (!ok) failed++; };

async function open(questions, viewport = { width: 420, height: 800 }, touch = false, scheme = "light", framed = false) {
  const ctx = await b.newContext({ viewport, hasTouch: touch, isMobile: touch, colorScheme: scheme });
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
      put: async (n, i, data) => { if (window.__failPut) { window.__failPut = false; throw new Error("offline"); } window.__puts.push([n, i, JSON.parse(JSON.stringify(data))]); (db[n] = db[n] || {})[i] = { ...(db[n][i] || {}), ...data }; return data; },
      update: async () => {},
      subscribeDoc: (n, i, cb) => { const k = key(n, i); if (!subs.has(k)) subs.set(k, new Set()); subs.get(k).add(cb); cb(db[n]?.[i] ? { id: i, ...db[n][i] } : null); return () => subs.get(k).delete(cb); },
      subscribe: (n, cb) => { cb([]); return () => {}; },
    };
    window.scivoReady = Promise.resolve(window.scivo);
  });
  await p.route(PAGE, (route) => route.fulfill({ contentType: "text/html", body: framed ? FRAMED : DOCUMENT }));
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
const SINGLE = { header: "Paper", question: "Which paper should this go in?", multiSelect: false,
  options: [{ label: "The refund paper", description: "the one in draft" }, { label: "The card-review paper", description: "" }] };
const MULTI = { header: "Checks", question: "Which checks should run?", multiSelect: true,
  options: [{ label: "Lint", description: "fast" }, { label: "Unit tests", description: "" }] };

// What the field looks like, measured.
const look = (p) => p.evaluate(() => {
  const box = document.querySelector(".sc-question"), card = box.closest(".sc-approval");
  const field = box.querySelector(".sc-question-text");
  const label = field && (field.labels?.[0] || null);
  const send = [...box.querySelectorAll("button")].find((x) => /^Send/.test(x.textContent));
  const option = box.querySelector(".sc-btns .sc-btn");
  const css = (el) => getComputedStyle(el), r = (el) => el.getBoundingClientRect();
  const root = css(document.getElementById("sc-root"));
  const probe = (v) => { const d = document.createElement("div"); d.style.color = `var(${v})`; document.getElementById("sc-root").append(d); const c = css(d).color; d.remove(); return c; };
  return {
    tag: field?.tagName, label: label ? label.textContent : null,
    labelColor: label ? css(label).color : null, labelSize: label ? parseFloat(css(label).fontSize) : 0, labelWeight: label ? Number(css(label).fontWeight) : 0,
    labelAbove: label ? r(label).bottom <= r(field).top + 1 : false,
    ink: probe("--ink"), muted: probe("--muted"), accent: probe("--accent"),
    h: field ? Math.round(r(field).height) : 0, w: field ? Math.round(r(field).width) : 0, cardW: Math.round(r(card).width),
    border: field ? [parseFloat(css(field).borderTopWidth), css(field).borderTopColor] : null, font: field ? parseFloat(css(field).fontSize) : 0,
    optionH: option ? Math.round(r(option).height) : 0,
    send: send ? { disabled: send.disabled, sameRow: r(send).top < r(field).bottom && r(send).bottom > r(field).top, right: Math.round(r(send).right), h: Math.round(r(send).height) } : null,
    cardRight: Math.round(r(card).right), overflowX: document.documentElement.scrollWidth - innerWidth,
    gaps: label && send ? { above: Math.round(r(label).top - r(box.querySelector(".sc-btns")).bottom), label: Math.round(r(field).top - r(label).bottom), send: Math.round(r(send).left - r(field).right), bottoms: Math.round(Math.abs(r(send).bottom - r(field).bottom)) } : null,
    family: field ? [css(field).fontFamily, css(card).fontFamily] : null, color: field ? css(field).color : null,
    bg: field ? css(field).backgroundColor : null, pageBg: (() => { const d = document.createElement("div"); d.style.background = "var(--bg)"; document.getElementById("sc-root").append(d); const c = css(d).backgroundColor; d.remove(); return c; })(),
    radius: field && option ? [css(field).borderTopLeftRadius, css(option).borderTopLeftRadius] : null, resize: field ? css(field).resize : null,
    outline: field ? [css(field).outlineStyle, css(field).outlineWidth, css(field).outlineColor] : null, opacity: field ? Number(css(field).opacity) : null, vh: innerHeight,
  };
});

for (const [name, viewport, touch, scheme, framed] of [["a phone, 360 wide, in the dashboard", { width: 360, height: 740 }, true, "light", true], ["a computer, 1100 wide, in the dashboard", { width: 1100, height: 800 }, false, "light", true],
                                               ["a computer, 1100 wide", { width: 1100, height: 800 }, false, "light"], ["420 wide", { width: 420, height: 800 }, false, "light"], ["a phone, 360 wide", { width: 360, height: 740 }, true, "light"],
                                               ["the Fold's cover, 280 wide", { width: 280, height: 653 }, true, "light"], ["420 wide, dark", { width: 420, height: 800 }, false, "dark"]]) {
  if (framed && !FRAMED) { notAssessed++; console.log(`NOT ASSESSED  ${name}: no dashboard build at ${DASH_DIR} — the field under the dashboard's reset was not looked at`); continue; }
  const p = await open([SINGLE], viewport, touch, scheme, framed); const m = await look(p);
  check(`${name}: the field has a label of its own, above it, that says what it is for`, /your own words/i.test(m.label || "") && m.labelAbove, [m.label, m.labelAbove]);
  check(`${name}: the label is written as text, not as a hint — the page's ink, 13px or more, bold`, m.labelColor === m.ink && m.labelColor !== m.muted && m.labelSize >= 13 && m.labelWeight >= 600, [m.labelColor, m.ink, m.labelSize, m.labelWeight]);
  check(`${name}: the field is drawn as a field — a border in the page's accent, and as tall as a button`, m.border && m.border[0] >= 1 && m.border[1] === m.accent && m.h >= (touch ? 44 : 34) && m.h <= 50, [m.border, m.accent, m.h]);
  check(`${name}: on a phone its text is 16px, so focusing it does not zoom the page`, m.font >= (touch ? 16 : 14), m.font);
  check(`${name}: there is a Send button beside it, with nothing to send yet`, m.send && m.send.sameRow && m.send.disabled === true && m.send.h >= (touch ? 44 : 30), m.send);
  check(`${name}: field and button stay inside the card, and the field has most of the row`, m.send && m.send.right <= m.cardRight && m.send.right >= m.cardRight - 14 && m.overflowX <= 0 && m.w >= m.cardW * 0.5, [m.w, m.cardW, m.send, m.cardRight, m.overflowX]);
  check(`${name}: it stands apart from the options, the label sits just over the field, and Send is a gap away`, m.gaps && m.gaps.above >= 10 && m.gaps.label >= 3 && m.gaps.label <= 8 && m.gaps.send >= 6, m.gaps);
  check(`${name}: it is written in the page's own type and colours, on the page's ground, with a button's corners`, m.family && m.family[0] === m.family[1] && m.color === m.ink && m.bg === m.pageBg && m.radius[0] === m.radius[1], [m.family, m.color, m.ink, m.bg, m.pageBg, m.radius]);
  check(`${name}: and has no corner to drag`, m.resize === "none", m.resize);
  await p.locator(".sc-question-text").focus(); const f = await look(p);
  check(`${name}: with the cursor in it, it has a ring in the accent`, f.outline[0] === "solid" && f.outline[1] === "2px" && f.outline[2] === f.accent, f.outline);
  if (name === "420 wide" || name === "420 wide, dark") await p.screenshot({ path: `/tmp/hreview/own_answer_${scheme}.png` });
  if (name.startsWith("the Fold")) await p.screenshot({ path: "/tmp/hreview/own_answer_280.png" });
  await p.context().close();
}

// Sending: the button, Enter, and what must not send.
{
  const p = await open([SINGLE]);
  await p.locator(".sc-question-text").fill("neither — a new paper");
  check("typing something makes Send pressable", (await look(p)).send?.disabled === false, (await look(p)).send);
  await p.locator(".sc-question button", { hasText: /^Send/ }).click();
  await p.waitForTimeout(200);
  check("Send sends what was typed", JSON.stringify(await sent(p)) === JSON.stringify([{ q1: { 0: "neither — a new paper" } }]), await sent(p));
  const after = await p.evaluate(() => ({ decided: document.querySelector(".sc-question .sc-decided")?.textContent, enabled: [...document.querySelectorAll(".sc-question button, .sc-question input, .sc-question textarea")].filter((x) => !x.disabled).length }));
  check("the card then shows it as their own words and takes no more", /neither — a new paper \(your own words\)/.test(after.decided || "") && after.enabled === 0, after);
  check("and the field is drawn as spent", (await look(p)).opacity < 1, (await look(p)).opacity);
  await p.context().close();
}
{
  const p = await open([SINGLE]);
  await p.locator(".sc-question-text").fill("두 논문 다 아님");
  // Enter that finishes a syllable still being composed is not an answer.
  await p.evaluate(() => document.querySelector(".sc-question-text").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", isComposing: true, bubbles: true, cancelable: true })));
  await p.waitForTimeout(150);
  check("Enter while a syllable is being composed sends nothing", (await sent(p)).length === 0, await sent(p));
  await p.locator(".sc-question-text").press("Shift+Enter");
  await p.waitForTimeout(150);
  check("Shift+Enter is a new line, not an answer", (await sent(p)).length === 0, await sent(p));
  const before = (await look(p)).h;
  await p.locator(".sc-question-text").fill("첫 줄\n둘째 줄\n셋째 줄\n넷째 줄");
  await p.waitForTimeout(100);
  const grown = (await look(p)).h;
  check("several lines are all shown: the field grows", (await look(p)).tag === "TEXTAREA" && grown >= before + 30, [before, grown]);
  check("and Send stays at the field's last line, the size of a button", (await look(p)).gaps.bottoms <= 2 && (await look(p)).send.h <= 50, [(await look(p)).gaps, (await look(p)).send]);
  check("and no line is cut off", (await p.evaluate(() => { const f = document.querySelector(".sc-question-text"); return f.scrollHeight - f.clientHeight; })) <= 0, grown);
  await p.locator(".sc-question-text").fill("한 줄");
  await p.waitForTimeout(100);
  check("lines taken out again make it one line again", (await look(p)).h <= 50 && (await look(p)).h < before, [before, (await look(p)).h]);
  await p.locator(".sc-question-text").fill(Array.from({ length: 60 }, (_x, i) => "줄 " + i).join("\n"));
  await p.waitForTimeout(100);
  const tall = await look(p);
  check("a very long answer does not push the card off the screen: the field stops at three tenths of it", tall.h <= tall.vh * 0.3 + 2 && tall.h >= tall.vh * 0.25, [tall.h, tall.vh]);
  await p.locator(".sc-question-text").fill("두 논문 다 아님");
  await p.locator(".sc-question-text").press("Enter");
  await p.waitForTimeout(200);
  check("Enter sends", JSON.stringify(await sent(p)) === JSON.stringify([{ q1: { 0: "두 논문 다 아님" } }]), await sent(p));
  await p.context().close();
}
{
  const p = await open([SINGLE]);
  await p.locator(".sc-question-text").fill("   ");
  check("blanks are nothing to send", (await look(p)).send?.disabled === true, (await look(p)).send);
  await p.locator(".sc-question-text").press("Enter");
  await p.waitForTimeout(150);
  check("and Enter on blanks sends nothing, and adds no line", (await sent(p)).length === 0 && (await p.locator(".sc-question-text").inputValue()) === "   ", [await sent(p), await p.locator(".sc-question-text").inputValue()]);
  await p.locator(".sc-question button", { hasText: "The card-review paper" }).click();
  await p.waitForTimeout(200);
  check("an option is still one tap", JSON.stringify(await sent(p)) === JSON.stringify([{ q1: { 0: "The card-review paper" } }]), await sent(p));
  await p.context().close();
}
// An answer that could not be sent gives the card back as it was.
{
  const p = await open([SINGLE]); p.on("dialog", (d) => d.accept());
  await p.locator(".sc-question-text").fill("a third paper");
  await p.evaluate(() => { window.__failPut = true; });
  await p.locator(".sc-question button", { hasText: /^Send/ }).click();
  await p.waitForTimeout(300);
  const back = await p.evaluate(() => { const f = document.querySelector(".sc-question-text"); return { text: f.value, field: f.disabled, send: [...document.querySelectorAll(".sc-question button")].find((x) => /^Send/.test(x.textContent)).disabled, decided: document.querySelectorAll(".sc-question .sc-decided").length }; });
  check("not sent: the words are still in the field and can be sent again", back.text === "a third paper" && back.field === false && back.send === false && back.decided === 0 && (await sent(p)).length === 0, back);
  await p.locator(".sc-question button", { hasText: /^Send/ }).click();
  await p.waitForTimeout(200);
  check("not sent: the second press sends them", JSON.stringify(await sent(p)) === JSON.stringify([{ q1: { 0: "a third paper" } }]), await sent(p));
  await p.context().close();
  const q = await open([SINGLE]); q.on("dialog", (d) => d.accept());
  await q.evaluate(() => { window.__failPut = true; });
  await q.locator(".sc-question button", { hasText: "The card-review paper" }).click();
  await q.waitForTimeout(300);
  const empty = await q.evaluate(() => ({ field: document.querySelector(".sc-question-text").disabled, send: [...document.querySelectorAll(".sc-question button")].find((x) => /^Send/.test(x.textContent)).disabled }));
  check("not sent, after an option: the field is back and Send still has nothing to send", empty.field === false && empty.send === true, empty);
  await q.context().close();
}
// A question that takes several: the same field, and Done is what sends it.
{
  const p = await open([MULTI]); const m = await look(p);
  check("several answers: the field has the same label and look", /your own words/i.test(m.label || "") && m.labelColor === m.ink && m.border && m.border[1] === m.accent && m.h >= 34, [m.label, m.border, m.h]);
  const done = () => p.evaluate(() => [...document.querySelectorAll(".sc-question button")].find((x) => /^Done/.test(x.textContent))?.disabled);
  check("several answers: Done has nothing to send yet", (await done()) === true, await done());
  await p.locator(".sc-question-text").fill("none of these");
  check("several answers: their own words alone make Done pressable", (await done()) === false, await done());
  await p.locator(".sc-question button", { hasText: /^Done/ }).click();
  await p.waitForTimeout(200);
  check("several answers: and Done sends them", JSON.stringify(await sent(p)) === JSON.stringify([{ q1: { 0: ["none of these"] } }]), await sent(p));
  await p.context().close();
}

await b.close();
console.log(failed ? `\n${failed} failed` : notAssessed ? `\nall that ran passed — ${notAssessed} not assessed` : "\nall passed");
process.exit(failed ? 1 : 0);
