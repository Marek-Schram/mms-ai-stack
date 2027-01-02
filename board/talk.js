// Talk and draw: record a screen and a voice, freeze and mark pictures, send them to HQ.
// Every text goes in as textContent or a field value, never as HTML.
"use strict";
const PART_MS = 4000; // the video goes to disk in parts of this length, so a crash loses little
const RATE = 16000; // what Handy reads
const MAX_SIDE = 2560; // pixels of a picture
const $ = (id) => document.getElementById(id);
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const clock = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const step = () => document.body.dataset.step;

let token = document.querySelector('meta[name="hq-token"]').content;
let rec = null; // this recording: {id, screen, mic, view, voice, parts, began, shots, ending, size, lost}
let still = null; // the frozen picture: {at, image, marks, mark}
let tool = "draw";
let small = null; // the little window that stays on top

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter(Boolean));
  return node;
}
function go(name) { document.body.dataset.step = name; drawSmall(); }
function tell(words = "", bad = false) { $("status").textContent = words; $("status").classList.toggle("bad", bad); }

// ---- The board. It may restart while he records: then get its new token and go on.
async function post(path, body, at) {
  const raw = body instanceof Blob;
  for (let tries = 0; ; tries++) {
    const response = await fetch(`/api/talk/${path}`, { method: "POST", body: raw ? body : JSON.stringify(body),
      headers: { "X-HQ-Token": token, "Content-Type": raw ? "application/octet-stream" : "application/json", ...(raw && { "X-At": String(at) }) } });
    if (response.status === 403 && tries < 2) {
      const page = new DOMParser().parseFromString(await (await fetch("/talk")).text(), "text/html");
      token = page.querySelector('meta[name="hq-token"]').content;
      continue;
    }
    if (response.status >= 502) throw new TypeError("no board"); // Tailscale answers, the board does not
    const reply = await response.json();
    if (!response.ok) throw new Error(reply.error);
    return reply;
  }
}

// Files go one after another. A lost connection is tried again; a refusal is not.
let line = Promise.resolve();
function save(r, file, blob, at = 0) {
  const job = line.then(async () => {
    for (let tries = 0; ; tries++) {
      try {
        const reply = await post(`${r.id}/${file}`, blob, at);
        if (tries) tell();
        return reply;
      } catch (error) {
        if (!(error instanceof TypeError)) throw error;
        tell("The board is not running. Keep this page open, it tries again.", true);
        await wait(3000);
      }
    }
  });
  line = job.catch(() => {});
  return job;
}

// ---- 1. Choose
async function pick() {
  tell();
  if (!navigator.mediaDevices?.getDisplayMedia || !window.MediaRecorder) return tell("This browser cannot record a screen. Use Chrome, Edge, Brave or Firefox on a computer.", true);
  let screen;
  try {
    const ask = { video: { frameRate: { max: 12 } }, audio: false, selfBrowserSurface: "exclude", surfaceSwitching: "include" };
    if (window.CaptureController) {
      ask.controller = new CaptureController();
      try { ask.controller.setFocusBehavior("no-focus-change"); } catch { /* it then jumps to the window he picked */ }
    }
    screen = await navigator.mediaDevices.getDisplayMedia(ask);
  } catch (error) {
    return tell(error.name === "NotAllowedError" ? "Nothing was picked. On a Mac, also allow this browser in System Settings, Privacy, Screen Recording."
      : "This browser could not show the screen.", true);
  }
  let mic;
  try {
    mic = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
  } catch (error) {
    screen.getTracks().forEach((t) => t.stop());
    return tell(error.name === "NotFoundError" ? "No microphone found. Plug one in, then try again." : "The microphone is blocked. Allow it for this page, then try again.", true);
  }
  if (rec) release(rec);
  const r = rec = { screen, mic, shots: [], parts: [], size: 0 };
  screen.getVideoTracks()[0].addEventListener("ended", () => {
    if (rec !== r) return;
    if (step() === "ready") { release(r); rec = null; go("begin"); tell("Sharing stopped. Choose again."); } else stop();
  });
  mic.getAudioTracks()[0].addEventListener("ended", () => rec === r && tell("The microphone stopped. Press Stop and check it.", true));
  $("view").srcObject = screen;
  $("view").play().catch(() => {});
  listen(r);
  if (screen.getVideoTracks()[0].getSettings().displaySurface === "monitor") tell("You picked the whole screen, so this page can show up in your pictures. One window is cleaner.");
  go("ready");
  $("record").focus();
}

