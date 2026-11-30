import { useEffect, useRef, useState } from "react";
import type { StreamFrame } from "../api/v1";

export interface StreamState {
  connected: boolean;
  lastSeq: number;
  /** Most recent system-channel deltas (newest first, capped at 50). */
  systemEvents: StreamFrame[];
  reconnecting: boolean;
}

/**
 * RT-01 client: `/api/v1/ws/stream` with gap detection + resume and
 * exponential-backoff reconnect (docs/API_SPEC.md §4.2 Real-time).
 */
export function useStream(channels: string[]): StreamState {
  const channelsKey = channels.join(",");
  const [state, setState] = useState<StreamState>({
    connected: false,
    lastSeq: -1,
    systemEvents: [],
    reconnecting: false,
  });
  const lastSeqRef = useRef(-1);

  useEffect(() => {
    let ws: WebSocket | null = null;
    let closed = false;
    let attempt = 0;
    let timer: number | undefined;

    const connect = () => {
      const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
      const url = `${proto}//${window.location.host}/api/v1/ws/stream?channels=${encodeURIComponent(channelsKey)}`;
      ws = new WebSocket(url);

      ws.onopen = () => {
        attempt = 0;
        setState((s) => ({ ...s, connected: true, reconnecting: false }));
      };
      ws.onmessage = (ev) => {
        let frame: StreamFrame;
        try {
          frame = JSON.parse(ev.data) as StreamFrame;
        } catch {
          return;
        }
        if (frame.type === "heartbeat") return;
        if (frame.type === "delta" && lastSeqRef.current >= 0 && frame.seq > lastSeqRef.current + 1) {
          ws?.send(JSON.stringify({ op: "resume", from_seq: lastSeqRef.current }));
        }
        if (frame.seq > lastSeqRef.current) lastSeqRef.current = frame.seq;
        setState((s) => ({
          ...s,
          lastSeq: lastSeqRef.current,
          systemEvents:
            frame.channel === "system" && frame.type === "delta"
              ? [frame, ...s.systemEvents].slice(0, 50)
              : s.systemEvents,
        }));
      };
      ws.onclose = () => {
        if (closed) return;
        setState((s) => ({ ...s, connected: false, reconnecting: true }));
        attempt += 1;
        timer = window.setTimeout(connect, Math.min(30_000, 1_000 * 2 ** attempt));
      };
      ws.onerror = () => ws?.close();
    };

    connect();
    return () => {
      closed = true;
      if (timer) window.clearTimeout(timer);
      ws?.close();
    };
  }, [channelsKey]);

  return state;
}
