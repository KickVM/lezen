"use client";
import { useCallback, useEffect, useState } from "react";
import { LogOut } from "lucide-react";
import { api, send } from "@/lib/api";
import { itemDate } from "@/lib/format";
import { ago } from "@/lib/reading";
import { otherSessions, sessionMethod, sessionName, type DeviceSession } from "@/lib/sessions";

const errorText = (e: unknown) => (e instanceof Error ? e.message : "Dit is niet gelukt. Probeer opnieuw.");

/** Instellingen › Account: waar je bent ingelogd, met afmelden per apparaat of overal anders. */
export function DeviceSessions() {
  const [items, setItems] = useState<DeviceSession[] | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState("");

  const load = useCallback(async () => {
    try {
      setItems((await api<{ items: DeviceSession[] }>("/auth/sessions")).items);
    } catch (e) {
      setError(errorText(e));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function end(session: DeviceSession) {
    setBusy(session.id);
    setError("");
    setNotice("");
    try {
      await api(`/auth/sessions/${session.id}`, send("DELETE"));
      setNotice(`${sessionName(session)} is uitgelogd.`);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy("");
      void load();
    }
  }

  async function endOthers() {
    setBusy("others");
    setError("");
    setNotice("");
    try {
      const { ended } = await api<{ ended: number }>("/auth/sessions/end-others", send("POST"));
      setNotice(ended === 1 ? "1 ander apparaat is uitgelogd." : `${ended} andere apparaten zijn uitgelogd.`);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy("");
      void load();
    }
  }

  const others = items ? otherSessions(items) : 0;
  return (
    <>
      <h3 className="appearance-heading" id="apparaten-titel">
        Ingelogde apparaten
      </h3>
      <p className="muted">
        Hier ben je ingelogd. Herken je een apparaat niet, log het dan uit en wijzig je wachtwoord.
        Widgetcodes staan hier los van.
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
      {!items && !error && <p role="status">Laden…</p>}
      {items && items.length > 0 && (
        <ul className="mailbox-list device-list" aria-labelledby="apparaten-titel">
          {items.map((session) => (
            <li key={session.id}>
              <div>
                <strong>
                  {sessionName(session)}
                  {session.current && session.device && <span className="device-current"> · dit apparaat</span>}
                </strong>
                <small className="muted">
                  Ingelogd {itemDate(session.created_at)}
                  {sessionMethod(session.method) && ` ${sessionMethod(session.method)}`}
                  {session.last_seen_at && !session.current && ` · actief ${ago(session.last_seen_at)}`}
                </small>
              </div>
              {!session.current && (
                <div className="mailbox-actions">
                  <button
                    type="button"
                    className="desk-secondary is-danger"
                    disabled={busy !== ""}
                    aria-label={`${sessionName(session)} uitloggen`}
                    onClick={() => void end(session)}
                  >
                    <LogOut size={15} aria-hidden="true" /> {busy === session.id ? "Uitloggen…" : "Uitloggen"}
                  </button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {others > 0 && (
        <div className="form-actions">
          <button type="button" className="desk-secondary" disabled={busy !== ""} onClick={() => void endOthers()}>
            <LogOut size={15} aria-hidden="true" /> {busy === "others" ? "Uitloggen…" : "Overal anders uitloggen"}
          </button>
        </div>
      )}
    </>
  );
}
