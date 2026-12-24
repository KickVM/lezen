"use client";
import { useState, type FormEvent } from "react";
import { Download, KeyRound, LogOut } from "lucide-react";
import { api, send } from "@/lib/api";
import { logout } from "@/lib/session";
import { DeviceSessions } from "./device-sessions";

const errorText = (e: unknown) => (e instanceof Error ? e.message : "Dit is niet gelukt. Probeer opnieuw.");
const MIN_PASSWORD = 10;

/** Instellingen: wachtwoord wijzigen, ingelogde apparaten, privacy-export en uitloggen. */
export function AccountSettings({ name, email }: { name: string; email: string }) {
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState("");

  async function changePassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const current = String(fields.get("current_password") ?? "");
    const next = String(fields.get("new_password") ?? "");
    setError("");
    setNotice("");
    if (next.length < MIN_PASSWORD) {
      setError(`Kies een nieuw wachtwoord van minstens ${MIN_PASSWORD} tekens.`);
      return;
    }
    if (next !== String(fields.get("repeat_password") ?? "")) {
      setError("De twee nieuwe wachtwoorden komen niet overeen.");
      return;
    }
    setBusy("password");
    try {
      await api("/auth/password", send("POST", { current_password: current, new_password: next }));
      form.reset();
      setNotice("Wachtwoord gewijzigd. Andere apparaten zijn uitgelogd en widgetcodes zijn ingetrokken.");
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy("");
    }
  }

  async function exportData() {
    setBusy("export");
    setError("");
    setNotice("");
    try {
      const data = await api<unknown>("/auth/export");
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `lezen-export-${new Date().toISOString().slice(0, 10)}.json`;
      document.body.append(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      setNotice("Je gegevens zijn gedownload.");
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy("");
    }
  }

  return (
    <section className="card settings-card" aria-labelledby="account-titel">
      <h2 id="account-titel">
        <KeyRound size={18} aria-hidden="true" /> Account
      </h2>
      <p className="muted">
        Ingelogd als <strong>{name}</strong> ({email}).
      </p>
      {error && (
        <p className="fin-error" role="alert">
          {error}
        </p>
      )}
      {notice && (
        <p className="form-success" role="status">
          {notice}
        </p>
      )}

      <h3 className="appearance-heading">Wachtwoord wijzigen</h3>
      <form className="form" onSubmit={changePassword}>
        <label>
          Huidig wachtwoord
          <input type="password" name="current_password" autoComplete="current-password" required maxLength={500} />
        </label>
        <label>
          Nieuw wachtwoord
          <input
            type="password"
            name="new_password"
            autoComplete="new-password"
            required
            minLength={MIN_PASSWORD}
            maxLength={500}
          />
          <small className="muted">Minstens {MIN_PASSWORD} tekens.</small>
        </label>
        <label>
          Nieuw wachtwoord herhalen
          <input
            type="password"
            name="repeat_password"
            autoComplete="new-password"
            required
            minLength={MIN_PASSWORD}
            maxLength={500}
          />
        </label>
        <div className="form-actions">
          <button className="desk-primary" disabled={busy === "password"}>
            {busy === "password" ? "Opslaan…" : "Wachtwoord wijzigen"}
          </button>
        </div>
      </form>

      <DeviceSessions />

      <h3 className="appearance-heading">Privacy</h3>
      <p className="muted">
        Download een overzicht van je gegevens in Lezen. Inloggegevens en cookies van kranten en
        mailboxen zitten daar nooit in.
      </p>
      <div className="form-actions">
        <button type="button" className="desk-secondary" disabled={busy === "export"} onClick={() => void exportData()}>
          <Download size={15} aria-hidden="true" /> {busy === "export" ? "Downloaden…" : "Gegevens downloaden"}
        </button>
        <button type="button" className="desk-secondary" onClick={() => void logout()}>
          <LogOut size={15} aria-hidden="true" /> Uitloggen
        </button>
      </div>
    </section>
  );
}
