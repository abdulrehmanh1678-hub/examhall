import assert from "node:assert/strict";
import { test } from "node:test";

import { AnswerSync, Countdown, RETRY_MS } from "../../static/js/sync.js";

class FakeStorage {
  constructor(entries = {}) {
    this.map = new Map(Object.entries(entries));
  }
  get length() {
    return this.map.size;
  }
  key(index) {
    return [...this.map.keys()][index] ?? null;
  }
  getItem(key) {
    return this.map.get(key) ?? null;
  }
  setItem(key, value) {
    this.map.set(key, String(value));
  }
  removeItem(key) {
    this.map.delete(key);
  }
}

/** The server's rules for one save, as in sittings/services.py. */
class FakeServer {
  constructor() {
    this.answers = {};
    this.online = true;
    this.loseReply = false;
    this.open = true;
    this.batches = [];
  }
  versions(...questions) {
    return Object.fromEntries(questions.map((q) => [q, this.answers[q]?.version ?? 0]));
  }
  send = async (items) => {
    await null;
    if (!this.online) throw new Error("offline");
    this.batches.push(items);
    const results = Object.fromEntries(items.map((item) => [item.question, this.save(item)]));
    if (this.loseReply) {
      this.loseReply = false;
      throw new Error("reply lost");
    }
    return { open: this.open, remainingMs: 1000, results };
  };
  save({ question, writer, seq, base, value }) {
    const old = this.answers[question] ?? { version: 0, writer: "", seq: 0, value: null };
    if (!this.open) return { status: "late", version: old.version };
    if (writer === old.writer && seq <= old.seq) return { status: seq < old.seq ? "stale" : "saved", version: old.version };
    if (writer !== old.writer && base !== old.version) {
      return value === old.value
        ? { status: "saved", version: old.version }
        : { status: "conflict", version: old.version, value: old.value };
    }
    this.answers[question] = { version: old.version + 1, writer, seq, value };
    return { status: "saved", version: old.version + 1 };
  }
}

let loads = 0;
function open(server, storage = new FakeStorage(), questions = ["1", "2"]) {
  loads += 1;
  return new AnswerSync({
    sitting: "s",
    versions: server.versions(...questions),
    storage,
    send: server.send,
    writer: `load-${loads}`,
    now: () => loads,
  });
}

test("a change reaches the server and leaves the browser's storage", async () => {
  const server = new FakeServer();
  const storage = new FakeStorage();
  const sync = open(server, storage);
  sync.change("1", "a");
  assert.equal(storage.length, 1);
  assert.equal(await sync.flush(), true);
  assert.equal(server.answers[1].value, "a");
  assert.equal(storage.length, 0);
});

test("answers typed offline are kept and sent when the connection is back", async () => {
  const server = new FakeServer();
  const sync = open(server);
  server.online = false;
  sync.change("1", "a");
  assert.equal(await sync.flush(), false);
  sync.change("1", "ab");
  sync.change("2", "z");
  assert.equal(await sync.flush(), false);
  assert.equal(sync.problem, "offline");
  server.online = true;
  assert.equal(await sync.flush(), true);
  assert.deepEqual([server.answers[1].value, server.answers[2].value], ["ab", "z"]);
  assert.equal(sync.problem, null);
});

test("a lost reply is retried without a false conflict", async () => {
  const server = new FakeServer();
  const sync = open(server);
  const conflicts = [];
  sync.onConflict = (...args) => conflicts.push(args);
  server.loseReply = true;
  sync.change("1", "a");
  assert.equal(await sync.flush(), false);
  sync.change("1", "ab");
  assert.equal(await sync.flush(), true);
  assert.equal(server.answers[1].value, "ab");
  assert.deepEqual(conflicts, []);
});

test("closing the page offline and opening it again loses nothing", async () => {
  const server = new FakeServer();
  const storage = new FakeStorage();
  server.online = false;
  const before = open(server, storage);
  before.change("1", "typed offline");
  await before.flush();

  server.online = true;
  const after = open(server, storage);
  assert.deepEqual(after.restore(), { 1: "typed offline" });
  assert.equal(await after.flush(), true);
  assert.equal(server.answers[1].value, "typed offline");
  assert.equal(storage.length, 0);
});

