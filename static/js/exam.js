import { AnswerSync, Countdown } from "./sync.js";

const page = JSON.parse(document.getElementById("page-data").textContent);
const form = document.getElementById("paper");
const statusLine = document.getElementById("save-status");
const timer = document.getElementById("timer");
const announce = document.getElementById("announce");
const handIn = document.getElementById("hand-in");
const timeUp = document.getElementById("time-up");
const base = `/sitting/${page.sitting}/`;

const POLL_MS = 20_000;
const TYPING_MS = 700;

let locked = false;
let leaving = false;
let retry = null;
let typing = null;

// --- Talking to the server ---------------------------------------------------------------------

function csrfToken() {
  // Read it each time: signing in again in another tab changes it.
  return document.cookie.match(/(?:^|; )csrftoken=([^;]+)/)?.[1] ?? "";
}

async function call(path, options = {}) {
  const abort = new AbortController();
  const giveUp = setTimeout(() => abort.abort(), 15_000);
  let response;
  try {
    response = await fetch(base + path, {
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
      credentials: "same-origin",
      redirect: "error",
      signal: abort.signal,
      ...options,
    });
  } finally {
    clearTimeout(giveUp);
  }
  if (!response.ok) {
    const error = new Error(`HTTP ${response.status}`);
    error.signedOut = response.status === 401 || response.status === 403;
    throw error;
  }
  return response.json();
}

const sync = new AnswerSync({
  sitting: page.sitting,
  versions: page.versions,
  storage: window.localStorage,
  writer: randomId(),
  send: (items) => call("save/", { method: "POST", body: JSON.stringify({ items }) }),
});
const countdown = new Countdown();
countdown.sync(page.remainingMs);

