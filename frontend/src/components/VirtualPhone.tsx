import { useEffect, useRef, useState } from "react";
import { sendSms } from "../api";

interface Props {
  /** Called after every send attempt so the inspector can refresh. */
  onSent: () => void;
}

interface Bubble {
  id: number;
  dir: "out" | "in" | "sys";
  text: string;
  time: string;
  /** Shown under ZeroBar replies: char_count / segment_count. */
  meta?: { chars: number; segments: number };
}

const PRESETS = [
  "CUACA Jakarta",
  "WEATHER Tokyo",
  "PERINGATAN",
  "Gempa saat di dalam gedung",
  "BANTUAN",
];

const MAX_INPUT = 160;

function timeLabel(d: Date = new Date()): string {
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

/** Clock that re-renders on each new minute. */
function useClock(): string {
  const [now, setNow] = useState(() => timeLabel());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(timeLabel()), 10_000);
    return () => window.clearInterval(timer);
  }, []);
  return now;
}

/** Cellular signal: SMS still has a link, so 3 of 5 bars are lit. */
function SignalBars() {
  return (
    <span className="inline-flex items-end gap-[1.5px]" role="img" aria-label="Cellular signal for SMS">
      {[3, 5, 7, 9, 11].map((h, i) => (
        <span
          key={h}
          className={`w-[2.5px] rounded-[1px] ${i < 3 ? "bg-white" : "bg-white/25"}`}
          style={{ height: h }}
        />
      ))}
    </span>
  );
}

function Battery() {
  return (
    <span className="inline-flex items-center" role="img" aria-label="Battery 80 percent">
      <span className="relative h-[9px] w-[19px] rounded-[2px] border border-white/80 p-[1px]">
        <span className="block h-full w-[80%] rounded-[1px] bg-white" />
      </span>
      <span className="ml-[1px] h-[4px] w-[1.5px] rounded-r-sm bg-white/80" />
    </span>
  );
}

