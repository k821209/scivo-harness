// A local video the session referred to plays in the chat.
// The user, 2026-11-29: "우리 채팅창에 이미지를 보여줄 수 있듯, mp4도 플레이
// 가능하게 해보자."
// Not part of pytest. Needs ffmpeg with an H.264 encoder to make the clip.
// Run:  npm i playwright && node tests/browser/video.spec.mjs
import { chromium } from "playwright";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const PAGE = "file://" + new URL("../../src/scivo_harness/control_page.html", import.meta.url).pathname;
const dir = fs.mkdtempSync(path.join(os.tmpdir(), "scivo-video-"));
const clip = path.join(dir, "clip.mp4");
try {
  const encoders = execFileSync("ffmpeg", ["-hide_banner", "-encoders"], { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] });
  const enc = ["libx264", "libopenh264"].find((e) => encoders.includes(e));
  if (!enc) throw new Error("no H.264 encoder");
  execFileSync("ffmpeg", ["-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30",
    "-f", "lavfi", "-i", "sine=frequency=440", "-t", "4", "-c:v", enc, "-b:v", "500k", "-pix_fmt", "yuv420p", "-c:a", "aac",
    "-movflags", "+faststart", clip]);
  // A vertical clip, the shape of a short.
  execFileSync("ffmpeg", ["-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=360x640:rate=30",
    "-t", "2", "-c:v", enc, "-b:v", "400k", "-pix_fmt", "yuv420p", "-movflags", "+faststart", path.join(dir, "tall.mp4")]);
} catch (e) {
  console.log("NOT ASSESSED: could not make a test clip with ffmpeg — " + e.message);
  process.exit(2);
}

const b = await chromium.launch({ channel: "chrome", args: ["--no-sandbox", "--autoplay-policy=no-user-gesture-required", "--allow-file-access-from-files"] });
let failed = 0;
const check = (name, ok, got) => { console.log(`${ok ? "ok  " : "FAIL"}  ${name}` + (ok ? "" : `   got ${JSON.stringify(got)}`)); if (!ok) failed++; };

async function open({ viewport = { width: 420, height: 800 }, media = "ok" } = {}) {
  const p = await b.newPage({ viewport });
  p.on("pageerror", (e) => { console.log("FAIL  page error " + e.message); failed++; });
  await p.addInitScript(([media, clipUrl]) => {
    const db = {}; const subs = new Map();
    const key = (n, i) => n + "/" + i;
    const notify = (n, i) => { for (const cb of subs.get(key(n, i)) || []) cb(db[n]?.[i] ? { id: i, ...db[n][i] } : null); };
    window.__push = (n, i, doc) => { (db[n] = db[n] || {})[i] = doc; notify(n, i); };
    window.__asked = [];
    window.scivo = {
      pid: "p", pubId: "pub", reviewer: "owner",
      list: async () => [], get: async (n, i) => (db[n]?.[i] ? { id: i, ...db[n][i] } : null),
      put: async (n, i, data) => { (db[n] = db[n] || {})[i] = { ...(db[n][i] || {}), ...data }; return data; },
      update: async () => {},
      subscribeDoc: (n, i, cb) => { const k = key(n, i); if (!subs.has(k)) subs.set(k, new Set()); subs.get(k).add(cb); cb(db[n]?.[i] ? { id: i, ...db[n][i] } : null); return () => subs.get(k).delete(cb); },
      subscribe: (n, cb) => { cb([]); return () => {}; },
    };
    if (media !== "absent") window.scivo.mediaUrl = async (path) => {
      window.__asked.push(path);
      if (media === "refused") throw new Error("permission denied");
      if (media === "broken") return "data:video/mp4;base64,AAAA";
      return /tall/.test(path) ? clipUrl.replace("clip.mp4", "tall.mp4") : clipUrl;
    };
    window.scivoReady = Promise.resolve(window.scivo);
  }, [media, "file://" + clip]);
  await p.goto(PAGE, { waitUntil: "load" });
  await p.waitForTimeout(900);
  return p;
}
const HEAD = { sid: "s1", rev: 1, state: "live", events: 1, chunk: 20, beat: Date.now(), beat_every: 5, started: 1, project: "T", project_id: "p", model: "m" };
async function say(p, text, rev = 1) {
  await p.evaluate(([head, text, rev]) => {
    window.__push("content", "log-s1-0000", { events: [{ i: 0, t: Date.now(), kind: "assistant", text, done: true }] });
    window.__push("content", "head", { ...head, rev, beat: Date.now() });
  }, [HEAD, text, rev]);
  await p.waitForTimeout(600);
}
const READY = "Here is the render:\n\n![the render](#scivo-video:media/c6134b6d291828d6ddecf01f2696ee77.mp4)\n\nDone.";

