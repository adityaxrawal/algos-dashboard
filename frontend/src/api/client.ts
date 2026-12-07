import { ApiClientError, parseErrorEnvelope } from "./errors";
import { recordLatency } from "./latency";
import type {
  AuditLogRowDTO,
  DhanStatus,
  DurableEventDTO,
  HealthDTO,
  JobRecord,
  PreflightReportDTO,
  ReconcileResultDTO,
  TelemetryEvent,
} from "../types/terminal";

const MUTATING = new Set(["POST", "PUT", "DELETE", "PATCH"]);
const DEFAULT_TIMEOUT_MS = 15_000;

function authHeaders(init?: RequestInit): Record<string, string> {
  const token = import.meta.env.VITE_ALGO_API_TOKEN;
  if (!token || !MUTATING.has((init?.method ?? "GET").toUpperCase())) return {};
  // Backend accepts either header (api.py:59-78).
  return { "x-algo-token": token, Authorization: `Bearer ${token}` };
}

function linkAbortSignal(controller: AbortController, externalSignal?: AbortSignal | null): () => void {
  if (!externalSignal) return () => {};
  const onAbort = () => controller.abort();
  if (externalSignal.aborted) {
    controller.abort();
    return () => {};
  }
  externalSignal.addEventListener("abort", onAbort, { once: true });
  return () => externalSignal.removeEventListener("abort", onAbort);
}

function toRequestError(err: unknown, timeoutMs: number): ApiClientError {
  const isAbort = err instanceof DOMException && err.name === "AbortError";
  return new ApiClientError(
    isAbort ? `Request timed out after ${Math.round(timeoutMs / 1000)}s` : "Network error reaching API server",
    { status: 0, errorCode: isAbort ? "REQUEST_TIMEOUT" : "NETWORK_ERROR" },
  );
}

async function fetchWithTimeout(url: string, init?: RequestInit & { timeoutMs?: number }): Promise<Response> {
  const timeoutMs = init?.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  const controller = new AbortController();
  const unlink = linkAbortSignal(controller, init?.signal);
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, {
      ...init,
      signal: controller.signal,
      headers: { "Content-Type": "application/json", ...authHeaders(init), ...init?.headers },
    });
  } catch (err) {
    throw toRequestError(err, timeoutMs);
  } finally {
    window.clearTimeout(timer);
    unlink();
  }
}

export async function req<T>(url: string, init?: RequestInit & { timeoutMs?: number }): Promise<T> {
  const t0 = performance.now();
  const res = await fetchWithTimeout(url, init);
  recordLatency(performance.now() - t0); // time to response headers — what the footer calls API latency
  const reqIdHeader = res.headers.get("x-request-id") ?? undefined;
  if (!res.ok) {
    const text = await res.text();
    const { message, errorCode, requestId, details } = parseErrorEnvelope(text, `${res.status} ${res.statusText}`, reqIdHeader);
    throw new ApiClientError(message, { status: res.status, errorCode, requestId, details });
  }
  if (res.status === 204) return undefined as T; // DELETE endpoints answer 204 with no body
  try {
    return (await res.json()) as T;
  } catch {
    throw new ApiClientError("Invalid JSON payload from API", {
      status: res.status,
      errorCode: "INVALID_RESPONSE",
      requestId: reqIdHeader,
    });
  }
}

export const api = {
  health: () => req<HealthDTO>("/api/health"),
  triggerKillLayer2: () => req<Record<string, unknown>>("/api/kill-switch/layer2", { method: "POST" }),
  triggerKillLayer3: (confirmText: string) =>
    req<Record<string, unknown>>("/api/kill-switch/layer3", {
      method: "POST",
      body: JSON.stringify({ confirm_text: confirmText }),
    }),

  reconcileContractNote: (source: "journal" | "backtest", actualCharges: Record<string, number>, runId?: string) =>
    req<ReconcileResultDTO>("/api/reports/reconcile", {
      method: "POST",
      body: JSON.stringify({ source, actual_charges: actualCharges, ...(runId ? { run_id: runId } : {}) }),
    }),
  eventsSince: (afterId = 0, limit = 200) =>
    req<DurableEventDTO[]>(`/api/events?after_id=${afterId}&limit=${limit}`),
  auditLog: (limit = 100) => req<AuditLogRowDTO[]>(`/api/audit?limit=${limit}`),
  opsPreflight: (requireStaticIp = true) =>
    req<PreflightReportDTO>(`/api/ops/preflight?require_static_ip=${requireStaticIp}`),
  jobs: () => req<JobRecord[]>("/api/jobs"),
  dhanStatus: () => req<DhanStatus>("/api/dhan/status"),
  logs: (worker = "all", limit = 200) =>
    req<TelemetryEvent[]>(`/api/logs?worker=${encodeURIComponent(worker)}&limit=${limit}`),
};