export default function VirtualPhone({ onSent }: Props) {
  const clock = useClock();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [thread, setThread] = useState<Bubble[]>([
    {
      id: 0,
      dir: "sys",
      text: "Text HELP to see commands. No mobile data needed.",
      time: timeLabel(),
    },
  ]);
  const nextId = useRef(1);
  const threadRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = threadRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [thread, busy]);

  const push = (b: Omit<Bubble, "id" | "time">) =>
    setThread((t) => [...t, { ...b, id: nextId.current++, time: timeLabel() }]);

  async function send(override?: string) {
    const body = (override ?? text).trim();
    if (!body || busy) return;
    setText("");
    setBusy(true);
    push({ dir: "out", text: body });
    try {
      const res = await sendSms(body);
      push({
        dir: "in",
        text: res.reply,
        meta: { chars: res.telemetry.char_count, segments: res.telemetry.segments },
      });
    } catch {
      push({ dir: "sys", text: "Message not delivered. Cannot reach the gateway." });
    } finally {
      setBusy(false);
      onSent();
    }
  }

  return (
    <div className="relative mx-auto w-full max-w-[380px] px-1.5">
      {/* Side buttons: mute switch + volume on the left, power on the top-right edge */}
      <span aria-hidden="true" className="absolute left-0 top-[92px] h-6 w-1.5 rounded-l-sm bg-gradient-to-r from-neutral-500 to-neutral-700" />
      <span aria-hidden="true" className="absolute left-0 top-[136px] h-10 w-1.5 rounded-l-sm bg-gradient-to-r from-neutral-500 to-neutral-700" />
      <span aria-hidden="true" className="absolute left-0 top-[186px] h-10 w-1.5 rounded-l-sm bg-gradient-to-r from-neutral-500 to-neutral-700" />
      <span aria-hidden="true" className="absolute right-0 top-[110px] h-14 w-1.5 rounded-r-sm bg-gradient-to-l from-neutral-500 to-neutral-700" />

      <section
        aria-label="Smartphone SMS client"
        className="relative flex flex-col rounded-[3rem] bg-gradient-to-b from-neutral-700 via-neutral-900 to-neutral-800 p-[3px] shadow-[0_25px_60px_rgba(0,0,0,0.8)]"
      >
        <div className="flex flex-col rounded-[2.85rem] bg-gradient-to-b from-neutral-900 to-black px-3.5 ring-1 ring-white/10">
          {/* Top bezel: camera dot + earpiece grille */}
          <div className="flex h-16 items-center justify-center gap-3" aria-hidden="true">
            <span className="h-2.5 w-2.5 rounded-full bg-neutral-800 ring-1 ring-neutral-700">
              <span className="m-[3px] block h-1 w-1 rounded-full bg-sky-950" />
            </span>
            <span className="h-1.5 w-14 rounded-full bg-neutral-800 ring-1 ring-neutral-700 [background-image:repeating-linear-gradient(90deg,#111_0,#111_1px,transparent_1px,transparent_3px)]" />
          </div>

          {/* Screen */}
          <div className="flex h-[560px] flex-col overflow-hidden rounded-[3px] bg-neutral-950 ring-1 ring-black">
            {/* Status bar */}
            <div className="grid grid-cols-[1fr_auto_1fr] items-center bg-black px-2 py-[3px] text-[10px] font-semibold text-white">
              <span className="flex items-center gap-1.5">
                <SignalBars />
              </span>
              <span className="tracking-wide">NO DATA - SMS ONLY</span>
              <span className="flex items-center justify-end gap-1.5">
                <span className="tabular-nums">{clock}</span>
                <Battery />
              </span>
            </div>

            {/* Classic SMS header bar */}
            <header className="border-b border-black bg-gradient-to-b from-slate-600 to-slate-800 px-3 py-1.5 text-center shadow-[inset_0_1px_0_rgba(255,255,255,0.15)]">
              <h2 className="text-[15px] font-bold leading-tight text-white [text-shadow:0_-1px_0_rgba(0,0,0,0.5)]">
                ZeroBar Gateway
              </h2>
              <p className="text-[10px] leading-tight text-slate-300">
                Plain text over cellular signaling
              </p>
            </header>

            {/* Conversation */}
            <div
              ref={threadRef}
              className="flex-1 space-y-2.5 overflow-y-auto bg-neutral-900 px-2.5 py-3"
              role="log"
              aria-live="polite"
              aria-label="SMS conversation"
            >
              {thread.map((b) => {
                if (b.dir === "sys") {
                  return (
                    <p key={b.id} className="mx-auto max-w-[85%] text-center text-[10px] text-neutral-500">
                      {b.text}
                    </p>
                  );
                }
                const out = b.dir === "out";
                return (
                  <div key={b.id} className={`flex flex-col ${out ? "items-end" : "items-start"}`}>
                    <div
                      className={`max-w-[80%] whitespace-pre-wrap break-words px-3 py-1.5 text-[13px] leading-snug shadow-[inset_0_1px_0_rgba(255,255,255,0.2)] ${
                        out
                          ? "rounded-2xl rounded-br-sm bg-gradient-to-b from-[#5fd35f] to-[#2fae2f] text-white"
                          : "rounded-2xl rounded-bl-sm bg-gradient-to-b from-slate-600 to-slate-700 text-slate-50"
                      }`}
                    >
                      {b.text}
                    </div>
                    <div className="mt-0.5 px-1 font-mono text-[9px] text-neutral-500">
                      {b.time}
                      {b.meta && ` | ${b.meta.chars} chars / ${b.meta.segments} seg`}
                    </div>
                  </div>
                );
              })}
              {busy && (
                <div className="flex items-start">
                  <div
                    className="flex gap-1 rounded-2xl rounded-bl-sm bg-slate-700 px-3.5 py-2.5"
                    aria-label="Waiting for gateway"
                  >
                    {[0, 1, 2].map((i) => (
                      <span
                        key={i}
                        className="h-1.5 w-1.5 animate-pulse rounded-full bg-slate-300"
                        style={{ animationDelay: `${i * 200}ms` }}
                      />
                    ))}
                  </div>
                </div>
              )}
            </div>

            {/* Preset chips: wrap so every chip stays fully visible */}
            <div
              className="flex flex-wrap gap-1.5 border-t border-black bg-neutral-900 px-2 py-2"
              role="group"
              aria-label="Quick test messages"
            >
              {PRESETS.map((p) => (
                <button
                  key={p}
                  type="button"
                  disabled={busy}
                  onClick={() => void send(p)}
                  className="rounded-full border border-slate-600 bg-slate-800 px-2.5 py-1 text-[11px] leading-none text-slate-100 transition hover:border-[#4cc94c] hover:text-[#7be07b] disabled:cursor-not-allowed disabled:opacity-40"
                >
                  {p}
                </button>
              ))}
            </div>

            {/* Composer */}
            <form
              className="flex items-center gap-1.5 border-t border-black bg-gradient-to-b from-neutral-800 to-neutral-900 px-2 py-1.5"
              onSubmit={(e) => {
                e.preventDefault();
                void send();
              }}
            >
              <label htmlFor="sms-input" className="sr-only">
                Text message
              </label>
              <input
                id="sms-input"
                value={text}
                maxLength={MAX_INPUT}
                onChange={(e) => setText(e.target.value)}
                placeholder="Text Message"
                autoComplete="off"
                className="min-w-0 flex-1 rounded-2xl border border-neutral-600 bg-neutral-950 px-3 py-1.5 text-[13px] text-neutral-100 shadow-[inset_0_1px_2px_rgba(0,0,0,0.6)] placeholder:text-neutral-500 focus:border-[#4cc94c] focus:outline-none"
              />
              <button
                type="submit"
                disabled={busy || !text.trim()}
                className="rounded-lg border border-[#2a8f2a] bg-gradient-to-b from-[#5fd35f] to-[#2fae2f] px-3 py-1.5 text-[13px] font-bold text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.35)] transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-40"
              >
                Send
              </button>
            </form>
          </div>

          {/* Bottom bezel: Home button */}
          <div className="flex h-[76px] items-center justify-center">
            <button
              type="button"
              aria-label="Home: scroll to latest message"
              onClick={() => {
                const el = threadRef.current;
                if (el) el.scrollTop = el.scrollHeight;
              }}
              className="flex h-12 w-12 items-center justify-center rounded-full bg-gradient-to-b from-neutral-900 to-neutral-800 shadow-[inset_0_2px_4px_rgba(0,0,0,0.9),0_1px_0_rgba(255,255,255,0.08)] ring-1 ring-neutral-700 transition active:scale-95"
            >
              <span className="h-3.5 w-3.5 rounded-[4px] border border-neutral-500" aria-hidden="true" />
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}
