// A message that is waiting is shown as waiting, over the message box, and can
// be taken back (the owner, 2026-12-15: "대기중인 메세지는 대기용 메세지를
// 풍선으로 띄우고 x 를 둬서 취소할 수 있게도 하자"). Until then a message typed
// during a turn went into the log as if it had been said, with one status line
// after it, and there was no way to take it back.
// Not part of pytest. Playwright is not installed here: link a copy in for the
// run and take the link away after —
//   ln -sfn ~/.cache/scivo-playwright/node_modules tests/browser/node_modules
//   node tests/browser/queued.spec.mjs ; rm tests/browser/node_modules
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

// 1. Typed while a turn runs: over the box, waiting, with a way to take it back.
{
  const p = await open();
  await push(p, BASE, h({}));
  await p.waitForTimeout(300);
  await say(p, "그리고 표도 넣어줘");
  let t = await tray(p);
  check("a typed message is over the message box at once, with ✕", t.length === 1 && t[0].text === "그리고 표도 넣어줘" && t[0].x && t[0].via.includes("sending"), t);
  check("and is not in the conversation yet", !(await logText(p)).includes("그리고 표도 넣어줘"), "");
  const sent = (await inbox(p))[0];
  check("it was written to the inbox under its own id", !!sent && sent.text === "그리고 표도 넣어줘" && sent.k === "inbox-" + sent.id && t[0].mid === sent.id, sent);
  // The session reads it mid-turn: its event says it is waiting, and so does the head.
  const queued = { i: 2, kind: "user", via: "web", text: "그리고 표도 넣어줘", mid: sent.id, state: "queued", t: 3 };
  await push(p, [...BASE, queued], h({ events: 3, queued: [{ mid: sent.id, i: 2, text: "그리고 표도 넣어줘" }] }));
  await p.waitForTimeout(300);
  t = await tray(p);
  check("read by a busy session: still one bubble, now saying it waits its turn", t.length === 1 && t[0].via === "you · web · waiting — the session reads it when this turn ends" && t[0].x, t);
  check("and still not in the conversation", !(await logText(p)).includes("그리고 표도 넣어줘"), await logText(p));
  check("nothing in the log says 'queued'", !(await logText(p)).toLowerCase().includes("queued"), "");
  // A second one behind it.
  await say(p, "그림은 빼고");
  const second = (await inbox(p)).find((d) => d.text === "그림은 빼고");
  await push(p, [...BASE, queued, { i: 3, kind: "user", via: "web", text: "그림은 빼고", mid: second.id, state: "queued", t: 4 }],
    h({ events: 4, queued: [{ mid: sent.id, i: 2, text: "그리고 표도 넣어줘" }, { mid: second.id, i: 3, text: "그림은 빼고" }] }));
  await p.waitForTimeout(300);
  t = await tray(p);
  check("two wait in the order they were typed", t.length === 2 && t[0].text === "그리고 표도 넣어줘" && t[1].text === "그림은 빼고", t);

  // ✕ on the second: the same inbox document is written over as cancelled.
  await p.locator('#sc-queue .sc-wait[data-mid="' + second.id + '"] .sc-wait-x').click();
  await p.waitForTimeout(150);
  const doc = (await inbox(p)).find((d) => d.k === "inbox-" + second.id);
  check("✕ writes over the same inbox document: cancelled, no words, no pictures",
    doc.cancelled === true && doc.text === "" && Array.isArray(doc.images) && doc.images.length === 0 && doc.sid === "s1" && doc.id === second.id, doc);
  // A session that reads its inbox by `seq` asks for what is newer than the
  // last it saw: written over under the old number, the cancel is never read.
  check("and under a newer seq than the message had, so a session reading by seq finds it again", doc.seq > second.seq, [second.seq, doc.seq]);
  t = await tray(p);
  check("the bubble says it is being cancelled, and ✕ cannot be pressed twice", t.length === 2 && t[1].via === "you · web · cancelling…" && t[1].off && !t[0].off, t);
  // The session drops it and says so on the event.
  await push(p, [...BASE, queued, { i: 3, kind: "user", via: "web", text: "그림은 빼고", mid: second.id, state: "cancelled", t: 4 }],
    h({ events: 4, queued: [{ mid: sent.id, i: 2, text: "그리고 표도 넣어줘" }] }));
  await p.waitForTimeout(300);
  t = await tray(p);
  check("once the session has dropped it, it leaves the tray", t.length === 1 && t[0].text === "그리고 표도 넣어줘", t);
  const struck = await p.evaluate(() => { const n = document.querySelector("#sc-log .sc-cancelled"); return n ? { text: n.innerText, struck: !!n.querySelector(".sc-struck") } : null; });
  check("and the conversation keeps it, struck, as cancelled before it was read", !!struck && struck.struck && struck.text.includes("그림은 빼고") && struck.text.includes("cancelled before the session read it"), struck);

  // The turn ends; the session takes the first. More was said in between, so
  // the place it was typed at becomes a mark and the message is said again at the end.
  const after = [...BASE, { i: 2, kind: "user", via: "web", mid: sent.id, state: "moved", t: 3 },
    { i: 3, kind: "user", via: "web", text: "그림은 빼고", mid: second.id, state: "cancelled", t: 4 },
    { i: 4, kind: "assistant", done: true, text: "정리했습니다.", t: 5 },
    { i: 5, kind: "user", via: "web", text: "그리고 표도 넣어줘", mid: sent.id, t: 6 }];
  await push(p, after, h({ events: 6, queued: [] }));
  await p.waitForTimeout(300);
  check("taken: nothing waits", (await tray(p)).length === 0, await tray(p));
  const order = await p.evaluate(() => { const t = document.getElementById("sc-log").innerText; return [t.indexOf("정리했습니다."), t.indexOf("그리고 표도 넣어줘"), t.split("그리고 표도 넣어줘").length - 1]; });
  check("and it is in the conversation once, after what was said before it was taken", order[0] >= 0 && order[1] > order[0] && order[2] === 1, order);
  const said = await p.evaluate(() => [...document.querySelectorAll("#sc-log .sc-user")].filter((n) => !n.hidden && n.getBoundingClientRect().height > 0).length);
  check("the place it was typed at leaves no empty bubble behind: three of mine in the conversation", said === 3, said);
  check("the tray takes no room when it is empty", await p.evaluate(() => document.getElementById("sc-queue").getBoundingClientRect().height === 0), "");
  await p.close();
}

