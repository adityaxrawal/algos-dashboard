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

function pickString(obj: Record<string, unknown>, key: string): string | undefined {
  const val = obj[key];
  return typeof val === "string" && val ? val : undefined;
}

function extractErrorSource(text: string): Record<string, unknown> | null {
  try {
    const parsed = JSON.parse(text) as Record<string, unknown>;
    return parsed.error && typeof parsed.error === "object"
      ? (parsed.error as Record<string, unknown>)
      : parsed;
  } catch {
    return null;
  }
}

function pickFirstString(obj: Record<string, unknown>, keys: string[], fallback: string): string {
  for (const k of keys) {
    const v = pickString(obj, k);
    if (v) return v;
  }
  return fallback;
}

export function parseErrorEnvelope(text: string, fallbackStatus: string, reqIdHeader?: string) {
  const defaultCode = `HTTP_${fallbackStatus.split(" ")[0]}`;
  const src = extractErrorSource(text);
  if (!src) {
    return { message: text || fallbackStatus, errorCode: defaultCode, requestId: reqIdHeader, details: undefined };
  }
  const details = src.details && typeof src.details === "object" ? (src.details as Record<string, unknown>) : undefined;
  return {
    message: pickFirstString(src, ["message", "detail"], text || fallbackStatus),
    errorCode: pickFirstString(src, ["code", "error_code"], defaultCode),
    requestId: pickString(src, "request_id") ?? reqIdHeader,
    details,
  };
}