function listen(r) {
  r.sound = new AudioContext();
  const meter = r.sound.createAnalyser();
  const mic = r.sound.createMediaStreamSource(r.mic);
  mic.connect(meter);
  // Recorders drop time when a microphone sends nothing, and then words slide to the wrong picture.
  // So record this stream: the constant keeps it running, and a gap becomes silence.
  const steady = r.sound.createMediaStreamDestination();
  const hum = r.sound.createConstantSource();
  hum.offset.value = 0.00002;
  hum.connect(steady);
  hum.start();
  mic.connect(steady);
  r.steady = steady.stream;
  const wave = new Float32Array(meter.fftSize);
  r.meter = setInterval(() => {
    meter.getFloatTimeDomainData(wave);
    $("level").value = Math.min(1, Math.max(...wave.map(Math.abs)) * 2);
  }, 100);
}

function release(r) {
  clearInterval(r.meter);
  clearInterval(r.ticker);
  r.sound?.close().catch(() => {});
  [...r.screen.getTracks(), ...r.mic.getTracks()].forEach((t) => t.stop());
  small?.close();
}

// ---- 2. Record
async function record() {
  const r = rec;
  if (!r || r.id || r.starting) return;
  r.starting = true;
  tell();
  const top = openSmall(); // first: it needs the click
  try {
    r.id = (await post("start", {})).id;
  } catch (error) {
    r.starting = false;
    small?.close();
    return tell(error instanceof TypeError ? "The board is not running. Try again in 5 minutes." : error.message, true);
  }
  await top;
  if (rec !== r || !r.screen.active) return;
  clearInterval(r.meter);
  await r.sound.resume();
  r.voice = new MediaRecorder(r.steady);
  r.voice.addEventListener("dataavailable", (e) => e.data.size && r.parts.push(e.data));
  r.began = performance.now();
  r.voice.addEventListener("start", () => { r.began = performance.now(); });
  r.voice.start(PART_MS);
  film(r);
  $("count").textContent = "";
  $("how").textContent = small ? "Go to your app and talk. Press Freeze in the small window when you want to draw. The F key works after you click that window."
    : "Go to your app and talk. Come back to this page and press Freeze when you want to draw.";
  r.ticker = setInterval(tick, 500);
  go("live");
  tick();
}

function film(r) {
  try {
    const type = ["video/webm;codecs=vp8,opus", "video/webm", "video/mp4"].find((t) => MediaRecorder.isTypeSupported(t));
    const file = `video.${type.includes("webm") ? "webm" : "mp4"}`;
    r.film = new MediaRecorder(new MediaStream([...r.screen.getVideoTracks(), ...r.steady.getAudioTracks()]), { mimeType: type, videoBitsPerSecond: 1_500_000 });
    r.film.addEventListener("dataavailable", (e) => {
      if (!e.data.size || r.lost) return;
      save(r, file, e.data, r.size).catch((error) => noFilm(r, error.message));
      r.size += e.data.size;
    });
    r.film.addEventListener("error", () => noFilm(r, "The video stopped."));
    r.film.start(PART_MS);
  } catch { noFilm(r, "This browser could not save the video."); }
}
function noFilm(r, why) {
  if (r.lost) return;
  r.lost = true;
  if (r.film?.state === "recording") r.film.stop();
  tell(`${why} Your pictures and voice go on.`, true);
}

const now = () => (performance.now() - rec.began) / 1000;
function tick() {
  const time = rec?.began ? clock(now()) : "0:00";
  $("clock").textContent = time;
  const there = small?.document.getElementById("small-clock");
  if (there) there.textContent = time;
}