// 2. ✕ before the session has read it at all: it is never in the conversation.
{
  const p = await open();
  await push(p, BASE, h({}));
  await say(p, "아 이건 아니다");
  const sent = (await inbox(p))[0];
  await p.locator("#sc-queue .sc-wait-x").click();
  await p.waitForTimeout(150);
  const doc = (await inbox(p))[0];
  check("taken back before it was read: the document says cancelled and carries no words", doc.cancelled === true && doc.text === "" && doc.id === sent.id, doc);
  check("the bubble is gone", (await tray(p)).length === 0, await tray(p));
  check("and nothing of it is in the conversation", !(await logText(p)).includes("아 이건 아니다"), "");
  check("the box is not refilled, and nothing is reported as a failure", (await p.inputValue("#sc-input")) === "" && !(p.__alerts || []).length, p.__alerts);
  await p.close();
}

// 3. Too late: the session had started on it. The message says so.
{
  const p = await open();
  await push(p, BASE, h({}));
  await say(p, "이것도 해줘");
  const sent = (await inbox(p))[0];
  await push(p, [...BASE, { i: 2, kind: "user", via: "web", text: "이것도 해줘", mid: sent.id, state: "queued", t: 3 }], h({ events: 3, queued: [{ mid: sent.id, i: 2, text: "이것도 해줘" }] }));
  await p.waitForTimeout(250);
  await p.locator("#sc-queue .sc-wait-x").click();
  await p.waitForTimeout(100);
  await push(p, [...BASE, { i: 2, kind: "user", via: "web", text: "이것도 해줘", mid: sent.id, t: 3, note: "not cancelled — the session had already started on this message" }], h({ events: 3, queued: [] }));
  await p.waitForTimeout(300);
  check("a cancel that came too late: the bubble is gone from the tray", (await tray(p)).length === 0, await tray(p));
  const note = await p.evaluate(() => document.querySelector("#sc-log .sc-user-note")?.textContent || "");
  check("and the message in the conversation says it was not cancelled", note.includes("not cancelled") && (await logText(p)).includes("이것도 해줘"), note);
  await p.close();
}

