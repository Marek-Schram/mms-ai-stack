// The HQ board page. Every text from the server goes in as textContent, never as HTML.
"use strict";
const REFRESH_MS = 15000;
const UNDO_MS = 5000;
const WORD = { needs_you: "Your turn", working: "Working", done: "Done", later: "Later" };
const SIGN = { needs_you: "!", working: "", done: "✓", later: "" };
const $ = (id) => document.getElementById(id);
const token = document.querySelector('meta[name="hq-token"]').content;

const rows = new Map(); // what he is doing with each decision: {open, note, pending, state, error}
const opened = new Set(); // "done" and "later" lists that he opened
let shown = "";
let data = null;
let lastGood = 0;

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c !== null && c !== ""));
  return node;
}

async function call(path, body) {
  const response = await fetch(path, {
    method: body ? "POST" : "GET",
    headers: { "X-HQ-Token": token, ...(body && { "Content-Type": "application/json" }) },
    body: body && JSON.stringify(body),
  });
  const reply = await response.json();
  if (response.status === 403 && !body) return location.reload(); // the board restarted: get its new token
  if (response.status === 403) throw new Error("Not sent: the board restarted. Reload this page, then try again.");
  if (!response.ok) throw new Error(reply.error);
  return reply;
}
const problem = (error) => (error instanceof TypeError ? "Not sent: the board is not running." : error.message);

// ---- Your turn
function choose(turn, choice) {
  const row = rows.get(turn.key);
  row.error = "";
  row.pending = { choice, timer: setTimeout(() => send(turn, choice), UNDO_MS) };
  draw(true);
  $("turns").querySelector(`[data-key="${CSS.escape(turn.key)}"] button`)?.focus();
}

async function send(turn, choice) {
  const row = rows.get(turn.key);
  row.pending = { choice, sending: true };
  draw(true);
  try {
    await call("/api/answer", { key: turn.key, choice, note: row.note });
    rows.delete(turn.key);
    data.turns = data.turns.filter((t) => t.key !== turn.key);
    status(`Sent to HQ: ${choice || "your note"}`);
    setTimeout(refresh, 1500);
  } catch (error) {
    row.pending = null;
    row.error = problem(error);
    if (!data.turns.some((t) => t.key === turn.key)) status(row.error, true); // its row is already gone
  }
  draw(true);
}

function actions(turn, row) {
  if (row.pending) {
    const answer = row.pending.choice || "your note";
    if (row.pending.sending) return el("div", { className: "choices" }, `Sending: ${answer}`);
    const undo = () => { clearTimeout(row.pending.timer); row.pending = null; draw(true); };
    return el("div", { className: "choices" }, `Sending: ${answer}`, el("button", { type: "button", textContent: "Undo", onclick: undo }));
  }
  const buttons = turn.choices.map((choice, i) =>
    el("button", { type: "button", className: i === turn.best ? "best" : "", textContent: i === turn.best ? `★ ${choice}` : choice,
      title: i === turn.best ? "HQ recommends this" : "", onclick: () => choose(turn, choice) }));
  const more = el("button", { type: "button", className: "plain", textContent: row.open ? "Less" : "More",
    onclick: () => { row.open = !row.open; draw(true); } });
  more.setAttribute("aria-expanded", String(Boolean(row.open)));
  more.setAttribute("aria-label", `${row.open ? "Less" : "More"} about: ${turn.text}`);
  return el("div", { className: "choices" }, ...buttons, more);
}

function turnRow(turn) {
  if (!rows.has(turn.key)) rows.set(turn.key, { note: "" });
  const row = rows.get(turn.key);
  const isQuestion = turn.key.startsWith("question/");
  const line = el("div", { className: "ask" },
    el("span", { className: "who", textContent: turn.project }),
    el("div", {}, el("strong", { textContent: turn.text }),
      turn.about ? el("span", { className: "about", textContent: turn.about }) : "",
      turn.hint ? el("span", { className: "hint", textContent: `${turn.about ? ". " : ""}HQ recommends: ${turn.hint}` }) : ""),
    actions(turn, row));
  const item = el("li", {}, line);
  item.dataset.key = turn.key;
  if (row.open && !row.pending) {
    const note = el("textarea", { rows: 1, maxLength: 2000, value: row.note, oninput: () => { row.note = note.value; },
      placeholder: isQuestion ? "Add a note, then pick an answer" : "Add a note, or send only the note" });
    note.setAttribute("aria-label", `Note about: ${turn.text}`);
    const only = isQuestion ? "" : el("button", { type: "button", textContent: "Send note",
      onclick: () => (row.note.trim() ? choose(turn, "") : note.focus()) });
    item.append(el("div", { className: "more" }, turn.details ? el("p", { textContent: turn.details }) : "", note, only));
  }
  if (row.error) item.append(el("p", { className: "error", textContent: row.error }));
  return item;
}

// A chat on any computer that waits for a password, an approval or an answer. He gives it in T3 Code, never here.
function blockedRow(c) {
  const open = c.link ? el("a", { className: "go", href: c.link, target: "_blank", rel: "noreferrer", textContent: "Answer in T3 Code" }) : "";
  return el("li", {}, el("div", { className: "ask" }, el("span", { className: "who", textContent: c.computer }),
    el("div", {}, el("strong", { textContent: c.title }), el("span", { className: "about", textContent: `Needs ${c.needs}` })),
    el("div", { className: "choices" }, open)));
}

