"use client";
import { useEffect, useState, type FormEvent } from "react";
import { Eye, EyeOff, LogIn } from "lucide-react";
import { api, send } from "@/lib/api";
import { isStandaloneApp, ssoNotice, ssoStartHref } from "@/lib/sso";

type LoginResult = { id: string; email: string; name: string };

/**
 * Inlogpagina. Er is geen openbare registratie: accounts worden door de eigenaar beheerd.
 * Met `sso` (Bonkbox Start is ingesteld en bereikbaar) staat er een knop voor de centrale login
 * naast het eigen formulier, behalve in de beginscherm-app (eigen cookies).
 */
export function LoginForm({
  next = "/",
  sso = false,
  ssoReason = null,
  ssoWait = null,
  loggedOut = false,
}: {
  next?: string;
  sso?: boolean;
  ssoReason?: string | null;
  ssoWait?: string | null;
  loggedOut?: boolean;
}) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [visible, setVisible] = useState(false);
  // Pas na het laden bekend; tot dan geen knop, zodat de beginscherm-app hem nooit even toont.
  const [standalone, setStandalone] = useState(true);
  useEffect(() => {
    setStandalone(isStandaloneApp({
      standalone: (navigator as Navigator & { standalone?: boolean }).standalone,
      matchMedia: (query) => window.matchMedia(query),
    }));
  }, []);
  const showSso = sso && !standalone;
  const notice = ssoNotice(ssoReason, ssoWait);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      await api<LoginResult>(
        "/auth/login",
        send("POST", { email: String(fields.get("email") ?? ""), password: fields.get("password") }),
      );
      // Volledige navigatie, zodat de server de nieuwe sessiecookie meteen ziet.
      // `next` is "/" of een artikellink uit de widget (zie afterLoginHref).
      window.location.assign(next);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Inloggen is niet gelukt. Probeer opnieuw.");
      setBusy(false);
    }
  }

  return (
    <main className="login-page">
      <section className="card login-card" aria-labelledby="inloggen-titel">
        <span className="app-brand">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src="/icons/icon.svg" alt="" width={28} height={28} />
          Lezen
        </span>
        <div>
          <h1 id="inloggen-titel">Inloggen</h1>
          <p className="muted">Je kranten en nieuwsbrieven op één rustige plek.</p>
        </div>
        {notice && (
          <p className="fin-error" role="alert">
            {notice}
          </p>
        )}
        {loggedOut && sso && (
          <p className="muted" role="status">
            Je bent uitgelogd in Lezen. Ben je nog ingelogd op Bonkbox Start, dan kom je met de knop
            direct weer binnen.
          </p>
        )}
        {showSso && (
          <>
            <a className="desk-primary login-sso" href={ssoStartHref(next)}>
              <LogIn size={16} aria-hidden="true" /> Inloggen met Bonkbox Start
            </a>
            <p className="login-divider muted">of met je wachtwoord voor Lezen</p>
          </>
        )}
        <form className="form" onSubmit={submit}>
          <label>
            E-mailadres of gebruikersnaam
            <input
              type="text"
              name="email"
              autoComplete="username"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              required
              maxLength={254}
              placeholder="naam@voorbeeld.nl of gebruikersnaam"
            />
          </label>
          <label>
            Wachtwoord
            <span className="password-field">
              <input
                type={visible ? "text" : "password"}
                name="password"
                autoComplete="current-password"
                required
                maxLength={500}
              />
              <button
                type="button"
                className="icon-button"
                aria-label={visible ? "Wachtwoord verbergen" : "Wachtwoord tonen"}
                aria-pressed={visible}
                onClick={() => setVisible((value) => !value)}
              >
                {visible ? <EyeOff size={18} aria-hidden="true" /> : <Eye size={18} aria-hidden="true" />}
              </button>
            </span>
          </label>
          {error && (
            <p className="fin-error" role="alert">
              {error}
            </p>
          )}
          <button className={showSso ? "desk-secondary" : "desk-primary"} disabled={busy}>
            <LogIn size={16} aria-hidden="true" /> {busy ? "Bezig met inloggen…" : "Inloggen"}
          </button>
        </form>
      </section>
    </main>
  );
}