// 4. The cancel could not be written: the bubble comes back, and the page says so.
{
  const p = await open(420, { failPut: true });
  await push(p, BASE, h({}));
  await say(p, "취소가 안 되는 경우");
  await p.locator("#sc-queue .sc-wait-x").click();
  await p.waitForTimeout(200);
  const t = await tray(p);
  check("a cancel that failed leaves the message waiting, ✕ usable again", t.length === 1 && !t[0].off && t[0].via.includes("sending"), t);
  check("and says it was not cancelled", (p.__alerts || []).some((a) => a.startsWith("Not cancelled:")), p.__alerts);
  check("the inbox document still carries the words", (await inbox(p))[0].text === "취소가 안 되는 경우" && !(await inbox(p))[0].cancelled, await inbox(p));
  await p.close();
}

// 4b. Taken back while the send was still on its way, and the send then
// fails: that is not a message that failed to send — it is not put back in
// the box, and nothing is reported.
{
  const p = await open(420, { slowFailSend: true });
  await push(p, BASE, h({}));
  await p.fill("#sc-input", "보내는 중에 취소"); await p.keyboard.press("Enter");
  await p.waitForTimeout(100);
  await p.locator("#sc-queue .sc-wait-x").click();
  await p.waitForTimeout(600);
  check("cancelled while still being sent, and the send failed: the box is not refilled", (await p.inputValue("#sc-input")) === "", await p.inputValue("#sc-input"));
  check("and no failure is reported for a message that was taken back", !(p.__alerts || []).length && (await tray(p)).length === 0, p.__alerts);
  await p.close();
}
// 4c. The same failing send, not cancelled: the words go back in the box.
{
  const p = await open(420, { slowFailSend: true });
  await push(p, BASE, h({}));
  await p.fill("#sc-input", "안 보내진 것"); await p.keyboard.press("Enter");
  await p.waitForTimeout(700);
  check("a send that failed puts the words back and says so", (await p.inputValue("#sc-input")) === "안 보내진 것" && (p.__alerts || []).some((a) => a.startsWith("Not sent:")) && (await tray(p)).length === 0, [await p.inputValue("#sc-input"), p.__alerts]);
  await p.close();
}

// 5. A page opened later: the waiting message is 60 events up, in a chunk the
// page does not load. The head lists it, so it is shown, and its chunk is fetched.
{
  const p = await open();
  const filler = (k) => Array.from({ length: 20 }, (_, j) => ({ i: k * 20 + j, kind: "status", text: `event ${k * 20 + j}`, t: 1 }));
  await p.evaluate(({ chunks, h }) => {
    for (const [k, events] of chunks) window.__push("content", "log-s1-" + String(k).padStart(4, "0"), { events });
    window.__push("content", "head", h);
  }, { chunks: [[0, filler(0).map((e) => (e.i === 7 ? { i: 7, kind: "user", via: "web", text: "한참 전에 보낸 것", mid: "m7", state: "queued", t: 1, images: [] } : e))], [1, filler(1)], [2, filler(2)], [3, filler(3)]],
       h: h({ events: 80, queued: [{ mid: "m7", i: 7, text: "한참 전에 보낸 것" }] }) });
  await p.waitForTimeout(700);
  const t = await tray(p);
  check("a message waiting far up the log is over the box on a freshly opened page", t.length === 1 && t[0].text === "한참 전에 보낸 것" && t[0].x && t[0].via.includes("waiting"), t);
  check("the chunks in between were not fetched for it", await p.evaluate(() => !window.__fetched.includes("log-s1-0001")), await p.evaluate(() => window.__fetched));
  await p.locator("#sc-queue .sc-wait-x").click();
  await p.waitForTimeout(150);
  const doc = (await inbox(p)).find((d) => d.k === "inbox-m7");
  check("and it can be cancelled from there, under the id the session knows it by", !!doc && doc.cancelled === true && doc.id === "m7", await inbox(p));
  await p.close();
}

