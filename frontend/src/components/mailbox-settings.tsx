"use client";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Mail, Plus, RefreshCw, Trash2 } from "lucide-react";
import { api, send } from "@/lib/api";
import { itemDate } from "@/lib/format";

export type MailAccount = {
  id: string;
  name: string;
  email: string;
  provider: string;
  imap_host: string;
  imap_port: number;
  username: string;
  folder: string;
  use_ssl: boolean;
  status: string;
  last_error: string | null;
  last_checked_at: string | null;
};

const errorText = (e: unknown) => (e instanceof Error ? e.message : "Dit is niet gelukt. Probeer opnieuw.");

const STATUS: Record<string, [string, string]> = {
  ok: ["Verbonden", "positive"],
  failed: ["Verbinding mislukt", "negative"],
  new: ["Nog niet getest", "neutral"],
};

/**
 * Instellingen: read-only IMAP-mailboxen voor nieuwsbrieven.
 * `onChange` wordt aangeroepen na toevoegen, testen of verwijderen.
 */
export function MailboxSettings({ onChange }: { onChange?: () => void }) {
  const [accounts, setAccounts] = useState<MailAccount[] | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState("");
  const [adding, setAdding] = useState(false);

  const load = useCallback(
    () =>
      api<{ accounts: MailAccount[] }>("/mail/accounts")
        .then((value) => setAccounts(value.accounts))
        .catch((e) => setError(errorText(e))),
    [],
  );
  useEffect(() => {
    void load();
  }, [load]);

  async function run(key: string, work: () => Promise<unknown>, done?: string) {
    setBusy(key);
    setError("");
    setNotice("");
    try {
      await work();
      if (done) setNotice(done);
    } catch (e) {
      setError(errorText(e));
    } finally {
      await load();
      onChange?.();
      setBusy("");
    }
  }

  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const f = new FormData(form);
    const email = String(f.get("email") ?? "").trim();
    const body = {
      name: String(f.get("name") ?? "").trim() || email,
      email,
      imap_host: String(f.get("imap_host") ?? "").trim(),
      imap_port: Number(f.get("imap_port") || 993),
      username: String(f.get("username") ?? "").trim() || email,
      password: String(f.get("password") ?? ""),
      folder: String(f.get("folder") ?? "").trim() || "INBOX",
      use_ssl: f.get("use_ssl") === "on",
    };
    await run(
      "add",
      async () => {
        await api<MailAccount>("/mail/accounts", send("POST", body));
        form.reset();
        setAdding(false);
      },
      "Mailbox toegevoegd.",
    );
  }

  const test = (account: MailAccount) =>
    run("test:" + account.id, () => api<MailAccount>(`/mail/accounts/${account.id}/test`, send("POST")), "Verbinding getest.");

  const remove = (account: MailAccount) => {
    if (
      !window.confirm(
        `Mailbox ${account.email} verwijderen? Bronnen die deze mailbox gebruiken, worden ook verwijderd. Je mails zelf blijven ongewijzigd.`,
      )
    )
      return;
    void run("remove:" + account.id, () => api(`/mail/accounts/${account.id}`, { method: "DELETE" }), "Mailbox verwijderd.");
  };

  return (
    <section id="mailboxen" className="card settings-card reading-settings" aria-labelledby="mailboxen-titel">
      <h2 id="mailboxen-titel">
        <Mail size={18} aria-hidden="true" /> Mailboxen voor nieuwsbrieven
      </h2>
      <p className="muted">
        Lezen koppelt een mailbox alleen om te lezen (IMAP): er wordt niets gemarkeerd, verplaatst of verwijderd. Het
        wachtwoord wordt versleuteld bewaard en komt nooit meer terug in het scherm. Gebruik waar mogelijk een
        app-wachtwoord.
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
      {!accounts && !error && <p role="status">Laden…</p>}
      {accounts && accounts.length === 0 && <p className="muted">Nog geen mailbox gekoppeld.</p>}
      {accounts && accounts.length > 0 && (
        <ul className="mailbox-list">
          {accounts.map((account) => {
            const [label, tone] = STATUS[account.status] ?? [account.status, "neutral"];
            return (
              <li key={account.id}>
                <div>
                  <strong>{account.name}</strong>
                  <small className="muted">
                    {account.email} · {account.imap_host}:{account.imap_port} · map {account.folder}
                    {account.last_checked_at && ` · getest ${itemDate(account.last_checked_at)}`}
                  </small>
                  {account.last_error && <small className="fin-error">{account.last_error}</small>}
                </div>
                <div className="mailbox-actions">
                  <span className={`status-pill ${tone}`}>{label}</span>
                  <button
                    type="button"
                    className="desk-secondary"
                    disabled={busy !== ""}
                    onClick={() => void test(account)}
                  >
                    <RefreshCw size={15} aria-hidden="true" className={busy === "test:" + account.id ? "spin" : ""} />{" "}
                    {busy === "test:" + account.id ? "Testen…" : "Verbinding testen"}
                  </button>
                  <button
                    type="button"
                    className="desk-secondary is-danger"
                    disabled={busy !== ""}
                    aria-label={`Mailbox ${account.email} verwijderen`}
                    onClick={() => remove(account)}
                  >
                    <Trash2 size={15} aria-hidden="true" />
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
      <div>
        <button
          type="button"
          className="desk-secondary"
          aria-expanded={adding}
          aria-controls="mailbox-toevoegen"
          onClick={() => setAdding((value) => !value)}
        >
          <Plus size={15} aria-hidden="true" /> {adding ? "Formulier sluiten" : "Mailbox toevoegen"}
        </button>
      </div>
      {adding && (
        <form id="mailbox-toevoegen" className="form-grid" onSubmit={add}>
          <label>
            Naam
            <input name="name" maxLength={120} placeholder="Mijn nieuwsbrieven" />
          </label>
          <label>
            E-mailadres <span aria-hidden="true">*</span>
            <input type="email" name="email" required maxLength={254} placeholder="naam@voorbeeld.nl" autoComplete="off" />
          </label>
          <label>
            IMAP-server <span aria-hidden="true">*</span>
            <input name="imap_host" required minLength={3} maxLength={253} placeholder="imap.voorbeeld.nl" autoComplete="off" />
          </label>
          <label>
            Poort
            <input type="number" name="imap_port" min={1} max={65535} defaultValue={993} />
          </label>
          <label>
            Gebruikersnaam
            <input name="username" maxLength={254} placeholder="Zelfde als e-mailadres" autoComplete="off" />
          </label>
          <label>
            Wachtwoord <span aria-hidden="true">*</span>
            <input type="password" name="password" required maxLength={500} autoComplete="new-password" />
          </label>
          <label>
            Map
            <input name="folder" maxLength={120} defaultValue="INBOX" />
          </label>
          <label className="form-check">
            <input type="checkbox" name="use_ssl" defaultChecked /> Beveiligde verbinding (SSL)
          </label>
          <div className="form-actions">
            <button className="desk-primary" disabled={busy === "add"}>
              {busy === "add" ? "Toevoegen…" : "Mailbox toevoegen"}
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
