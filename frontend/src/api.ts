export const API_BASE: string =
  (import.meta.env.VITE_API_BASE_URL ?? "").trim().replace(/\/+$/, "") ||
  "http://localhost:8000";

export const INCOMING_URL = `${API_BASE}/api/sms/incoming`;

/** Reference webpage size used for the bandwidth-saved metric (2.4 MB). */
export const REFERENCE_PAGE_BYTES = 2_400_000;

/** Hard SMS cap from the product constraints. */
export const MAX_SMS_CHARS = 300;

/** How long the simulator waits for the gateway before giving up. */
export const REQUEST_TIMEOUT_MS = 45_000;

/** Phone number the simulator sends from. */
export const DEMO_SENDER = "+6281234567890";

export interface Telemetry {
  route: string;
  latency_ms: number;
  char_count: number;
  segments: number;
  payload_bytes: number;
  bandwidth_saved_bytes: number;
  used_llm: boolean;
}

export interface SmsResponse {
  reply: string;
  telemetry: Telemetry;
}

export interface LogEntry {
  id: number;
  ts: string;
  sender: string;
  source: string;
  inbound: string;
  outbound: string;
  route_type: string;
  latency_ms: number;
  char_count: number;
  segment_count: number;
  byte_size: number;
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const controller = new AbortController();
  // 45 s covers a Render cold start plus the backend's Open-Meteo retry.
  const timer = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const res = await fetch(url, { ...init, signal: controller.signal });
    if (!res.ok) {
      throw new Error(`Gateway returned HTTP ${res.status}`);
    }
    return (await res.json()) as T;
  } finally {
    window.clearTimeout(timer);
  }
}

export function sendSms(message: string): Promise<SmsResponse> {
  return request<SmsResponse>(INCOMING_URL, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      sender: DEMO_SENDER,
      message,
      source: "simulator",
    }),
  });
}

export function fetchLogs(): Promise<LogEntry[]> {
  return request<LogEntry[]>(`${API_BASE}/api/logs`);
}
