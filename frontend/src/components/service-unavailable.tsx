"use client";
import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";

/** Na zoveel seconden probeert de pagina het zelf opnieuw. */
const RETRY_SECONDS = 15;

/** Getoond als de backend even niet antwoordt (herstart, storing): geen uitlog, wel opnieuw proberen. */
export function ServiceUnavailable() {
  const [seconds, setSeconds] = useState(RETRY_SECONDS);

  useEffect(() => {
    const timer = window.setInterval(() => {
      setSeconds((value) => {
        if (value <= 1) {
          window.location.reload();
          return RETRY_SECONDS;
        }
        return value - 1;
      });
    }, 1000);
    return () => window.clearInterval(timer);
  }, []);

  return (
    <main className="login-page">
      <section className="card login-card" aria-labelledby="storing-titel">
        <span className="app-brand">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src="/icons/icon.svg" alt="" width={28} height={28} />
          Lezen
        </span>
        <div>
          <h1 id="storing-titel">Even niet bereikbaar</h1>
          <p className="muted">
            Lezen antwoordt nu niet, bijvoorbeeld tijdens een update. Je blijft ingelogd.
          </p>
          <p className="muted" role="status" aria-live="polite">
            Opnieuw proberen over {seconds} s.
          </p>
        </div>
        <button type="button" className="desk-primary" onClick={() => window.location.reload()}>
          <RefreshCw size={16} aria-hidden="true" /> Nu opnieuw proberen
        </button>
      </section>
    </main>
  );
}
