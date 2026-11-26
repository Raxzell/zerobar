import { useCallback, useState } from "react";
import VirtualPhone from "./components/VirtualPhone";
import GatewayLogs from "./components/GatewayLogs";
import SetupModal from "./components/SetupModal";

export default function App() {
  const [refreshKey, setRefreshKey] = useState(0);
  const [setupOpen, setSetupOpen] = useState(false);

  const refresh = useCallback(() => setRefreshKey((k) => k + 1), []);
  const closeSetup = useCallback(() => setSetupOpen(false), []);

  return (
    <div className="mx-auto min-h-screen max-w-7xl px-4 py-6 sm:px-6">
      <header className="mb-6 flex flex-wrap items-center justify-between gap-3 border-b border-neutral-800 pb-4">
        <div>
          <h1 className="font-mono text-2xl font-bold tracking-[0.3em] text-amber-300">
            ZEROBAR
          </h1>
          <p className="mt-1 text-xs text-neutral-400">
            Plain-text SMS as a zero-data AI emergency and weather gateway.
          </p>
        </div>
        <button
          type="button"
          onClick={() => setSetupOpen(true)}
          className="rounded-lg border border-amber-500/50 bg-neutral-900 px-4 py-2 text-sm font-semibold text-amber-300 transition hover:bg-amber-500/10"
        >
          Android Gateway &amp; cURL
        </button>
      </header>

      <main className="grid gap-8 lg:grid-cols-[420px_minmax(0,1fr)]">
        <VirtualPhone onSent={refresh} />
        <GatewayLogs refreshKey={refreshKey} />
      </main>

      <footer className="mt-10 border-t border-neutral-900 pt-4 text-[11px] text-neutral-600">
        SMS rides on 2G/4G/5G cellular signaling without mobile data, where the carrier
        supports it.
      </footer>

      <SetupModal open={setupOpen} onClose={closeSetup} />
    </div>
  );
}