test("reload after a lost reply, then more typing, is still the same person", async () => {
  const server = new FakeServer();
  const storage = new FakeStorage();
  const before = open(server, storage);
  server.loseReply = true;
  before.change("1", "a");
  await before.flush();

  const after = open(server, storage);
  after.onConflict = () => assert.fail("not a conflict");
  after.restore();
  after.change("1", "ab");
  assert.equal(await after.flush(), true);
  assert.equal(server.answers[1].value, "ab");
});

test("the newest of several leftovers wins", () => {
  const item = (value, at) => JSON.stringify({ 1: { writer: "w", seq: 1, base: 0, value, at } });
  const storage = new FakeStorage({
    "examhall:s:new": item("new", 9),
    "examhall:s:old": item("old", 2),
    "examhall:s:junk": "{not json",
    "examhall:other:x": item("another exam", 99),
  });
  const sync = open(new FakeServer(), storage);
  assert.deepEqual(sync.restore(), { 1: "new" });
  assert.equal(storage.getItem("examhall:other:x") !== null, true);
});

test("a change in a second tab is reported, not overwritten", async () => {
  const server = new FakeServer();
  const one = open(server);
  const two = open(server);
  one.change("1", "from one");
  await one.flush();
  const conflicts = [];
  two.onConflict = (...args) => conflicts.push(args);
  two.change("1", "from two");
  await two.flush();
  assert.deepEqual(conflicts, [["1", "from one", "from two"]]);
  assert.equal(server.answers[1].value, "from one");
  two.change("1", "from two");
  await two.flush();
  assert.equal(server.answers[1].value, "from two");
});

test("typing while a save is on its way sends the rest afterwards", async () => {
  const server = new FakeServer();
  const sync = open(server);
  sync.change("1", "a");
  const flushing = sync.flush();
  sync.change("1", "ab");
  assert.equal(await flushing, true);
  assert.equal(server.answers[1].value, "ab");
  assert.equal(server.batches.length, 2);
});

test("two callers don't send the same thing twice", async () => {
  const server = new FakeServer();
  const sync = open(server);
  sync.change("1", "a");
  assert.deepEqual(await Promise.all([sync.flush(), sync.flush(), sync.flush()]), [true, true, true]);
  assert.equal(server.batches.length, 1);
});

test("late answers are handed over once and then let go", async () => {
  const server = new FakeServer();
  const sync = open(server);
  let reply;
  sync.onReply = (value) => (reply = value);
  server.open = false;
  sync.change("1", "too late");
  assert.equal(await sync.flush(), true);
  assert.equal(reply.open, false);
  assert.equal(sync.pending.size, 0);
});

test("being signed out is told apart from being offline", async () => {
  const sync = open({
    versions: () => ({ 1: 0 }),
    send: async () => {
      throw Object.assign(new Error(), { signedOut: true });
    },
  });
  sync.change("1", "a");
  await sync.flush();
  assert.equal(sync.problem, "signed_out");
  assert.equal(sync.pending.size, 1);
});

test("retries slow down and then stay steady", async () => {
  const server = new FakeServer();
  server.online = false;
  const sync = open(server);
  sync.change("1", "a");
  const waits = [];
  for (let index = 0; index < 7; index += 1) {
    await sync.flush();
    waits.push(sync.retryDelay);
  }
  assert.deepEqual(waits, [...RETRY_MS, 15000, 15000]);
});

test("very long answers go in more than one request", async () => {
  const server = new FakeServer();
  const questions = Array.from({ length: 20 }, (_, index) => String(index + 1));
  const sync = open(server, new FakeStorage(), questions);
  for (const question of questions) sync.change(question, "x".repeat(20_000));
  assert.equal(await sync.flush(), true);
  assert.equal(server.batches.length > 1, true);
  assert.equal(Object.keys(server.answers).length, 20);
});

test("full or blocked storage doesn't stop answers being sent", async () => {
  const server = new FakeServer();
  const storage = new FakeStorage();
  storage.setItem = () => {
    throw new Error("QuotaExceededError");
  };
  const sync = open(server, storage);
  sync.change("1", "a");
  assert.equal(await sync.flush(), true);
});

test("the countdown runs on a clock nobody can set", () => {
  let monotonic = 5000;
  const countdown = new Countdown(() => monotonic);
  countdown.sync(3_725_000);
  assert.equal(countdown.text, "1:02:05");
  const realNow = Date.now;
  Date.now = () => 0;
  monotonic += 3_600_000;
  assert.equal(countdown.text, "02:05");
  Date.now = realNow;
  monotonic += 999_999_999;
  assert.equal(countdown.text, "00:00");
  assert.equal(countdown.remainingMs, 0);
});
