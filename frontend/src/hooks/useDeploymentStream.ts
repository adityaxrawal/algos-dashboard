import { useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { StreamClient } from "../api/stream";
import { useTerminalStore } from "../store/terminalStore";
import { applyFrame, isSyncFrame, onStreamStatus } from "./streamCache";

/** Mounts the RT-01 connection once (App level) and keeps TanStack Query caches in sync. */
export function useDeploymentStream(): void {
  const qc = useQueryClient();
  const setStreamConnected = useTerminalStore((s) => s.setStreamConnected);
  const setWsConnected = useTerminalStore((s) => s.setWsConnected);
  const pushSystemEvent = useTerminalStore((s) => s.pushSystemEvent);
  const setStreamSeq = useTerminalStore((s) => s.setStreamSeq);
  useEffect(() => {
    const client = new StreamClient({
      channels: ["deployment", "positions", "pnl", "orders", "jobs", "system", "market"],
      onFrame: (f) => {
        applyFrame(qc, f);
        // sync progress is not an alert: it drives the chip, not the System view's alert list
        if (f.channel === "system" && f.type === "delta" && !isSyncFrame(f)) pushSystemEvent(f as unknown as Parameters<typeof pushSystemEvent>[0]);
        setStreamSeq(client.state.lastSeq);
      },
      onStatus: (up) => {
        setStreamConnected(up);
        setWsConnected(up);
        onStreamStatus(qc, up); // reconnect: reconcile with REST
      },
    });
    client.start();
    return () => client.stop();
  }, [qc, setStreamConnected, setWsConnected, pushSystemEvent, setStreamSeq]);
}