// 5b. The head lists a message whose chunk has not come (or never does): what
// the head has of it is shown, with the count of its pictures.
{
  const p = await open();
  const filler = (k) => Array.from({ length: 20 }, (_, j) => ({ i: k * 20 + j, kind: "status", text: `event ${k * 20 + j}`, t: 1 }));
  await p.evaluate(({ chunks, h }) => {
    for (const [k, events] of chunks) window.__push("content", "log-s1-" + String(k).padStart(4, "0"), { events });
    window.__push("content", "head", h);
  }, { chunks: [[2, filler(2)], [3, filler(3)]], h: h({ events: 80, queued: [{ mid: "m9", i: 9, text: "청크가 아직 안 온 것", images: 2 }] }) });
  await p.waitForTimeout(600);
  const t = await tray(p);
  const more = await p.evaluate(() => document.querySelector("#sc-queue .sc-wait")?.innerText || "");
  check("listed by the head and not loaded: shown from the head, with ✕", t.length === 1 && t[0].text === "청크가 아직 안 온 것" && t[0].x && t[0].mid === "m9", t);
  check("and it says how many pictures came with it", more.includes("with 2 image(s)"), more);
  await p.close();
}

// 6. The session ends, or stops answering, with a message still waiting.
{
  const p = await open();
  const q = { i: 2, kind: "user", via: "web", text: "기다리던 것", mid: "m2", state: "queued", t: 3 };
  await push(p, [...BASE, q], h({ events: 3, queued: [{ mid: "m2", i: 2, text: "기다리던 것" }] }));
  await p.waitForTimeout(300);
  await push(p, [...BASE, q], h({ events: 3, state: "ended", queued: [{ mid: "m2", i: 2, text: "기다리던 것" }] }));
  await p.waitForTimeout(400);
  const t = await tray(p);
  check("a session that ended before it got to the message: the bubble says it was not read", t.length === 1 && t[0].via.includes("not read — the session ended"), t);
  // Taken back there: nobody is left to confirm it, so the bubble does not
  // sit at "cancelling…" for ever; the document still says cancelled, and
  // the next session is not handed it.
  await p.locator("#sc-queue .sc-wait-x").click();
  await p.waitForTimeout(200);
  check("✕ at a session that has ended: the bubble goes without waiting for an answer", (await tray(p)).length === 0, await tray(p));
  check("and the inbox says cancelled, for whichever session reads it next", (await inbox(p)).some((d) => d.k === "inbox-m2" && d.cancelled === true && d.text === ""), await inbox(p));
  await p.close();
}

