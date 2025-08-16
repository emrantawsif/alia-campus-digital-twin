/**
 * api.js - the link between the dashboard and the twin_core supervisor (or tools/mock_twin_server.py).
 *
 * Contract: docs/API.md
 *   GET  /api/campus    static model, fetched once (retried until the twin is up)
 *   GET  /api/stream    Server-Sent Events, "state" event ~3x per second
 *   GET  /api/state     same snapshot, used as a 1 s polling fallback when SSE is unavailable
 *   GET  /api/history   24 h time series, refreshed every 20 s
 *   POST /api/command   {"cmd": ...}, reply {"ok": true, "msg": "..."}
 *
 * Connection status reported to the UI:
 *   connecting -> live (SSE) | polling (fallback) | reconnecting | stale (no data) | offline
 */

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export class TwinLink {
  constructor({ base = '', pollMs = 1000, historyMs = 20000 } = {}) {
    this.base = base;
    this.pollMs = pollMs;
    this.historyMs = historyMs;
    this.listeners = { state: new Set(), status: new Set(), history: new Set() };
    this.status = 'connecting';
    this.lastStateAt = 0;
    this.es = null;
    this.polling = false;
    this.pollTimer = null;
    this.fallbackTimer = null;
    this.reopenTimer = null;
  }

  on(type, fn) {
    this.listeners[type].add(fn);
    return () => this.listeners[type].delete(fn);
  }

  emit(type, payload) {
    for (const fn of this.listeners[type]) {
      try {
        fn(payload);
      } catch (err) {
        console.error(`[link] ${type} listener failed`, err);
      }
    }
  }

  setStatus(status) {
    if (status === this.status) return;
    this.status = status;
    this.emit('status', status);
  }

  async getJSON(path, timeoutMs = 8000) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), timeoutMs);
    try {
      const res = await fetch(this.base + path, { cache: 'no-store', signal: ctl.signal });
      if (!res.ok) throw new Error(`${path}: HTTP ${res.status}`);
      return await res.json();
    } finally {
      clearTimeout(timer);
    }
  }

  /** The static campus model. Keeps retrying (with backoff) until the twin answers. */
  async loadCampus() {
    for (let attempt = 0; ; attempt++) {
      try {
        const campus = await this.getJSON('/api/campus', 15000);
        if (campus && typeof campus === 'object') return campus;
      } catch (err) {
        if (attempt === 0) console.warn('[link] waiting for /api/campus ...', err.message || err);
        this.setStatus('offline');
      }
      await sleep(Math.min(6000, 700 * (attempt + 1)));
    }
  }

  start() {
    this.openStream();
    this.startHistory();
    // stale-data watchdog (e.g. Webots paused: the stream stays open but nothing is published)
    setInterval(() => {
      const age = performance.now() - this.lastStateAt;
      if (this.lastStateAt && age > 6000 && (this.status === 'live' || this.status === 'polling')) {
        this.setStatus('stale');
      }
    }, 1000);
  }

  /* -------------------------------------------------------------- state: SSE with polling fallback */

  openStream() {
    clearTimeout(this.reopenTimer);
    if (typeof window.EventSource !== 'function') {
      this.startPolling();
      return;
    }
    let es;
    try {
      es = new EventSource(`${this.base}/api/stream`);
    } catch (err) {
      this.startPolling();
      return;
    }
    this.es = es;
    es.addEventListener('state', (ev) => this.handleState(ev.data, 'sse'));
    es.onerror = () => {
      if (es.readyState === 2 /* EventSource.CLOSED */) {
        // the browser gave up (e.g. HTTP error): poll and try a fresh stream later
        this.es = null;
        this.startPolling();
        this.reopenTimer = setTimeout(() => this.openStream(), 10000);
        return;
      }
      // CONNECTING: EventSource retries by itself (server sends retry: 1500). If no snapshot arrives
      // within 3 s, poll /api/state meanwhile. The timer is armed once: retries must not postpone it.
      if (!this.polling) this.setStatus('reconnecting');
      if (!this.fallbackTimer) {
        this.fallbackTimer = setTimeout(() => {
          this.fallbackTimer = null;
          if (performance.now() - this.lastStateAt > 2500) this.startPolling();
        }, 3000);
      }
    };
  }

  handleState(raw, via) {
    let snapshot;
    try {
      snapshot = typeof raw === 'string' ? JSON.parse(raw) : raw;
    } catch (err) {
      return; // a torn or partial message: wait for the next one
    }
    if (!snapshot || typeof snapshot !== 'object') return;
    this.lastStateAt = performance.now();
    if (via === 'sse') {
      clearTimeout(this.fallbackTimer);
      this.fallbackTimer = null;
      this.stopPolling();
      this.setStatus('live');
    } else if (!this.es || this.es.readyState !== 1 /* EventSource.OPEN */) {
      this.setStatus('polling');
    }
    this.emit('state', snapshot);
  }

  startPolling() {
    if (this.polling) return;
    this.polling = true;
    const tick = async () => {
      if (!this.polling) return;
      try {
        const snapshot = await this.getJSON('/api/state', 4000);
        if (this.polling) this.handleState(snapshot, 'poll');
      } catch (err) {
        if (this.polling) this.setStatus('offline');
      }
      if (this.polling) this.pollTimer = setTimeout(tick, this.pollMs);
    };
    tick();
  }

  stopPolling() {
    this.polling = false;
    clearTimeout(this.pollTimer);
  }

  /* -------------------------------------------------------------- history */

  startHistory() {
    const load = async () => {
      try {
        const history = await this.getJSON('/api/history', 8000);
        if (history && typeof history === 'object') this.emit('history', history);
      } catch (err) {
        /* keep the last good series; the next refresh will try again */
      }
    };
    load();
    setInterval(load, this.historyMs);
  }

  /* -------------------------------------------------------------- commands */

  /** POST one command. Resolves with the reply, rejects with a readable error. */
  async send(cmd) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), 6000);
    try {
      const res = await fetch(`${this.base}/api/command`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(cmd),
        signal: ctl.signal,
      });
      let reply = null;
      try {
        reply = await res.json();
      } catch (err) {
        reply = null;
      }
      if (!res.ok || (reply && reply.ok === false)) {
        throw new Error((reply && reply.msg) || `HTTP ${res.status}`);
      }
      return reply || { ok: true, msg: '' };
    } catch (err) {
      if (err.name === 'AbortError') throw new Error('the twin did not answer in time');
      throw err;
    } finally {
      clearTimeout(timer);
    }
  }
}
