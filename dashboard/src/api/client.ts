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

export class ApiClientError extends Error {
  status: number;
  errorCode: string;
  requestId?: string;
  details?: Record<string, unknown>;

  constructor(
    message: string,
    opts: { status: number; errorCode: string; requestId?: string; details?: Record<string, unknown> },
  ) {
    super(message);
    this.name = "ApiClientError";
    this.status = opts.status;
    this.errorCode = opts.errorCode;
    this.requestId = opts.requestId;
    this.details = opts.details;
  }
}

export function formatError(err: unknown): string {
  if (err instanceof ApiClientError) {
    const code = err.errorCode ? `[${err.errorCode}] ` : "";
    const req = err.requestId ? ` (req:${err.requestId})` : "";
    return `${code}${err.message}${req}`;
  }
  return err instanceof Error ? err.message : String(err);
}

function authHeaders(init?: RequestInit): Record<string, string> {
  const token = import.meta.env.VITE_ALGO_API_TOKEN;
  if (!token || !MUTATING.has((init?.method ?? "GET").toUpperCase())) return {};
  // Backend accepts either header (api.py:59-78).
  return { "x-algo-token": token, Authorization: `Bearer ${token}` };
}

export async function req<T>(url: string, init?: RequestInit & { timeoutMs?: number }): Promise<T> {
  const timeoutMs = init?.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  const controller = new AbortController();
  const externalSignal = init?.signal;
  const onExternalAbort = () => controller.abort();
  if (externalSignal) {
    if (externalSignal.aborted) {
      controller.abort();
    } else {
      externalSignal.addEventListener("abort", onExternalAbort, { once: true });
    }
  }
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);

  let res: Response;
  const t0 = performance.now();
  try {
    res = await fetch(url, {
      ...init,
      signal: controller.signal,
      headers: {
        "Content-Type": "application/json",
        ...authHeaders(init),
        ...(init?.headers || {}),
      },
    });
  } catch (err) {
    const isAbort = err instanceof DOMException && err.name === "AbortError";
    throw new ApiClientError(
      isAbort ? `Request timed out after ${Math.round(timeoutMs / 1000)}s` : "Network error reaching API server",
      { status: 0, errorCode: isAbort ? "REQUEST_TIMEOUT" : "NETWORK_ERROR" },
    );
  } finally {
    window.clearTimeout(timer);
    if (externalSignal) externalSignal.removeEventListener("abort", onExternalAbort);
  }

  recordLatency(performance.now() - t0); // time to response headers — what the footer calls API latency
  const reqIdHeader = res.headers.get("x-request-id") ?? undefined;
  if (!res.ok) {
    const text = await res.text();
    let message = text || `${res.status} ${res.statusText}`;
    let errorCode = `HTTP_${res.status}`;
    let requestId = reqIdHeader;
    let details: Record<string, unknown> | undefined;
    try {
      const parsed = JSON.parse(text) as Record<string, unknown>;
      if (parsed.error && typeof parsed.error === "object") {
        // /api/v1 envelope: { error: { code, message, details, request_id } }
        const env = parsed.error as Record<string, unknown>;
        if (typeof env.message === "string" && env.message) message = env.message;
        if (typeof env.code === "string" && env.code) errorCode = env.code;
        if (typeof env.request_id === "string" && env.request_id) requestId = env.request_id;
        if (env.details && typeof env.details === "object") details = env.details as Record<string, unknown>;
      } else {
        if (typeof parsed.message === "string" && parsed.message) {
          message = parsed.message;
        } else if (typeof parsed.detail === "string" && parsed.detail) {
          message = parsed.detail;
        }
        if (typeof parsed.error_code === "string" && parsed.error_code) errorCode = parsed.error_code;
        if (typeof parsed.request_id === "string" && parsed.request_id) requestId = parsed.request_id;
        if (parsed.details && typeof parsed.details === "object") details = parsed.details as Record<string, unknown>;
      }
    } catch {
      // non-JSON response
    }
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
