// An image waiting to be sent does not take the box you type in.
// The user, 2026-12-02: "채팅창에 가로로 긴 이미지를 넣으면, 채팅창이 찌그러져서
// 글을 쓰는걸 보기힘듬. 이미지를 넣으면 구석에 가로 상한이 있어야할듯?"
// The waiting images sat IN the row with the box, 48px tall and as wide as
// their shape made them: a 1400x100 strip took the box from 885px to 207px at
// a desk, and to 26px on a phone with the page pushed 417px sideways.
// Not part of pytest. Run:  npm i playwright && node tests/browser/attach.spec.mjs
import { chromium } from "playwright";
import path from "node:path";
const PAGE = "file://" + new URL("../../src/scivo_harness/control_page.html", import.meta.url).pathname;
const SHOTS = process.env.SHOTS || "";
const b = await chromium.launch({ channel: "chrome", args: ["--no-sandbox"] });
let failed = 0, ran = 0;
const check = (name, ok, got) => { ran++; console.log(`${ok ? "ok  " : "FAIL"}  ${name}` + (ok ? "" : `   got ${JSON.stringify(got)}`)); if (!ok) failed++; };

async function open(viewport) {
  const ctx = await b.newContext({ viewport });
  const p = await ctx.newPage();
  p.on("pageerror", (e) => { console.log("FAIL  page error " + e.message); failed++; });
  await p.addInitScript(() => {
    const db = {};
    window.__puts = [];
    window.scivo = {
      pid: "p", pubId: "pub", reviewer: "owner",
      list: async () => [], get: async (n, i) => (db[n]?.[i] ? { id: i, ...db[n][i] } : null),
      put: async (n, i, data) => { window.__puts.push([n, i, JSON.parse(JSON.stringify(data))]); (db[n] = db[n] || {})[i] = data; return data; },
      update: async () => {},
      subscribeDoc: (n, i, cb) => { cb(n === "content" && i === "head" ? { id: "head", sid: "s1", rev: 1, state: "live", events: 0, chunk: 20, beat: Date.now(), beat_every: 5, started: 1, project: "T", project_id: "p", model: "m" } : null); return () => {}; },
      subscribe: (n, cb) => { cb([]); return () => {}; },
    };
    window.scivoReady = Promise.resolve(window.scivo);
  });
  await p.goto(PAGE, { waitUntil: "load" });
  await p.waitForTimeout(700);
  return p;
}
/** A picture of the given shape, as the file a person would attach. */
async function picture(p, w, h, name) {
  const b64 = await p.evaluate(([w, h]) => {
    const c = document.createElement("canvas"); c.width = w; c.height = h; const g = c.getContext("2d");
    const grad = g.createLinearGradient(0, 0, w, h); grad.addColorStop(0, "#2563eb"); grad.addColorStop(1, "#f59e0b");
    g.fillStyle = grad; g.fillRect(0, 0, w, h); g.fillStyle = "#fff"; g.font = `${Math.max(12, Math.min(w, h) / 3)}px sans-serif`; g.fillText(`${w}x${h}`, 8, Math.min(h - 6, h / 2 + 8));
    return c.toDataURL("image/png").split(",")[1];
  }, [w, h]);
  return { name, mimeType: "image/png", buffer: Buffer.from(b64, "base64") };
}
const attach = async (p, files) => {
  const had = await p.locator(".sc-chip img").count();
  await p.setInputFiles("#sc-file", files);
  await p.waitForFunction((n) => document.querySelectorAll(".sc-chip img").length === n && [...document.querySelectorAll(".sc-chip img")].every((im) => im.complete && im.naturalWidth > 0), had + files.length);
  await p.waitForTimeout(150);
};
const measure = (p) => p.evaluate(() => {
  const r = (el) => { const x = el.getBoundingClientRect(); return { left: Math.round(x.left), right: Math.round(x.right), top: Math.round(x.top), bottom: Math.round(x.bottom), w: Math.round(x.width), h: Math.round(x.height) }; };
  const input = document.getElementById("sc-input"), send = document.getElementById("sc-send");
  return { vw: document.documentElement.clientWidth, input: r(input), send: r(send),
    chips: [...document.querySelectorAll(".sc-chip")].map((c) => ({ box: r(c), img: r(c.querySelector("img")), x: r(c.querySelector("button")),
      fit: getComputedStyle(c.querySelector("img")).objectFit, label: c.querySelector("button").getAttribute("aria-label") })),
    sideways: document.documentElement.scrollWidth - document.documentElement.clientWidth };
});

