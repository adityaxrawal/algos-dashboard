/** Tiny API-latency tracker for the status footer: last sample + median of the last 20 (one slow call must not flap the display). */

const MAX = 20;
let samples: number[] = [];
let last: number | null = null;
let at = 0;
const listeners = new Set<() => void>();
let snapshot = { lastMs: null as number | null, medianMs: null as number | null, samples: 0, at: 0 };

function median(xs: number[]): number | null {
  if (!xs.length) return null;
  const s = [...xs].sort((a, b) => a - b);
  return s[Math.floor((s.length - 1) / 2)];
}

function publish(): void {
  snapshot = { lastMs: last, medianMs: median(samples), samples: samples.length, at };
  listeners.forEach((l) => l());
}

export function recordLatency(ms: number, now: number = Date.now()): void {
  last = Math.round(ms);
  at = now;
  samples = [...samples, last].slice(-MAX);
  publish();
}

export function resetLatency(): void {
  samples = [];
  last = null;
  at = 0;
  publish();
}

export function getLatency() {
  return snapshot;
}

export function subscribeLatency(cb: () => void): () => void {
  listeners.add(cb);
  return () => listeners.delete(cb);
}