// ---- The small window on top (Chrome, Edge, Brave). Others come back to this page.
async function openSmall() {
  if (!window.documentPictureInPicture) return;
  try {
    const top = await documentPictureInPicture.requestWindow({ width: 360, height: 140 });
    small = top;
    for (const href of ["/board.css", "/talk.css"]) top.document.head.append(el("link", { rel: "stylesheet", href: new URL(href, location.href).href }));
    top.document.documentElement.lang = "en";
    top.document.title = "Talk and draw";
    top.document.body.className = "small";
    top.addEventListener("keydown", keys);
    top.addEventListener("pagehide", () => { if (small === top) small = null; });
    drawSmall();
  } catch { small = null; }
}
function drawSmall() {
  if (!small) return;
  const drawing = step() === "draw";
  const button = (textContent, className, onclick) => el("button", { type: "button", textContent, className, onclick });
  small.document.body.replaceChildren(
    el("p", { className: "clock" }, el("span", { className: "dot" }), el("span", { id: "small-clock" }),
      el("span", { className: "count", textContent: drawing ? " Draw in the big window" : "" })),
    el("div", { className: "controls" }, button("Stop", "big", stop),
      drawing ? button("Continue", "main big", resume) : button("Freeze and draw", "main big", freeze)));
  tick();
}

// ---- 3. Freeze and draw
function freeze() {
  if (step() !== "live") return;
  const view = $("view");
  if (!view.videoWidth) return tell("No picture yet. Wait a second, then try again.", true);
  const scale = Math.min(1, MAX_SIDE / Math.max(view.videoWidth, view.videoHeight));
  const image = el("canvas", { width: Math.round(view.videoWidth * scale), height: Math.round(view.videoHeight * scale) });
  image.getContext("2d").drawImage(view, 0, 0, image.width, image.height);
  still = { at: now(), image, marks: [], mark: null };
  Object.assign($("paper"), { width: image.width, height: image.height });
  $("note").value = "";
  paint();
  go("draw");
  window.focus(); // from the small window to this page
  $("note").focus();
}

function paint() {
  const paper = $("paper");
  const pen = paper.getContext("2d");
  const look = getComputedStyle(document.documentElement);
  const width = Math.max(3, Math.max(paper.width, paper.height) / 320);
  pen.drawImage(still.image, 0, 0);
  pen.lineCap = pen.lineJoin = "round";
  for (const mark of [...still.marks, still.mark].filter(Boolean)) {
    for (const [color, size] of [["--ink-edge", width * 1.9], ["--ink", width]]) { // a light edge, so it shows on any color
      pen.strokeStyle = look.getPropertyValue(color);
      pen.lineWidth = size;
      pen.stroke(outline(mark, width));
    }
  }
  $("undo").disabled = !still.marks.length;
}

function outline({ tool: kind, points }, width) {
  const path = new Path2D();
  const [a, b] = [points[0], points.at(-1)];
  if (kind === "circle") {
    path.ellipse((a.x + b.x) / 2, (a.y + b.y) / 2, Math.abs(b.x - a.x) / 2, Math.abs(b.y - a.y) / 2, 0, 0, 7);
  } else if (kind === "arrow") {
    const turn = Math.atan2(b.y - a.y, b.x - a.x);
    const head = Math.min(width * 7, Math.hypot(b.x - a.x, b.y - a.y) / 2);
    path.moveTo(a.x, a.y);
    path.lineTo(b.x, b.y);
    for (const side of [-0.5, 0.5]) {
      path.moveTo(b.x, b.y);
      path.lineTo(b.x - head * Math.cos(turn + side), b.y - head * Math.sin(turn + side));
    }
  } else {
    path.moveTo(a.x, a.y);
    points.forEach((p) => path.lineTo(p.x, p.y));
  }
  return path;
}

