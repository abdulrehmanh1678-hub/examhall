/**
 * Gets answers from the page to the server, whatever the connection does.
 *
 * Every change is written to browser storage first and leaves it only when the server has answered
 * for it. A failed save is tried again with the same writer and sequence number, so the server can
 * tell a repeat from a second tab. No timer or page element is touched here: see exam.js for those.
 */

const PREFIX = "examhall";
const BATCH_CHARS = 200_000;
export const RETRY_MS = [1000, 2000, 4000, 8000, 15000];

export class AnswerSync {
  /**
   * @param {object} options
   * @param {string} options.sitting       id of the sitting
   * @param {Object<string, number>} options.versions  version of each answer when the page was made
   * @param {Storage} options.storage
   * @param {(items: object[]) => Promise<object>} options.send  resolves to the server's reply;
   *        rejects with an error whose `signedOut` says whether signing in again would help
   * @param {string} options.writer        unique to this page load
   * @param {() => number} options.now     only used to order leftovers from earlier page loads
   */
  constructor({ sitting, versions, storage, send, writer, now = Date.now }) {
    this.key = `${PREFIX}:${sitting}:${writer}`;
    this.family = `${PREFIX}:${sitting}:`;
    this.storage = storage;
    this.versions = { ...versions };
    this.send = send;
    this.writer = writer;
    this.now = now;
    this.seq = 0;
    this.pending = new Map();
    this.sending = null;
    this.failures = 0;
    this.problem = null;
    this.onChange = () => {};
    this.onConflict = () => {};
    this.onReply = () => {};
  }

  /** Take over what an earlier load of this page couldn't send. Returns {question: value} to show. */
  restore() {
    const found = [];
    for (const key of this.#familyKeys()) {
      try {
        found.push(...Object.entries(JSON.parse(this.storage.getItem(key))));
      } catch {
        // Not something this page wrote. Leave the answers that can be read.
      }
      this.storage.removeItem(key);
    }
    found.sort(([, a], [, b]) => (a.at ?? 0) - (b.at ?? 0));
    for (const [question, item] of found) {
      if (question in this.versions && typeof item?.writer === "string") this.pending.set(question, item);
    }
    this.#store();
    return Object.fromEntries([...this.pending].map(([question, item]) => [question, item.value]));
  }

  change(question, value) {
    question = String(question);
    const waiting = this.pending.get(question);
    this.seq += 1;
    // Carry on as the writer whose save is still unanswered; the server may already have it.
    const item =
      waiting && waiting.writer !== this.writer
        ? { ...waiting, seq: waiting.seq + 1 }
        : { writer: this.writer, seq: this.seq, base: waiting?.base ?? this.versions[question] ?? 0 };
    this.pending.set(question, { ...item, value, at: this.now() });
    this.#store();
    this.onChange();
  }

  /** Send everything that's waiting. Resolves to true once nothing is. */
  async flush() {
    if (this.sending) {
      await this.sending;
      return this.pending.size && !this.problem ? this.flush() : !this.pending.size;
    }
    while (this.pending.size) {
      this.sending = this.#sendBatch();
      const ok = await this.sending;
      this.sending = null;
      if (!ok) return false;
    }
    return true;
  }

  get retryDelay() {
    return RETRY_MS[Math.min(this.failures, RETRY_MS.length) - 1] ?? RETRY_MS[0];
  }

  /** What to send when the page is being closed: one last request that nobody waits for. */
  lastBatch() {
    return this.#batch().map(([question, item]) => this.#wire(question, item));
  }

  forget() {
    this.pending.clear();
    for (const key of this.#familyKeys()) this.storage.removeItem(key);
  }

  async #sendBatch() {
    const batch = this.#batch();
    this.onChange();
    let reply;
    try {
      reply = await this.send(batch.map(([question, item]) => this.#wire(question, item)));
    } catch (error) {
      this.failures += 1;
      this.problem = error.signedOut ? "signed_out" : "offline";
      this.sending = null;
      this.onChange();
      return false;
    }
    this.failures = 0;
    this.problem = null;
    for (const [question, sent] of batch) {
      const result = reply.results?.[question];
      if (result) this.#settle(question, sent, result);
    }
    this.#store();
    this.sending = null;
    this.onReply(reply);
    this.onChange();
    return true;
  }

  #settle(question, sent, result) {
    const latest = this.pending.get(question);
    if (result.version !== undefined) this.versions[question] = result.version;
    if (result.status === "conflict") {
      this.pending.delete(question);
      this.onConflict(question, result.value, latest.value);
      return;
    }
    const typedSince = latest.seq !== sent.seq || latest.writer !== sent.writer;
    if (typedSince) latest.base = this.versions[question];
    else this.pending.delete(question);
  }

  #batch() {
    const batch = [];
    let size = 0;
    for (const entry of this.pending) {
      size += JSON.stringify(entry[1].value ?? null).length;
      if (batch.length && size > BATCH_CHARS) break;
      batch.push(entry);
    }
    return batch;
  }

  #wire(question, { writer, seq, base, value }) {
    return { question: Number(question), writer, seq, base, value };
  }

  #store() {
    try {
      if (this.pending.size) {
        this.storage.setItem(this.key, JSON.stringify(Object.fromEntries(this.pending)));
      } else {
        this.storage.removeItem(this.key);
      }
    } catch {
      // Storage is full or switched off. The answers are still in memory and still being sent.
    }
  }

  #familyKeys() {
    const keys = [];
    for (let index = 0; index < this.storage.length; index += 1) {
      const key = this.storage.key(index);
      if (key?.startsWith(this.family)) keys.push(key);
    }
    return keys;
  }
}

/**
 * Counts down from what the server said was left.
 *
 * `monotonic` must be a clock that nobody can set (performance.now), so changing the computer's time
 * does nothing. It's only a display anyway: the server refuses late answers on its own.
 */
export class Countdown {
  constructor(monotonic = () => performance.now()) {
    this.monotonic = monotonic;
    this.end = 0;
  }

  sync(remainingMs) {
    this.end = this.monotonic() + remainingMs;
  }

  get remainingMs() {
    return Math.max(0, this.end - this.monotonic());
  }

  get text() {
    const seconds = Math.ceil(this.remainingMs / 1000);
    const [h, m, s] = [Math.floor(seconds / 3600), Math.floor((seconds % 3600) / 60), seconds % 60];
    const two = (number) => String(number).padStart(2, "0");
    return h ? `${h}:${two(m)}:${two(s)}` : `${two(m)}:${two(s)}`;
  }
}
