import type { ServerResponse } from "node:http";
import { defineConfig, type ProxyOptions } from "vite";
import react from "@vitejs/plugin-react";

const TRANSIENT_PROXY_CODES = new Set(["ECONNRESET", "EPIPE", "ECONNREFUSED"]);

function configureProxy(proxy: Parameters<NonNullable<ProxyOptions["configure"]>>[0]) {
  proxy.on("error", (err, _req, res) => {
    const code = (err as NodeJS.ErrnoException).code;
    if (code && TRANSIENT_PROXY_CODES.has(code)) {
      if (res && "writeHead" in res && !res.headersSent) {
        (res as ServerResponse).writeHead(502, { "Content-Type": "application/json" });
        (res as ServerResponse).end(JSON.stringify({ detail: "Backend restarting or unavailable" }));
      }
      return;
    }
    console.error("[vite proxy error]", err);
  });
  proxy.on("proxyReqWs", (_proxyReq, _req, socket) => {
    socket.on("error", (err) => {
      const code = (err as NodeJS.ErrnoException).code;
      if (!code || !TRANSIENT_PROXY_CODES.has(code)) {
        console.error("[vite ws socket error]", err);
      }
    });
  });
}

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        ws: true, // RT-01 lives at /api/v1/ws/stream
        configure: configureProxy,
      },
      "/ws": {
        target: "ws://127.0.0.1:8000",
        ws: true,
        configure: configureProxy,
      },
    },
  },
});