const spot = (e) => {
  const box = $("paper").getBoundingClientRect();
  return { x: (e.clientX - box.left) * $("paper").width / box.width, y: (e.clientY - box.top) * $("paper").height / box.height };
};
$("paper").addEventListener("pointerdown", (e) => {
  if (e.button || !still) return;
  e.preventDefault(); // the note keeps the keyboard
  $("paper").setPointerCapture(e.pointerId);
  still.mark = { tool, points: [spot(e)] };
  paint();
});
$("paper").addEventListener("pointermove", (e) => {
  if (!still?.mark) return;
  still.mark.points.push(spot(e));
  paint();
});
for (const end of ["pointerup", "pointercancel"]) $("paper").addEventListener(end, () => {
  if (!still?.mark) return;
  const [a, b] = [still.mark.points[0], still.mark.points.at(-1)];
  if (still.mark.tool === "draw" || Math.hypot(b.x - a.x, b.y - a.y) > 8) still.marks.push(still.mark);
  still.mark = null;
  paint();
});
function undo() { still?.marks.pop(); if (still) paint(); }
document.querySelectorAll("[data-tool]").forEach((button) => button.addEventListener("click", () => {
  tool = button.dataset.tool;
  document.querySelectorAll("[data-tool]").forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
}));

function keepStill() {
  const shot = { n: rec.shots.length + 1, at: still.at, end: now(), note: $("note").value.trim(), words: "", problem: "", out: false };
  paint();
  const url = $("paper").toDataURL("image/jpeg", 0.92); // at once: the paper is used again for the next picture
  const bytes = Uint8Array.from(atob(url.split(",")[1]), (c) => c.charCodeAt(0));
  const blob = new Blob([bytes], { type: "image/jpeg" });
  shot.url = URL.createObjectURL(blob);
  shot.saved = save(rec, `picture-${shot.n}.jpg`, blob).catch((error) => { shot.problem = error.message; });
  rec.shots.push(shot);
  still = null;
  $("count").textContent = `${rec.shots.length} ${rec.shots.length === 1 ? "picture" : "pictures"}`;
}
function resume() {
  if (step() !== "draw") return;
  keepStill();
  go("live");
}

function keys(e) {
  if (e.isComposing || e.repeat) return;
  const typing = e.target.matches?.("input, textarea, select");
  if (step() === "live" && !typing && e.key.toLowerCase() === "f" && !e.metaKey && !e.ctrlKey && !e.altKey) {
    e.preventDefault(); // or the f lands in the note
    freeze();
  } else if (step() === "draw" && e.key === "Enter" && !e.target.matches?.("button")) {
    e.preventDefault();
    resume();
  } else if (step() === "draw" && e.key.toLowerCase() === "z" && (e.metaKey || e.ctrlKey) && !$("note").value) {
    e.preventDefault();
    undo();
  }
}

// ---- 4. Check and send
const ended = (recorder) => new Promise((done) => {
  if (!recorder || recorder.state === "inactive") return done();
  recorder.addEventListener("stop", () => done(), { once: true });
  recorder.stop();
});

async function stop() {
  const r = rec;
  if (!["live", "draw"].includes(step())) return;
  if (still) keepStill();
  r.ending = { n: r.shots.length + 1, words: "", problem: "" };
  r.length = now();
  go("review");
  window.focus();
  tell("Writing down your words…");
  $("send").disabled = true;
  await Promise.all([ended(r.voice), ended(r.film)]);
  release(r);
  if (rec !== r) return;
  drawShots();
  $("review-title").focus();
  try { await write(r); } catch { [...r.shots, r.ending].forEach((s) => { s.problem ||= "Your voice is in the video, but this browser could not cut it."; }); }
  if (rec !== r) return;
  const bad = [...r.shots, r.ending].find((s) => s.problem);
  tell(bad ? bad.problem : "", Boolean(bad));
  $("send").disabled = false;
  drawShots();
}

async function write(r) {
  const sound = await new OfflineAudioContext(1, 1, RATE).decodeAudioData(await new Blob(r.parts, { type: r.voice.mimeType }).arrayBuffer());
  const samples = sound.getChannelData(0);
  const all = [...r.shots, r.ending];
  const cuts = pieces(samples, RATE, r.shots.map((s) => s.end));
  for (const [i, s] of all.entries()) {
    const voice = samples.subarray(...cuts[i]);
    if (!hasVoice(voice)) continue;
    try {
      await save(r, `voice-${s.n}.wav`, new Blob([wav(voice, RATE)]));
      const { words } = await post(`${r.id}/words`, { n: s.n });
      s.words ||= words; // he may have typed already
    } catch (error) { s.problem = error instanceof TypeError ? "Your voice is saved, but the words are missing." : error.message; }
    s.ready = true;
    if (rec === r) drawShots();
  }
  all.forEach((s) => { s.ready = true; });
  if (Math.abs(sound.duration - r.length) > 2) r.ending.problem ||= "The sound had gaps. Check that the words are with the right picture.";
}