// ---- Projects
function itemRow(r) {
  const mark = el("span", { className: `mark ${r.state}`, textContent: SIGN[r.state] });
  mark.setAttribute("aria-hidden", "true");
  return el("div", { className: "item" }, mark,
    el("div", { className: "what" }, el("b", { textContent: r.asked }), el("span", { textContent: r.now })),
    el("span", { className: `state ${r.state}${r.state === "needs_you" ? "" : " unseen"}`, textContent: WORD[r.state] }));
}

function card(p) {
  const of = (state) => p.requests.filter((r) => r.state === state);
  const fold = (state) => {
    const list = of(state);
    if (!list.length) return "";
    const key = `${p.name}/${state}`;
    const box = el("details", { open: opened.has(key) }, el("summary", { textContent: `${list.length} ${state}` }), ...list.map(itemRow));
    box.addEventListener("toggle", () => (box.open ? opened.add(key) : opened.delete(key)));
    return box;
  };
  const working = of("working").length;
  const count = working ? el("span", { className: "working", textContent: `${working} working` }) : "";
  const idle = working && !p.running ? el("span", { textContent: "No chat is running now" }) : "";
  return el("section", { className: "card" },
    el("h2", {}, el("b", { textContent: p.name }), idle, count),
    ...of("needs_you").map(itemRow), ...of("working").map(itemRow), fold("done"), fold("later"));
}

const busy = (p) => p.requests.some((r) => r.state !== "later");

function draw(force) {
  if (!data) return;
  const now = JSON.stringify([data.turns, data.blocked, data.projects]);
  const typing = $("turn").contains(document.activeElement) && document.activeElement.matches("textarea");
  if (!force && (now === shown || typing)) return; // never pull the page away under his hands
  const at = document.activeElement?.closest?.("#turn li")?.dataset.key;
  shown = now;
  const waiting = data.turns.length + data.blocked.length;
  document.title = waiting ? `(${waiting}) HQ board` : "HQ board";
  $("turn").classList.toggle("clear", !waiting);
  $("turns").replaceChildren(...(waiting ? [...data.blocked.map(blockedRow), ...data.turns.map(turnRow)] : [el("li", { className: "empty", textContent: "Nothing waits for you." })]));
  $("projects").replaceChildren(...data.projects.filter(busy).map(card));
  const quiet = data.projects.filter((p) => !busy(p));
  $("quiet").hidden = !quiet.length;
  $("quiet-list").replaceChildren(...quiet.map((p) => el("li", {}, el("span", { textContent: p.name }),
    el("span", { className: "quiet-note", textContent: p.requests[0]?.now || p.note }))));
  const picked = $("project").value;
  $("project").replaceChildren(el("option", { value: "", textContent: "Any project" }),
    ...data.projects.map((p) => el("option", { value: p.name, textContent: p.name })));
  $("project").value = data.projects.some((p) => p.name === picked) ? picked : "";
  $("chat").hidden = !data.chat;
  $("chat").href = data.chat || "#";
  if (force && at) $("turns").querySelector(`[data-key="${CSS.escape(at)}"] :is(textarea, button)`)?.focus();
}

// ---- Refresh
function status(words, bad = false) {
  $("status").textContent = words;
  $("status").classList.toggle("bad", bad);
}

async function refresh() {
  try {
    const fresh = await call("/api/board");
    if (!fresh) return;
    data = fresh;
    lastGood = Date.now();
    status(data.problems.length ? data.problems.join(". ") : "Live", data.problems.length > 0);
    draw();
  } catch {
    const old = lastGood ? ` This is from ${new Date(lastGood).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}.` : "";
    status(`The board is not running. It starts again within 5 minutes.${old}`, true);
  }
}
setInterval(() => document.hidden || refresh(), REFRESH_MS);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) return refresh();
  if (!matchMedia("(pointer: coarse)").matches) return;
  for (const turn of data?.turns ?? []) { // a phone may freeze the page in his pocket: send now, not after the undo time
    const pending = rows.get(turn.key)?.pending;
    if (pending && !pending.sending) { clearTimeout(pending.timer); send(turn, pending.choice); }
  }
});

// ---- Tell HQ
const words = $("words");
try { words.value = sessionStorage.getItem("draft") || ""; } catch { /* private window */ }
words.addEventListener("input", () => { try { sessionStorage.setItem("draft", words.value); } catch { /* private window */ } });
words.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("tell").requestSubmit(); }
});
$("tell").addEventListener("submit", async (e) => {
  e.preventDefault();
  const button = $("tell").querySelector("button");
  if (button.disabled) return;
  if (!words.value.trim()) return words.focus();
  button.disabled = true;
  $("tell-note").className = "";
  $("tell-note").textContent = "Sending…";
  try {
    await call("/api/message", { project: $("project").value, text: words.value });
    words.value = "";
    words.dispatchEvent(new Event("input"));
    $("tell-note").textContent = "Sent to HQ.";
    setTimeout(() => { $("tell-note").textContent = ""; }, 4000);
  } catch (error) {
    $("tell-note").className = "bad";
    $("tell-note").textContent = problem(error);
  }
  button.disabled = false;
});
$("talk").hidden = !navigator.mediaDevices?.getDisplayMedia; // phones cannot record a screen
refresh();