function randomId() {
  // crypto.randomUUID only exists on HTTPS pages, and some schools run this on their own network.
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

// --- Reading and filling in the paper ----------------------------------------------------------

const fields = (question) => [...form.querySelectorAll(`[name="q${question}"]`)];

function read(question) {
  const inputs = fields(question);
  if (inputs[0].type === "checkbox") {
    const chosen = inputs.filter((input) => input.checked).map((input) => input.value);
    return chosen.length ? chosen : null;
  }
  if (inputs[0].type === "radio") return inputs.find((input) => input.checked)?.value ?? null;
  return inputs[0].value.trim() ? inputs[0].value : null;
}

function fill(question, value) {
  for (const input of fields(question)) {
    if (input.type === "checkbox") input.checked = (value ?? []).includes(input.value);
    else if (input.type === "radio") input.checked = input.value === value;
    else input.value = value ?? "";
  }
  showQuestion(question);
}

function showQuestion(question) {
  const answered = read(question) !== null;
  const dot = document.querySelector(`[data-dot="${question}"]`);
  dot.classList.toggle("is-filled", answered);
  const flagged = document.getElementById(`flag-${question}`).checked;
  dot.classList.toggle("is-flagged", flagged);
  const number = dot.dataset.number;
  dot.setAttribute(
    "aria-label",
    `Question ${number}, ${answered ? "answered" : "not answered"}${flagged ? ", marked to check" : ""}`,
  );
  const clear = document.querySelector(`[data-clear="${question}"]`);
  if (clear) clear.hidden = !answered;
}

const questions = Object.keys(page.versions);

function counts() {
  return {
    blank: questions.filter((question) => read(question) === null).length,
    flagged: questions.filter((question) => document.getElementById(`flag-${question}`).checked).length,
  };
}

// --- Saving ------------------------------------------------------------------------------------

async function flush() {
  clearTimeout(typing);
  clearTimeout(retry);
  const done = await sync.flush();
  if (!done && !leaving) retry = setTimeout(flush, sync.retryDelay);
  return done;
}

function changed(question, wait) {
  sync.change(question, read(question));
  showQuestion(question);
  clearTimeout(typing);
  // While the connection is down the retry timer is already running; don't hurry it at every key.
  if (!sync.problem) typing = setTimeout(flush, wait);
}

sync.onChange = () => {
  const waiting = sync.pending.size;
  const text = {
    offline: `No connection. ${waiting === 1 ? "1 answer is" : `${waiting} answers are`} kept on this computer and will be sent when it's back.`,
    signed_out: "You've been signed out. Sign in again in a new tab, then come back here. Your answers are kept.",
  }[sync.problem];
  statusLine.dataset.state = sync.problem && waiting ? "problem" : waiting ? "saving" : "saved";
  const next = (waiting && text) || (waiting ? "Saving…" : "All answers saved");
  if (statusLine.textContent !== next) statusLine.textContent = next;
  if (locked) showTimeUp();
};

sync.onReply = (reply) => {
  countdown.sync(reply.remainingMs);
  if (!reply.open) finish();
};

sync.onConflict = (question, theirs, mine) => {
  fill(question, theirs);
  const note = document.getElementById(`conflict-${question}`);
  note.hidden = false;
  note.querySelector("button").onclick = () => {
    note.hidden = true;
    if (locked) return;
    fill(question, mine);
    changed(question, 0);
  };
};

form.addEventListener("input", (event) => {
  const question = event.target.dataset.question;
  if (!question || locked) return;
  changed(question, event.target.matches("textarea, [type=text]") ? TYPING_MS : 0);
});

form.addEventListener("change", (event) => {
  if (event.target.dataset.flag) {
    showQuestion(event.target.dataset.flag);
    keepFlags();
  }
});

form.addEventListener("click", (event) => {
  const question = event.target.dataset.clear;
  if (question && !locked) {
    fill(question, null);
    changed(question, 0);
  }
});

form.addEventListener("submit", (event) => event.preventDefault());

// Flags are the student's own notes. They stay in this browser and go when the exam does.
const FLAGS = `examhall-flags:${page.sitting}`;

function keepFlags() {
  const flagged = questions.filter((question) => document.getElementById(`flag-${question}`).checked);
  try {
    sessionStorage.setItem(FLAGS, JSON.stringify(flagged));
  } catch {
    // Without storage they last until the page is closed.
  }
}

// --- Time --------------------------------------------------------------------------------------

const WARN_AT = [5 * 60_000, 60_000];
let warned = WARN_AT.filter((at) => page.remainingMs > at);

function tick() {
  const left = countdown.remainingMs;
  timer.textContent = countdown.text;
  timer.classList.toggle("is-short", left <= WARN_AT[0]);
  for (const at of warned.filter((mark) => left <= mark)) {
    announce.textContent = at === 60_000 ? "1 minute left." : "5 minutes left.";
    warned = warned.filter((mark) => mark !== at);
  }
  if (left === 0 && !locked) endOfTime();
  if (left > 0 && locked === "time") unlock();
}

async function checkTime() {
  try {
    const reply = await call("time/");
    countdown.sync(reply.remainingMs);
    if (!reply.open) finish();
    return reply;
  } catch {
    return null; // offline: keep counting from the last thing the server said
  }
}

function lock(reason) {
  locked = reason;
  form.inert = true;
}

function unlock() {
  // The teacher gave more time just as it ran out.
  locked = false;
  form.inert = false;
  timeUp.close();
}

async function endOfTime() {
  lock("time");
  handIn.close();
  showTimeUp();
  timeUp.showModal();
  flush();
  // Only the server ends an exam. Keep asking until it says so, or says there's more time after all.
  while (locked === "time" && !leaving) {
    await checkTime();
    await new Promise((resolve) => setTimeout(resolve, 1500));
  }
}

function showTimeUp() {
  const waiting = sync.pending.size;
  document.getElementById("time-up-text").textContent =
    waiting && sync.problem
      ? `${waiting === 1 ? "1 answer hasn't" : `${waiting} answers haven't`} reached the school yet. Keep this page open. When the connection is back they'll be sent, marked as late, and your teacher decides whether they count.`
      : "Your answers are being handed in.";
}

async function finish() {
  if (leaving || sync.pending.size) return; // whatever is waiting goes first
  leaving = true;
  sync.forget();
  try {
    sessionStorage.removeItem(FLAGS);
  } catch {
    // nothing was kept
  }
  window.location.reload();
}

// --- Handing in --------------------------------------------------------------------------------

document.getElementById("open-hand-in").addEventListener("click", () => {
  const { blank, flagged } = counts();
  const parts = [];
  if (blank) parts.push(`${blank} ${blank === 1 ? "question has" : "questions have"} no answer`);
  if (flagged) parts.push(`${flagged} ${flagged === 1 ? "is" : "are"} marked to check`);
  document.getElementById("hand-in-text").textContent = parts.length
    ? `${parts.join(" and ")}. You can't change anything after handing in.`
    : "Every question has an answer. You can't change anything after handing in.";
  document.getElementById("hand-in-problem").hidden = true;
  handIn.showModal();
});

document.getElementById("confirm-hand-in").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  const problem = document.getElementById("hand-in-problem");
  try {
    if (!(await flush())) throw new Error("not saved");
    await call("submit/", { method: "POST", body: "{}" });
    finish();
  } catch {
    problem.textContent = "There's no connection, so nothing was handed in. Your answers are kept. Try again in a moment.";
    problem.hidden = false;
  } finally {
    button.disabled = false;
  }
});

// The time's-up box has nothing to cancel.
timeUp.addEventListener("cancel", (event) => event.preventDefault());

// --- Leaving and coming back -------------------------------------------------------------------

window.addEventListener("beforeunload", (event) => {
  if (sync.pending.size && !leaving) event.preventDefault();
});

window.addEventListener("pagehide", () => {
  const items = sync.lastBatch();
  if (items.length && !leaving) {
    call("save/", { method: "POST", body: JSON.stringify({ items }), keepalive: true }).catch(() => {});
  }
});

window.addEventListener("online", flush);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) checkTime(); // the countdown can pause while a laptop sleeps
});

// --- Start -------------------------------------------------------------------------------------

try {
  for (const question of JSON.parse(sessionStorage.getItem(FLAGS)) ?? []) {
    const flag = document.getElementById(`flag-${question}`);
    if (flag) flag.checked = true;
  }
} catch {
  // no flags to put back
}
for (const [question, value] of Object.entries(sync.restore())) fill(question, value);
questions.forEach(showQuestion);
sync.onChange();
if (sync.pending.size) flush();
tick();
setInterval(tick, 250);
setInterval(checkTime, POLL_MS);
form.inert = false;
document.documentElement.dataset.ready = "true";
