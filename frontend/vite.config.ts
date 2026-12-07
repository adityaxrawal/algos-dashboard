import type { ServerResponse } from "node:http";
import { defineConfig, type ProxyOptions } from "vite";
import react from "@vitejs/plugin-react";

const TRANSIENT_PROXY_CODES = new Set(["ECONNRESET", "EPIPE", "ECONNREFUSED"]);

function isServerResponse(res: unknown): res is ServerResponse {
  return Boolean(res && typeof res === "object" && "writeHead" in res);
}

function writeProxy502(res: unknown) {
  if (!isServerResponse(res) || res.headersSent) return;
  res.writeHead(502, { "Content-Type": "application/json" });
  res.end(JSON.stringify({ detail: "Backend restarting or unavailable" }));
}

function handleProxyError(err: Error, res: unknown) {
  const code = (err as NodeJS.ErrnoException).code;
  if (code && TRANSIENT_PROXY_CODES.has(code)) {
    writeProxy502(res);
    return;
  }
  console.error("[vite proxy error]", err);
}

function configureProxy(proxy: Parameters<NonNullable<ProxyOptions["configure"]>>[0]) {
  proxy.on("error", (err, _req, res) => handleProxyError(err, res));
  proxy.on("proxyReqWs", (_proxyReq, _req, socket) => {
    socket.on("error", (err) => {
      const code = (err as NodeJS.ErrnoException).code;
      if (!code || !TRANSIENT_PROXY_CODES.has(code)) {
        console.error("[vite ws socket error]", err);
      }
    });
  });
}

const API_TARGET = process.env.VITE_API_TARGET ?? "http://127.0.0.1:8000";
const WS_TARGET = API_TARGET.replace(/^http/, "ws");
const DEV_PORT = Number(process.env.VITE_DEV_PORT ?? 5173);

export default defineConfig({
  plugins: [react()],
  server: {
    port: DEV_PORT,
    strictPort: true,
    proxy: {
      "/api": {
        target: API_TARGET,
        ws: true, // RT-01 lives at /api/v1/ws/stream
        configure: configureProxy,
      },
      "/ws": {
        target: WS_TARGET,
        ws: true,
        configure: configureProxy,
      },
    },
  },
});
