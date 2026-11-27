import { useEffect, useState } from "react";
import { INCOMING_URL } from "../api";

interface Props {
  open: boolean;
  onClose: () => void;
}

const CURL = `curl -X POST ${INCOMING_URL} \\
  -H "Content-Type: application/json" \\
  -d '{"sender":"+6281234567890","message":"WEATHER Jakarta","source":"simulator"}'`;

const WEBHOOK_BODY = `{
  "event": "sms:received",
  "payload": { "message": "WEATHER Jakarta", "phoneNumber": "+6281234567890" }
}`;

function CopyBlock({ text, label }: { text: string; label: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setState("copied");
    } catch {
      setState("failed");
    }
    window.setTimeout(() => setState("idle"), 1800);
  }

  return (
    <div className="relative">
      <pre className="overflow-x-auto rounded border border-neutral-800 bg-black/60 p-3 pr-20 font-mono text-xs text-amber-200">
        {text}
      </pre>
      <button
        type="button"
        onClick={() => void copy()}
        aria-label={`Copy ${label}`}
        className="absolute right-2 top-2 rounded border border-neutral-700 bg-neutral-800 px-2 py-1 text-[11px] text-neutral-200 hover:bg-neutral-700"
      >
        {state === "copied" ? "Copied" : state === "failed" ? "Copy failed" : "Copy"}
      </button>
    </div>
  );
}

export default function SetupModal({ open, onClose }: Props) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/80 p-4 sm:items-center"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="setup-title"
        className="w-full max-w-2xl rounded-xl border border-neutral-700 bg-neutral-900 p-5 shadow-2xl"
      >
        <div className="mb-4 flex items-start justify-between gap-4">
          <h2 id="setup-title" className="text-lg font-bold text-amber-300">
            Android Gateway &amp; cURL
          </h2>
          <button
            type="button"
            autoFocus
            onClick={onClose}
            aria-label="Close"
            className="rounded border border-neutral-700 px-2 py-0.5 text-sm text-neutral-300 hover:bg-neutral-800"
          >
            Esc
          </button>
        </div>

        <h3 className="mb-1 text-xs font-bold uppercase tracking-widest text-neutral-400">
          Endpoint
        </h3>
        <p className="mb-1 text-xs text-neutral-400">
          Every inbound SMS, from the simulator or a real phone, goes to one URL.
        </p>
        <CopyBlock text={`POST ${INCOMING_URL}`} label="endpoint" />

        <h3 className="mb-1 mt-5 text-xs font-bold uppercase tracking-widest text-neutral-400">
          Test with cURL
        </h3>
        <CopyBlock text={CURL} label="cURL command" />

        <h3 className="mb-2 mt-5 text-xs font-bold uppercase tracking-widest text-neutral-400">
          Connect an Android SMS gateway app
        </h3>
        <ol className="list-decimal space-y-1.5 pl-5 text-sm text-neutral-300">
          <li>
            Deploy the backend to a public HTTPS URL. The phone cannot reach
            <span className="font-mono text-xs text-neutral-400"> localhost</span>.
          </li>
          <li>
            Install an Android SMS gateway app that can forward received SMS to a webhook.
            ZeroBar reads the{" "}
            <span className="font-mono text-xs">sms:received</span> webhook of{" "}
            <em>SMS Gateway for Android</em>. Apps such as Traccar SMS Gateway or SMS Forwarder
            can also work if they send JSON.
          </li>
          <li>
            Set the webhook URL to the endpoint above, method POST, content type JSON.
          </li>
          <li>
            The body needs a sender and a message. ZeroBar accepts{" "}
            <span className="font-mono text-xs">sender</span>,{" "}
            <span className="font-mono text-xs">from</span> or{" "}
            <span className="font-mono text-xs">phoneNumber</span>, and{" "}
            <span className="font-mono text-xs">message</span>,{" "}
            <span className="font-mono text-xs">body</span> or{" "}
            <span className="font-mono text-xs">text</span>.
          </li>
          <li>
            The reply comes back in the HTTP response as{" "}
            <span className="font-mono text-xs">reply</span>. Use your gateway app to send it
            back to the sender as an SMS.
          </li>
        </ol>

        <div className="mt-3">
          <CopyBlock text={WEBHOOK_BODY} label="webhook body example" />
        </div>

        <p className="mt-4 rounded border border-neutral-800 bg-neutral-950/60 p-3 text-xs text-neutral-400">
          The person texting needs no mobile data. SMS rides on 2G/4G/5G cellular signaling
          where the carrier supports it. The gateway phone or server still needs an internet
          link to reach this backend.
        </p>
      </div>
    </div>
  );
}