function field(name, of, key, placeholder) {
  const box = el("textarea", { rows: 2, value: of[key], placeholder, oninput: () => { of[key] = box.value; } });
  box.dataset.of = `${of.n}/${key}`;
  return el("label", {}, name, box);
}
function drawShots() {
  const at = document.activeElement?.dataset?.of;
  const caret = at && document.activeElement.selectionStart;
  const said = (s) => field("You said", s, "words", s.ready ? "Nothing heard" : "Writing down your words…");
  const list = rec.shots.map((s, i) => {
    const title = `Picture ${i + 1}, ${clock(s.at)}`;
    const flip = el("button", { type: "button", textContent: s.out ? "Put back" : "Leave out", onclick: () => { s.out = !s.out; drawShots(); } });
    flip.setAttribute("aria-label", `${flip.textContent}: ${title}`);
    if (s.out) return el("li", { className: "out" }, el("span", { textContent: `${title} is left out.` }), flip);
    return el("li", {}, el("img", { src: s.url, alt: title }), el("div", { className: "words" }, el("h3", { textContent: title }),
      said(s), field("Your note", s, "note", "No note"), flip));
  });
  if (rec.ending.words || rec.ending.problem || !rec.shots.length) list.push(el("li", { className: "wide" }, el("div", { className: "words" },
    el("h3", { textContent: rec.shots.length ? "After the last picture" : "No pictures, only your words" }), said(rec.ending))));
  $("shots").replaceChildren(...list);
  if (at) {
    const box = $("shots").querySelector(`[data-of="${at}"]`);
    box?.focus();
    box?.setSelectionRange(caret, caret);
  }
}

async function send() {
  const r = rec;
  const kept = r.shots.filter((s) => !s.out);
  $("send").disabled = true;
  tell("Sending…");
  try {
    await Promise.all(kept.map((s) => s.saved));
    const reply = await post(`${r.id}/send`, { project: $("project").value, ending: { n: r.ending.n, words: r.ending.words },
      pictures: kept.map(({ n, at, note, words }) => ({ n, at, note, words })) });
    const about = $("project").value;
    $("sent-what").textContent = `HQ has ${kept.length ? `${kept.length} ${kept.length === 1 ? "picture" : "pictures"} and ` : ""}your words${about ? `, about ${about}` : ""}.`;
    $("where").textContent = reply.folder;
    clear();
    tell();
    go("sent");
    $("sent-title").focus();
  } catch (error) {
    tell(error instanceof TypeError ? "The board did not answer. Look in the HQ chat before you send it again." : error.message, true);
  }
  $("send").disabled = false;
}
function clear() {
  rec?.shots.forEach((s) => URL.revokeObjectURL(s.url));
  rec = null;
}

async function projects() {
  const response = await fetch("/api/talk/projects", { headers: { "X-HQ-Token": token } });
  if (!response.ok) return;
  const board = await response.json();
  $("project").append(...board.projects.map((name) => el("option", { value: name, textContent: `HQ, about ${name}` })));
  if (board.chat) Object.assign($("chat"), { href: board.chat, hidden: false });
}

const press = { pick, again: pick, record, stop, freeze, undo, continue: resume, send, next: () => go("begin"),
  restart: () => { if (confirm("Start over without sending? The recording stays in ~/hq/recordings.")) { clear(); tell(); go("begin"); } } };
for (const [id, does] of Object.entries(press)) $(id).addEventListener("click", () => does());
document.addEventListener("keydown", keys);
window.addEventListener("beforeunload", (e) => { if (["live", "draw", "review"].includes(step())) e.preventDefault(); });
$("board").hidden = location.protocol === "https:"; // the board itself opens on the Mac mini only
projects().catch(() => {});