for (const [width, height] of [[1100, 800], [420, 800], [280, 650]]) {
  const at = `${width}px`;
  const p = await open({ width, height });
  const before = await measure(p);
  await attach(p, [await picture(p, 1400, 100, "strip.png")]);
  let m = await measure(p);
  check(`${at}: a long strip leaves the box the width it had`, m.input.w === before.input.w, { before: before.input.w, after: m.input.w });
  check(`${at}: the waiting picture is small — no wider than 96px, 48px tall`, m.chips.length === 1 && m.chips[0].img.w <= 96 && m.chips[0].img.h === 48, m.chips);
  check(`${at}: it is above the box, not beside it`, m.chips[0].box.bottom <= m.input.top, { chip: m.chips[0].box, input: m.input });
  check(`${at}: nothing runs off the side`, m.sideways <= 0 && m.chips.every((c) => c.box.right <= m.vw), m);
  if (SHOTS) await p.screenshot({ path: path.join(SHOTS, `attach_strip_${width}.png`) });

  // More of them, of every shape: tall, square, another strip, a panorama.
  await attach(p, [await picture(p, 200, 1400, "tall.png"), await picture(p, 600, 600, "square.png"), await picture(p, 1400, 60, "strip2.png"), await picture(p, 1400, 480, "wide.png")]);
  m = await measure(p);
  check(`${at}: five waiting pictures still leave the box its width`, m.input.w === before.input.w, { before: before.input.w, after: m.input.w });
  check(`${at}: each is held to 96px by 48px, whatever its shape`, m.chips.every((c) => c.img.w <= 96 && c.img.w >= 24 && c.img.h === 48), m.chips.map((c) => c.img));
  check(`${at}: a picture that does not fit its box is cropped, not squeezed`, m.chips.every((c) => c.fit === "cover"), m.chips.map((c) => c.fit));
  check(`${at}: each remove button says which picture it removes`, m.chips.every((c, i) => c.label === "Remove image " + (i + 1)), m.chips.map((c) => c.label));
  check(`${at}: they wrap inside the screen`, m.sideways <= 0 && m.chips.every((c) => c.box.right <= m.vw && c.box.left >= 0), m.chips.map((c) => c.box));
  const xs = m.chips.map((c) => c.x);
  check(`${at}: every remove button is whole and on the screen`, xs.every((x) => x.w >= 18 && x.h >= 18 && x.right <= m.vw && x.top >= 0), xs);
  check(`${at}: Send is whole`, m.send.right <= m.vw && m.send.w >= 40, m.send);
  if (SHOTS) await p.screenshot({ path: path.join(SHOTS, `attach_five_${width}.png`) });

  // Typing with pictures waiting: the box grows as it did.
  await p.fill("#sc-input", "한 줄\n두 줄\n세 줄");
  const typed = await measure(p);
  check(`${at}: the box still grows with what is typed`, typed.input.h > before.input.h && typed.input.w === before.input.w, { before: before.input, typed: typed.input });

  // Removing one removes that one.
  // In the order chosen: strip, tall, square, strip, wide — the tall one is
  // the only picture at the least width, the square the only one 48px wide.
  const widths = m.chips.map((c) => c.img.w);
  check(`${at}: several attached at once are in the order they were chosen`, JSON.stringify(widths) === JSON.stringify([96, 32, 48, 96, 96]), widths);
  await p.locator(".sc-chip button").nth(1).click();
  const left = (await measure(p)).chips.map((c) => c.img.w);
  check(`${at}: removing the second leaves the other four, in order`, JSON.stringify(left) === JSON.stringify(widths.filter((_, i) => i !== 1)) && widths[1] === 32 && !left.includes(32), { widths, left });

  // Sent: the pictures go with the message, whole, and the tray empties.
  await p.locator("#sc-send").click(); await p.waitForTimeout(300);
  const sent = await p.evaluate(() => window.__puts.filter((x) => x[0] === "responses" || x[2]?.images).map((x) => (x[2].images || []).length));
  check(`${at}: the message carries the four pictures`, sent.includes(4), await p.evaluate(() => window.__puts.map((x) => [x[0], x[1], Object.keys(x[2])])));
  const after = await measure(p);
  check(`${at}: nothing is left waiting`, after.chips.length === 0);
  const echo = await p.evaluate(() => [...document.querySelectorAll(".sc-thumbs img")].map((im) => { const r = im.getBoundingClientRect(); return { w: Math.round(r.width), h: Math.round(r.height), right: Math.round(r.right) }; }));
  check(`${at}: in the conversation they are shown larger, inside the screen`, echo.length === 4 && echo.every((e) => e.right <= after.vw && e.h <= 120), echo);
  await p.context().close();
}
await b.close();
console.log(`\n${ran - failed} of ${ran} checks passed`);
process.exit(failed ? 1 : 0);
