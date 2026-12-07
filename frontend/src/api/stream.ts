/**
 * RT-01 client (docs/api/reference.md §4.2 Real-time).
 *
 * `StreamState` is the pure watermark logic (unit-checked via scripts outside the bundle):
 *  - a snapshot replaces the channel state and sets the watermark to its seq;
 *  - a delta is applied only if `seq` is beyond the watermark (a replay after a snapshot can
 *    carry older frames, and a live frame can overlap a replay);
 *  - resume position = highest seq seen, so a reconnect asks only for what it missed.
 * `StreamClient` wraps a WebSocket with heartbeat-timeout detection, exponential backoff
 * (1s→30s, ±20% jitter) and resume.
 */

export interface Frame {
  seq: number;
  channel: string;
  ts: string;
  type: "snapshot" | "delta" | "heartbeat";
  data: Record<string, unknown>;
}

export class StreamState {
  watermark = 0;
  lastSeq = 0;

  constructor(private readonly onGap?: (fromSeq: number) => void) {}

  /** Returns true when the frame should be applied to application state. */
  accept(frame: Frame): boolean {
    if (frame.type === "heartbeat") return false;
    if (frame.type === "delta" && this.lastSeq > 0 && frame.seq > this.lastSeq + 1) {
      this.onGap?.(this.lastSeq);
    }
    this.lastSeq = Math.max(this.lastSeq, frame.seq);
    if (frame.type === "snapshot") {
      this.watermark = Math.max(this.watermark, frame.seq);
      return true;
    }
    if (frame.seq <= this.watermark) return false; // stale or duplicate
    this.watermark = frame.seq;
    return true;
  }
}

export interface StreamOptions {
  channels: string[];
  onFrame: (frame: Frame) => void;
  onStatus?: (connected: boolean) => void;
  heartbeatTimeoutMs?: number;
}

export class StreamClient {
  readonly state: StreamState;
  private ws: WebSocket | null = null;
  private closed = false;
  private attempt = 0;
  private opened = false;
  private retry: number | undefined;
  private watchdog: number | undefined;

  constructor(private readonly opts: StreamOptions) {
    this.state = new StreamState((fromSeq) => {
      if (this.ws?.readyState === WebSocket.OPEN) {
        this.ws.send(JSON.stringify({ op: "resume", from_seq: fromSeq }));
      }
    });
  }

  start(): void {
    this.connect();
  }

  stop(): void {
    this.closed = true;
    window.clearTimeout(this.retry);
    window.clearTimeout(this.watchdog);
    this.ws?.close();
  }

  private connect(): void {
    if (this.closed) return;
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const token = import.meta.env.VITE_ALGO_API_TOKEN;
    const q = `channels=${this.opts.channels.join(",")}${token ? `&token=${encodeURIComponent(token)}` : ""}`;
    try {
      this.ws = new WebSocket(`${proto}//${window.location.host}/api/v1/ws/stream?${q}`);
    } catch {
      this.opts.onStatus?.(false);
      this.scheduleReconnect();
      return;
    }
    const ws = this.ws;
    ws.onopen = () => {
      const reconnect = this.opened;
      this.opened = true;
      this.attempt = 0;
      this.opts.onStatus?.(true);
      this.armWatchdog();
      // The server sends fresh snapshots on connect; resume additionally replays what was missed.
      if (reconnect && this.state.lastSeq > 0) ws.send(JSON.stringify({ op: "resume", from_seq: this.state.lastSeq }));
    };
    ws.onmessage = (ev) => {
      this.armWatchdog();
      let frame: Frame;
      try {
        frame = JSON.parse(ev.data as string) as Frame;
      } catch {
        return; // malformed frame
      }
      if (this.state.accept(frame)) this.opts.onFrame(frame);
    };
    ws.onclose = () => {
      window.clearTimeout(this.watchdog);
      this.opts.onStatus?.(false);
      this.scheduleReconnect();
    };
    ws.onerror = () => ws.close();
  }

  private armWatchdog(): void {
    window.clearTimeout(this.watchdog);
    // heartbeat every 15s server-side; >45s of silence means the socket is dead
    this.watchdog = window.setTimeout(() => this.ws?.close(), this.opts.heartbeatTimeoutMs ?? 45_000);
  }

  private scheduleReconnect(): void {
    if (this.closed || this.retry !== undefined) return;
    const base = Math.min(30_000, 1000 * 2 ** Math.min(this.attempt, 5));
    const jitter = base * (Math.random() * 0.4 - 0.2);
    this.attempt += 1;
    this.retry = window.setTimeout(() => {
      this.retry = undefined;
      this.connect();
    }, base + jitter);
  }
}
