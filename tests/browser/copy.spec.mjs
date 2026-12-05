// A code block in the conversation has a button that copies it.
// The user, 2026-12-05: "채팅 세션에 코드 블럭 복사 버튼이 있으면 좋겟네".
// A command the session wrote had to be selected by dragging — on a phone,
// inside a block that scrolls sideways.
//
// Served over http://127.0.0.1 (a secure context: the clipboard needs one),
// the page both on its own and inside a same-origin frame, which is how the
// dashboard's dock holds it. What lands on the clipboard is read back.
// Not part of pytest. Run:  npm i playwright && node tests/browser/copy.spec.mjs
import { chromium } from "playwright";
import http from "node:http"; import fs from "node:fs"; import path from "node:path";
import { fileURLToPath } from "node:url";
const here = path.dirname(fileURLToPath(import.meta.url));
const PAGE = fs.readFileSync(path.join(here, "../../src/scivo_harness/control_page.html"), "utf8");
const doc = (body) => `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"></head><body style="margin:0">${body}</body></html>`;
const server = http.createServer((req, res) => {
  res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
  res.end(req.url.startsWith("/framed") ? doc('<iframe src="/page" style="border:0;width:100vw;height:100vh"></iframe>') : doc(PAGE));
});
await new Promise((r) => server.listen(8794, "127.0.0.1", r));
const SHOTS = process.env.SHOTS || "";
const b = await chromium.launch({ channel: "chrome", args: ["--no-sandbox"] });
let failed = 0, ran = 0;
const check = (name, ok, got) => { ran++; console.log(`${ok ? "ok  " : "FAIL"}  ${name}` + (ok ? "" : `   got ${JSON.stringify(got)}`)); if (!ok) failed++; };

const PY = 'def f(x):\n\treturn x < 3 and "a&b"  \n\nprint(f(1))';
const SH = "ssh node2 'python3 vh_h3/h3_run.py --mode i2v --image the-lingering-gaze_c1_start.png --prompt \"그녀가 천천히 돌아본다\" --length 124 --w 768 --h 1152 --out the-lingering-gaze_c1'";
const HTML = '<p style="color:red">hello</p>';
const PLAIN = "no language here\n  indented `ticks` stay";
const TEXT = "명령은 이렇습니다.\n\n```python\n" + PY + "\n```\n\n한 줄로 길게:\n\n```bash\n" + SH + "\n```\n\n글 안의 `inline code` 는 그대로입니다.\n\n```html\n" + HTML + "\n```\n\n```\n" + PLAIN + "\n```\n";

async function open({ width = 900, height = 800, framed = false, done = true, text = TEXT } = {}) {
  const ctx = await b.newContext({ viewport: { width, height }, permissions: ["clipboard-read", "clipboard-write"] });
  const p = await ctx.newPage();
  p.on("pageerror", (e) => { console.log("FAIL  page error " + e.message); failed++; });
  await ctx.addInitScript(() => {
    if (window.top !== window && location.pathname !== "/page") return;
    if (location.pathname.startsWith("/framed")) return;
    const db = {}; const subs = new Map(); const key = (n, i) => n + "/" + i;
    window.__push = (n, i, d) => { (db[n] = db[n] || {})[i] = d; for (const cb of subs.get(key(n, i)) || []) cb({ id: i, ...d }); };
    window.scivo = { pid: "p", pubId: "pub", reviewer: "owner", list: async () => [], get: async (n, i) => (db[n]?.[i] ? { id: i, ...db[n][i] } : null),
      put: async (n, i, d) => d, update: async () => {},
      subscribeDoc: (n, i, cb) => { const k = key(n, i); if (!subs.has(k)) subs.set(k, new Set()); subs.get(k).add(cb); cb(db[n]?.[i] ? { id: i, ...db[n][i] } : null); return () => subs.get(k).delete(cb); },
      subscribe: (n, cb) => { cb([]); return () => {}; } };
    window.scivoReady = Promise.resolve(window.scivo);
  });
  await p.goto("http://127.0.0.1:8794/" + (framed ? "framed" : "page"), { waitUntil: "load" });
  const f = framed ? p.frames().find((x) => x.url().endsWith("/page")) : p.mainFrame();
  await f.waitForFunction(() => !!window.__push); await p.waitForTimeout(800);
  const send = (t, isDone) => f.evaluate(([t, isDone]) => {
    window.__push("content", "log-s1-0000", { events: [{ i: 0, t: Date.now(), kind: "assistant", text: t, done: isDone }] });
    window.__push("content", "head", { sid: "s1", rev: Date.now(), state: "live", events: 1, chunk: 20, beat: Date.now(), beat_every: 5, started: 1, project: "T", project_id: "p", model: "m" });
  }, [t, isDone]);
  await send(text, done); await p.waitForTimeout(500);
  return { p, f, send, ctx };
}
const clip = (f) => f.evaluate(() => navigator.clipboard.readText());
const blocks = (f) => f.evaluate(() => [...document.querySelectorAll(".sc-md pre")].map((pre) => {
  const r = (el) => { const x = el.getBoundingClientRect(); return { l: Math.round(x.left), r: Math.round(x.right), t: Math.round(x.top), b: Math.round(x.bottom), w: Math.round(x.width), h: Math.round(x.height) }; };
  const box = pre.closest(".sc-codeblock"); const buttons = box ? [...box.querySelectorAll("button")] : [];
  return { buttons: buttons.length, label: buttons[0]?.getAttribute("aria-label") || null, text: buttons[0]?.textContent || null,
    lang: box?.querySelector(".sc-codelang")?.textContent ?? null, pre: r(pre), button: buttons[0] ? r(buttons[0]) : null, box: box ? r(box) : null,
    scrolls: [pre, pre.querySelector("code")].some((el) => el.scrollWidth > el.clientWidth) };
}));
const press = (f, n) => f.locator(".sc-codeblock button").nth(n).click();

