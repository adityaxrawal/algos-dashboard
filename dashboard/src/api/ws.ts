type MessageHandler = (data: unknown) => void;

export function connectTerminalWS(
  path: string,
  onMessage: MessageHandler,
  onStatus?: (connected: boolean) => void,
  onOpen?: () => void,
): () => void {
  let ws: WebSocket | null = null;
  let closed = false;
  let retryTimer: number | undefined;

  const connect = () => {
    if (closed) return;
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${proto}//${window.location.host}${path}`;
    ws = new WebSocket(url);

    ws.onopen = () => {
      onStatus?.(true);
      onOpen?.();
    };

    ws.onmessage = (ev) => {
      try {
        onMessage(JSON.parse(ev.data));
      } catch {
        // ignore malformed frames
      }
    };

    ws.onclose = () => {
      onStatus?.(false);
      if (!closed) {
        retryTimer = window.setTimeout(connect, 2500);
      }
    };

    ws.onerror = () => {
      onStatus?.(false);
      ws?.close();
    };
  };

  connect();

  return () => {
    closed = true;
    if (retryTimer) window.clearTimeout(retryTimer);
    ws?.close();
  };
}
