import { useEffect, useState } from "react";
import { fetchLogs, MAX_SMS_CHARS, REFERENCE_PAGE_BYTES } from "../api";
import type { LogEntry } from "../api";

interface Props {
  /** Bump this to refetch immediately (e.g. after a message is sent). */
  refreshKey: number;
}

const POLL_MS = 8000;

function savedPercent(bytes: number): string {
  const pct = (1 - bytes / REFERENCE_PAGE_BYTES) * 100;
  return `${Math.max(pct, 0).toFixed(3)}%`;
}

function formatMB(bytes: number): string {
  return `${(bytes / 1_000_000).toFixed(2)} MB`;
}

function timeOf(ts: string): string {
  const d = new Date(ts);
  return Number.isNaN(d.getTime())
    ? ts
    : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded border border-neutral-800 bg-neutral-950/60 px-2 py-1.5">
      <div className="text-[9px] uppercase tracking-widest text-neutral-500">{label}</div>
      <div className="font-mono text-xs text-neutral-100">{value}</div>
    </div>
  );
}

function Summary({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-neutral-800 bg-neutral-900/70 px-3 py-2">
      <div className="text-[10px] uppercase tracking-widest text-neutral-500">{label}</div>
      <div className="font-mono text-xl font-bold text-amber-300">{value}</div>
    </div>
  );
}

export default function GatewayLogs({ refreshKey }: Props) {
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const data = await fetchLogs();
        if (alive) {
          setLogs(data);
          setError(null);
        }
      } catch {
        if (alive) setError("Cannot reach the gateway. Is the backend running?");
      } finally {
        if (alive) setLoading(false);
      }
    };
    void load();
    const timer = window.setInterval(() => void load(), POLL_MS);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [refreshKey]);

  const total = logs.length;
  const avgLatency = total ? Math.round(logs.reduce((s, l) => s + l.latency_ms, 0) / total) : 0;
  const saved = logs.reduce((s, l) => s + Math.max(REFERENCE_PAGE_BYTES - l.byte_size, 0), 0);

  return (
    <section aria-label="Gateway telemetry inspector" className="min-w-0">
      <div className="mb-3 flex items-center justify-between">
        <h2 className="text-sm font-bold uppercase tracking-widest text-neutral-300">
          Gateway Telemetry Inspector
        </h2>
        <span className="flex items-center gap-1.5 text-[11px] text-neutral-500">
          <span
            className={`inline-block h-2 w-2 rounded-full ${error ? "bg-red-500" : "bg-emerald-500"}`}
            aria-hidden="true"
          />
          {error ? "offline" : "live"}
        </span>
      </div>

      <div className="mb-4 grid grid-cols-1 gap-2 sm:grid-cols-3">
        <Summary label="Total SMS (latest 50)" value={String(total)} />
        <Summary label="Avg latency" value={`${avgLatency} ms`} />
        <Summary label="Total data saved" value={formatMB(saved)} />
      </div>

      {error && (
        <div role="alert" className="mb-3 rounded border border-red-900 bg-red-950/50 px-3 py-2 text-xs text-red-300">
          {error}
        </div>
      )}

      {loading ? (
        <p className="text-sm text-neutral-500">Loading transactions...</p>
      ) : logs.length === 0 && !error ? (
        <p className="rounded border border-dashed border-neutral-800 px-3 py-6 text-center text-sm text-neutral-500">
          No transactions yet. Send a message from the phone.
        </p>
      ) : (
        <ul className="max-h-[640px] space-y-2 overflow-y-auto pr-1">
          {logs.map((l) => {
            const rag = l.route_type === "rag";
            return (
              <li key={l.id} className="rounded-lg border border-neutral-800 bg-neutral-900/70 p-3">
                <div className="mb-2 flex flex-wrap items-center gap-2">
                  <span
                    className={`rounded px-2 py-0.5 font-mono text-[10px] font-bold tracking-wider ${
                      rag
                        ? "bg-fuchsia-500/15 text-fuchsia-300 ring-1 ring-fuchsia-500/40"
                        : "bg-emerald-500/15 text-emerald-300 ring-1 ring-emerald-500/40"
                    }`}
                  >
                    {rag ? "GROUNDED_RAG" : "DETERMINISTIC_API"}
                  </span>
                  <span className="font-mono text-[10px] uppercase text-neutral-500">
                    {l.route_type} | {l.source}
                  </span>
                  <span className="ml-auto font-mono text-[10px] text-neutral-500">
                    #{l.id} {timeOf(l.ts)}
                  </span>
                </div>

                <p className="mb-2 truncate font-mono text-xs text-neutral-400" title={l.inbound}>
                  &gt; {l.inbound}
                </p>

                <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-5">
                  <Metric label="Latency" value={`${l.latency_ms} ms`} />
                  <Metric label="Chars" value={`${l.char_count} / ${MAX_SMS_CHARS} chars`} />
                  <Metric label="Segments" value={`${l.segment_count}/2`} />
                  <Metric label="Payload" value={`${l.byte_size} bytes`} />
                  <Metric label="Data saved" value={savedPercent(l.byte_size)} />
                </div>
              </li>
            );
          })}
        </ul>
      )}
      <p className="mt-3 text-[11px] text-neutral-600">
        Data saved is measured against a {formatMB(REFERENCE_PAGE_BYTES)} webpage.
      </p>
    </section>
  );
}