// 1. Every block has one; inline code has none; what is copied is the block, exactly.
{
  const { p, f } = await open();
  const m = await blocks(f);
  check("each of the four blocks has exactly one copy button", m.length === 4 && m.every((x) => x.buttons === 1), m.map((x) => x.buttons));
  check("the button is named for what it does", m.every((x) => x.label === "Copy code" && x.text === "Copy"), m.map((x) => [x.label, x.text]));
  check("the block says its language, and says nothing when it has none", JSON.stringify(m.map((x) => x.lang)) === JSON.stringify(["python", "bash", "html", ""]), m.map((x) => x.lang));
  check("inline code has no button", await f.evaluate(() => document.querySelectorAll(".sc-md p button, .sc-md :not(pre) > code + button").length) === 0);
  check("the button is above the code, not on top of it", m.every((x) => x.button.b <= x.pre.t + 1), m.map((x) => [x.button, x.pre.t]));
  for (const [n, want, name] of [[0, PY, "a tab, a trailing space, < & and quotes"], [1, SH, "one long line with Korean"], [2, HTML, "html"], [3, PLAIN, "a block with no language"]]) {
    await press(f, n);
    const got = await clip(f);
    check(`copied exactly: ${name}`, got === want, got);
  }
  await p.waitForTimeout(2100);
  await press(f, 0); await p.waitForTimeout(200);
  check("it says so, on that block only", JSON.stringify((await blocks(f)).map((x) => x.text)) === JSON.stringify(["Copied", "Copy", "Copy", "Copy"]), (await blocks(f)).map((x) => x.text));
  await p.waitForTimeout(2100);
  check("and goes back", (await blocks(f))[0].text === "Copy", (await blocks(f))[0].text);
  check("the rendered html preview still follows its block", await f.evaluate(() => { const pre = document.querySelectorAll(".sc-md pre")[2]; const box = pre.closest(".sc-codeblock"); return box?.nextElementSibling?.className === "sc-preview-label" && box.nextElementSibling.nextElementSibling?.tagName === "IFRAME"; }));
  if (SHOTS) await p.screenshot({ path: path.join(SHOTS, "copy_900.png") });
  await p.context().close();
}

// 2. A phone: on the screen, a thumb's size, and it stays put while the code scrolls.
for (const width of [360, 280]) {
  const { p, f } = await open({ width, height: 700 });
  const m = await blocks(f);
  check(`${width}px: every button is on the screen`, m.every((x) => x.button.r <= width && x.button.l >= 0), m.map((x) => x.button));
  check(`${width}px: a button is 44px to a thumb`, m.every((x) => x.button.h >= 44 && x.button.w >= 44), m.map((x) => x.button));
  check(`${width}px: nothing runs off the side`, await f.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth) <= 0);
  check(`${width}px: the long line scrolls inside its block`, m[1].scrolls === true, m[1]);
  const before = m[1].button;
  const moved = await f.evaluate(() => { const pre = document.querySelectorAll(".sc-md pre")[1]; let n = 0; for (const el of [pre, pre.querySelector("code")]) { el.scrollLeft = 400; n += el.scrollLeft; } return n; });
  check(`${width}px: (the code did scroll)`, moved > 0, moved);
  const after = (await blocks(f))[1].button;
  check(`${width}px: the button does not scroll away with the code`, after.l === before.l && after.t === before.t, { before, after });
  await press(f, 1);
  check(`${width}px: and copies`, (await clip(f)) === SH);
  if (SHOTS) await p.screenshot({ path: path.join(SHOTS, `copy_${width}.png`) });
  await p.context().close();
}