// 1. A video that is there: a player, and it plays.
{
  const p = await open();
  await say(p, READY);
  await p.waitForFunction(() => { const v = document.querySelector(".sc-video video"); return v && v.readyState >= 1; }, null, { timeout: 8000 }).catch(() => {});
  const got = await p.evaluate(async () => {
    const v = document.querySelector(".sc-video video"); if (!v) return { video: false, html: document.querySelector(".sc-assistant")?.innerHTML.slice(0, 300) };
    v.muted = true; await v.play(); const at = v.currentTime; await new Promise((r) => setTimeout(r, 1200));
    const box = v.getBoundingClientRect(), log = document.getElementById("sc-log").getBoundingClientRect();
    return { video: true, controls: v.controls, inline: v.playsInline, preload: v.getAttribute("preload"), w: v.videoWidth, dur: Math.round(v.duration), advanced: v.currentTime - at,
             fits: box.right <= log.right + 1 && box.width > 100, cap: document.querySelector(".sc-video-cap")?.textContent,
             imgs: document.querySelectorAll('.sc-assistant img').length, asked: window.__asked,
             // The words, not the line that says when: that one is the bubble's own.
             around: [...document.querySelector(".sc-assistant").childNodes].filter((n) => !(n.classList && n.classList.contains("sc-via"))).map((n) => n.textContent).join("").replace(/\s+/g, " ").trim(),
             inP: !!v.closest("p") };
  });
  check("a video the session uploaded is a player, not a broken picture", got.video === true && got.imgs === 0, got);
  check("it has controls, plays inline on a phone, and loads only its header until asked", got.controls && got.inline && got.preload === "metadata", got);
  check("it plays: the picture is decoded and time moves", got.w === 640 && got.dur === 4 && got.advanced > 0.5, got);
  check("the caption is under it, and the words around it are where they were", got.cap === "the render" && /^Here is the render:.*Done\.$/.test(got.around), got);
  check("the page asked its host for that path, once", JSON.stringify(got.asked) === JSON.stringify(["media/c6134b6d291828d6ddecf01f2696ee77.mp4"]), got.asked);
  check("it is no wider than the conversation, and not inside a paragraph", got.fits && got.inP === false, got);
  await p.screenshot({ path: "/tmp/hreview/video_420.png" });

  // 2. The message is drawn again (another video's upload finished): not asked again.
  await say(p, READY + "\n\n![second](#scivo-video:media/c6134b6d291828d6ddecf01f2696ee77.mp4)", 2);
  const again = await p.evaluate(() => ({ asked: window.__asked.length, players: document.querySelectorAll(".sc-video video").length }));
  check("drawn again with the same video twice: two players, the host asked once in all", again.players === 2 && again.asked === 1, again);
  await p.close();
}
// 3. Still uploading.
{
  const p = await open();
  await say(p, "Rendering done.\n\n![weather_1129.mp4](#scivo-video-pending:v3)");
  const got = await p.evaluate(() => ({ note: document.querySelector(".sc-video-note")?.textContent, video: !!document.querySelector("video"), imgs: document.querySelectorAll(".sc-assistant img").length, asked: window.__asked.length }));
  check("while it uploads: a note that says so, with the name — no player, no broken picture, nothing asked", /uploading video — weather_1129\.mp4/.test(got.note || "") && !got.video && got.imgs === 0 && got.asked === 0, got);
  // …and then it arrives.
  await say(p, "Rendering done.\n\n![weather_1129.mp4](#scivo-video:media/aa.mp4)", 2);
  await p.waitForFunction(() => document.querySelector(".sc-video video"), null, { timeout: 5000 }).catch(() => {});
  check("when the upload is done the note becomes the player", await p.evaluate(() => !!document.querySelector(".sc-video video") && !document.querySelector(".sc-video-note")));
  await p.close();
}
// 4. The host refuses.
{
  const p = await open({ media: "refused" });
  await say(p, READY);
  const got = await p.evaluate(() => ({ note: document.querySelector(".sc-video-note")?.textContent, cls: document.querySelector(".sc-video-note")?.className, video: !!document.querySelector("video") }));
  check("a video the host will not give says so, with the reason and the name", /video not available: the render — permission denied/.test(got.note || "") && /error/.test(got.cls || "") && !got.video, got);
  await p.close();
}
// 4b. Refused, and the message is drawn again: the host is asked again — a
//     refusal is not kept as the answer for the rest of the page's life.
{
  const p = await open({ media: "refused" });
  await say(p, READY);
  await say(p, READY + "\n\nmore", 2);
  check("after a refusal, the next draw of the message asks the host again", (await p.evaluate(() => window.__asked.length)) === 2, await p.evaluate(() => window.__asked));
  await p.close();
}
// 4c. At the bottom of a long conversation: the player's height arriving does
//     not leave the newest message below the fold.
{
  const p = await open({ viewport: { width: 420, height: 500 } });
  await p.evaluate(([head]) => {
    const events = Array.from({ length: 12 }, (_, i) => ({ i, t: Date.now(), kind: "assistant", done: true, text: "line " + i + " — some words to take a row of the log." }));
    events.push({ i: 12, t: Date.now(), kind: "assistant", done: true, text: "The clip:\n\n![clip](#scivo-video:media/aa.mp4)" });
    window.__push("content", "log-s1-0000", { events });
    window.__push("content", "head", { ...head, events: 13, beat: Date.now() });
  }, [HEAD]);
  await p.waitForFunction(() => { const v = document.querySelector(".sc-video video"); return v && v.readyState >= 1; }, null, { timeout: 8000 }).catch(() => {});
  await p.waitForTimeout(300);
  const got = await p.evaluate(() => { const log = document.getElementById("sc-log"); return { gap: Math.round(log.scrollHeight - log.scrollTop - log.clientHeight), scrolls: log.scrollHeight > log.clientHeight, video: !!document.querySelector(".sc-video video") }; });
  check("the conversation was at its end before the video sized itself, and still is", got.video && got.scrolls && got.gap <= 2, got);
  await p.close();
}
// 5. A file the browser cannot play.
{
  const p = await open({ media: "broken" });
  await say(p, READY);
  await p.waitForFunction(() => /cannot play/.test(document.querySelector(".sc-video-note")?.textContent || ""), null, { timeout: 8000 }).catch(() => {});
  const got = await p.evaluate(() => ({ note: document.querySelector(".sc-video-note")?.textContent, video: !!document.querySelector("video") }));
  check("a file this browser cannot play says that, in place of a dead player", /this browser cannot play the render/.test(got.note || "") && !got.video, got);
  await p.close();
}
// 6. A dashboard loaded before it could do this.
{
  const p = await open({ media: "absent" });
  await say(p, READY);
  const got = await p.evaluate(() => document.querySelector(".sc-video-note")?.textContent);
  check("a host with no mediaUrl: says to reload the dashboard", /reload the dashboard to play it/.test(got || ""), got);
  await p.close();
}
// 7. Nothing else is touched: an ordinary picture, and a reference the model made up.
{
  const p = await open();
  await say(p, "![dot](data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHdpZHRoPSI0IiBoZWlnaHQ9IjQiLz4=)\n\n![x](#scivo-video:../../page.html)");
  const got = await p.evaluate(() => ({ imgs: document.querySelectorAll(".sc-assistant img").length, asked: window.__asked, boxes: document.querySelectorAll(".sc-video").length }));
  check("a picture stays a picture; a made-up path is passed to the host as written, which is where it is refused", got.imgs === 1 && got.boxes === 1 && JSON.stringify(got.asked) === JSON.stringify(["../../page.html"]), got);
  await p.close();
}
// 8. A phone.
{
  const p = await open({ viewport: { width: 280, height: 653 } });
  await say(p, READY);
  await p.waitForFunction(() => { const v = document.querySelector(".sc-video video"); return v && v.readyState >= 1; }, null, { timeout: 8000 }).catch(() => {});
  const got = await p.evaluate(() => { const v = document.querySelector(".sc-video video"); const r = v?.getBoundingClientRect(); return { wide: document.documentElement.scrollWidth, w: r && Math.round(r.width), h: r && Math.round(r.height) }; });
  check("280px wide: the player fits the phone and keeps its shape", got.wide <= 280 && got.w > 150 && got.w <= 280 && Math.abs(got.w / got.h - 16 / 9) < 0.1, got);
  await p.screenshot({ path: "/tmp/hreview/video_280.png" });
  await p.close();
}
// 9. A vertical video: all of it on the screen at once, in its own shape. On
//    a screen wider than it is tall (a phone on its side, the dock), where
//    the width alone would let it run to one and a half screens.
{
  const p = await open({ viewport: { width: 500, height: 500 } });
  await say(p, "The short:\n\n![short](#scivo-video:media/tall.mp4)");
  await p.waitForFunction(() => { const v = document.querySelector(".sc-video video"); return v && v.readyState >= 1; }, null, { timeout: 8000 }).catch(() => {});
  const got = await p.evaluate(() => { const v = document.querySelector(".sc-video video"); const r = v?.getBoundingClientRect(); return { w: r && Math.round(r.width), h: r && Math.round(r.height), vh: innerHeight, vw: v?.videoWidth, vhh: v?.videoHeight }; });
  check("a 9:16 clip is no taller than 70% of the screen and keeps its shape", got.vw === 360 && got.h <= 0.7 * got.vh + 1 && got.h > 250 && Math.abs(got.w / got.h - 9 / 16) < 0.03, got);
  await p.screenshot({ path: "/tmp/hreview/video_tall.png" });
  await p.close();
}
await b.close();
fs.rmSync(dir, { recursive: true, force: true });
process.exit(failed ? 1 : 0);
