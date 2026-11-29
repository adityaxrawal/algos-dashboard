type MessageHandler = (data: unknown) => void;

export function connectTerminalWS(
  path: string,
  onMessage: MessageHandler,
  onStatus?: (connected: boolean) => void,
  onOpen?: (isReconnect: boolean) => void,
): () => void {
  let ws: WebSocket | null = null;
  let closed = false;
  let retryTimer: number | undefined;
  let attempt = 0;
  let openedOnce = false;

  const scheduleReconnect = () => {
    if (closed || retryTimer !== undefined) return;
    const baseMs = Math.min(30_000, 1000 * 2 ** Math.min(attempt, 5));
    const jitterMs = Math.floor(Math.random() * 500);
    attempt += 1;
    retryTimer = window.setTimeout(() => {
      retryTimer = undefined;
      connect();
    }, baseMs + jitterMs);
  };

  const connect = () => {
    if (closed) return;
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${proto}//${window.location.host}${path}`;
    try {
      ws = new WebSocket(url);
    } catch {
      onStatus?.(false);
      scheduleReconnect();
      return;
    }

    ws.onopen = () => {
      const isReconnect = openedOnce;
      openedOnce = true;
      attempt = 0;
      onStatus?.(true);
      onOpen?.(isReconnect);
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
      scheduleReconnect();
    };

    ws.onerror = () => {
      onStatus?.(false);
      ws?.close();
    };
  };

  connect();

  return () => {
    closed = true;
    if (retryTimer !== undefined) {
      window.clearTimeout(retryTimer);
      retryTimer = undefined;
    }
    ws?.close();
  };
}