// 2b. Tabs. marked 12 turned every tab into four spaces before the block was
// rendered, so a Makefile was shown, and would have been copied, broken.
{
  const MAKE = "all:\n\tgcc -o x x.c\n\t@echo done";
  const TSV = "```\ngene\tTPM\nAT1G01010\t12.5";   // a ``` line does not close a ~~~ block
  const DEEP = "```python\n\tdeep";                   // nor does a fence that names a language close anything
  const INNER = "```\n\tinside\n```";
  const text = "Makefile:\n\n```make\n" + MAKE + "\n```\n\n~~~tsv\n" + TSV + "\n~~~\n\n````md\n" + INNER + "\n````\n\n```\n" + DEEP + "\n```\n\n<div>\n```\n\tin html\n```\n</div>\n\n```js` is not a fence\n\n\tindented block\n\n- a\n\t- nested by a tab\n\n1. in a list:\n\n    ```\n    \tx\n    ```\n\n끝.";
  const { p, f } = await open({ text });
  for (const [n, want, name] of [[0, MAKE, "a Makefile keeps its tabs"], [1, TSV, "a ~~~ block keeps its tabs"], [2, INNER, "a longer fence holding a shorter one"], [3, DEEP, "a fence line that names a language, inside a block"]]) {
    await press(f, n);
    check(`copied exactly: ${name}`, (await clip(f)) === want, await clip(f));
  }
  check("the tab is in what is shown too, four columns wide", await f.evaluate(() => { const c = document.querySelector(".sc-md pre code"); return c.textContent.includes("\tgcc") && getComputedStyle(c).tabSize === "4"; }));
  check("a tab outside a block still nests a list, as before", await f.evaluate(() => !!document.querySelector(".sc-md ul ul")));
  check("a line that only looks like a fence does not swallow the indented block after it", await f.evaluate(() => [...document.querySelectorAll(".sc-md pre code")].some((c) => c.textContent.trim() === "indented block")));
  check("nothing of the held character is left on the page", await f.evaluate(() => !document.querySelector(".sc-md").textContent.includes("\uE000")));
  await p.context().close();
  // A message that already holds the private-use character is left alone.
  const odd = await open({ text: "odd \uE000 char\n\n```\n\tx\n```" });
  check("a message holding that character itself is rendered with it", await odd.f.evaluate(() => document.querySelector(".sc-md p").textContent === "odd \uE000 char"));
  await odd.p.context().close();
}

// 3. Inside the dashboard's frame.
{
  const { p, f } = await open({ framed: true });
  await press(f, 1);
  check("in a same-origin frame, as the dock holds the page, it copies", (await clip(f)) === SH, await clip(f));
  await p.context().close();
}

// 4. A reply still being written: one button per block, and it copies what is there.
{
  const part = "지금 쓰는 중:\n\n```python\nprint(1)\nprint(";
  const { p, f, send } = await open({ done: false, text: part });
  await send(part + "2)", false); await p.waitForTimeout(300);
  await send(part + "2)\n```\n\n끝.", true); await p.waitForTimeout(400);
  const m = await blocks(f);
  check("after three renders of one message there is still one button", m.length === 1 && m[0].buttons === 1, m.map((x) => x.buttons));
  await press(f, 0);
  check("and it copies the finished block", (await clip(f)) === "print(1)\nprint(2)", await clip(f));
  await p.context().close();
}

// 5. No clipboard API (an older browser, a page not served securely): the old way works.
{
  const { p, f } = await open();
  await f.evaluate(() => { Object.defineProperty(navigator.clipboard, "writeText", { value: () => Promise.reject(new Error("blocked")), configurable: true }); });
  await press(f, 3);
  await p.waitForTimeout(200);
  check("when the clipboard API refuses, the block is still copied", (await clip(f)) === PLAIN, await clip(f));
  check("and it says Copied", (await blocks(f))[3].text === "Copied", (await blocks(f))[3].text);
  check("and the button is still where the keyboard is", await f.evaluate(() => document.activeElement === document.querySelectorAll(".sc-codeblock button")[3]));
  check("and nothing is left behind on the page", await f.evaluate(() => document.querySelectorAll("textarea").length) === 1, await f.evaluate(() => document.querySelectorAll("textarea").length));
  await p.context().close();
}

// 6. Nothing works: it says so, and leaves the code selected to copy by hand.
{
  const { p, f } = await open();
  await f.evaluate(() => {
    Object.defineProperty(navigator.clipboard, "writeText", { value: () => Promise.reject(new Error("blocked")), configurable: true });
    document.execCommand = () => false;
  });
  await press(f, 0);
  await p.waitForTimeout(200);
  const m = await blocks(f);
  check("when nothing can copy, the button says so", m[0].text === "Not copied — selected", m[0].text);
  check("and the code is selected, ready to copy by hand", (await f.evaluate(() => String(getSelection()))).replace(/\r/g, "") === PY, await f.evaluate(() => String(getSelection())));
  await p.context().close();
}

await b.close(); server.close();
console.log(`\n${ran - failed} of ${ran} checks passed`);
process.exit(failed ? 1 : 0);