// 7. A phone's cover screen: the tray, the words and ✕ fit, and ✕ can be pressed.
for (const width of [360, 280]) {
  const p = await open(width, { touch: true });
  await push(p, BASE, h({}));
  await say(p, "아주긴문장을띄어쓰기없이계속써서화면밖으로나가는지보는대기메시지입니다 그리고 띄어쓰기가 있는 뒷부분도 꽤 길게 이어집니다 세 줄을 넘기면 줄여서 보여야 합니다 네 번째 줄 다섯 번째 줄");
  await say(p, "둘째");
  const m = await p.evaluate(() => {
    const box = document.getElementById("sc-queue").getBoundingClientRect();
    const nodes = [...document.querySelectorAll("#sc-queue .sc-wait")];
    const first = nodes[0].getBoundingClientRect(), x = nodes[0].querySelector(".sc-wait-x").getBoundingClientRect();
    const txt = nodes[0].querySelector(".sc-wait-text").getBoundingClientRect();
    const input = document.getElementById("sc-input").getBoundingClientRect();
    return { n: nodes.length, sideways: document.documentElement.scrollWidth > window.innerWidth + 1, right: first.right <= window.innerWidth + 1, left: first.left >= -1,
      xw: Math.round(x.width), xh: Math.round(x.height), xin: x.right <= first.right + 1 && x.top >= first.top - 1, overlap: txt.right > x.left + 1 && txt.top < x.bottom - 1 && txt.bottom > x.top + 1,
      above: box.bottom <= input.top + 1, boxH: Math.round(box.height), inputOn: input.bottom <= window.innerHeight + 1,
      lines: txt.height / parseFloat(getComputedStyle(nodes[0].querySelector(".sc-wait-text")).lineHeight) };
  });
  check(`${width}px: a long message shows three lines, not all of it`, m.lines > 2.5 && m.lines < 3.5, m.lines);
  check(`${width}px: both bubbles are inside the screen, with no sideways scroll`, m.n === 2 && !m.sideways && m.right && m.left, m);
  check(`${width}px: ✕ is a finger's width and inside its bubble, clear of the words`, m.xw >= 40 && m.xh >= 40 && m.xin && !m.overlap, m);
  check(`${width}px: the tray sits above the message box, which is still on the screen`, m.above && m.inputOn && m.boxH <= 0.3 * 800 + 1, m);
  await p.locator("#sc-queue .sc-wait-x").first().tap();
  await p.waitForTimeout(150);
  const t = await tray(p);
  check(`${width}px: tapping ✕ takes that one back and leaves the other`, t.length === 1 && t[0].text === "둘째", t);
  // More than the tray can show: it scrolls, and the one just typed is in view.
  for (const text of ["셋째 메시지도 세 줄을 채울 만큼 길게 씁니다 계속 이어서 씁니다 조금 더 씁니다 더 더 더", "넷째 메시지도 세 줄을 채울 만큼 길게 씁니다 계속 이어서 씁니다 조금 더 씁니다 더 더 더", "다섯째"]) await say(p, text);
  const s = await p.evaluate(() => {
    const box = document.getElementById("sc-queue"), b = box.getBoundingClientRect();
    const last = box.lastElementChild.getBoundingClientRect(), input = document.getElementById("sc-input").getBoundingClientRect();
    return { n: box.children.length, scrolls: box.scrollHeight > box.clientHeight + 1, lastIn: last.top >= b.top - 1 && last.bottom <= b.bottom + 1,
      tall: Math.round(b.height), inputOn: input.bottom <= window.innerHeight + 1, lastText: box.lastElementChild.querySelector(".sc-wait-text").textContent };
  });
  check(`${width}px: four waiting — the tray scrolls inside a third of the screen, the newest whole and in view`, s.n === 4 && s.scrolls && s.lastIn && s.lastText === "다섯째" && s.tall <= 241 && s.inputOn, s);
  await p.close();
}

// 8. Another session takes the page over: what waited on the last one is not
// drawn as waiting on this one.
{
  const p = await open();
  await push(p, [...BASE, { i: 2, kind: "user", via: "web", text: "앞 세션에 보낸 것", mid: "m2", state: "queued", t: 3 }], h({ events: 3, queued: [{ mid: "m2", i: 2, text: "앞 세션에 보낸 것" }] }));
  await say(p, "이것도 앞 세션에");
  check("two wait on the first session", (await tray(p)).length === 2, await tray(p));
  await p.evaluate((hd) => { window.__push("content", "log-s2-0000", { sid: "s2", k: 0, events: [{ i: 0, kind: "status", text: "started", t: 9 }] }); window.__push("content", "head", hd); },
    head({ sid: "s2", rev: 1, events: 1, started: 2 }));
  await p.waitForTimeout(500);
  check("a new session on the page: nothing is drawn as waiting on it", (await tray(p)).length === 0, await tray(p));
  await p.close();
}

await b.close();
console.log(failed ? `\n${failed} FAILED` : "\nall passed");
process.exit(failed ? 1 : 0);
