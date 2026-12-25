"use client";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Copy, LayoutGrid, Plus, Trash2 } from "lucide-react";
import { api, send } from "@/lib/api";
import { itemDate } from "@/lib/format";
import { WIDGET_PHOTO_SCRIPT_PATH, WIDGET_SCRIPT_PATH, fillWidgetScript } from "@/lib/widget";

type WidgetToken = { id: string; name: string; created_at: string; last_used_at: string | null };
type TokenList = { tokens: WidgetToken[]; max_tokens: number };
type Created = { token: string; item: WidgetToken };

const errorText = (e: unknown) => (e instanceof Error ? e.message : "Dit is niet gelukt. Probeer opnieuw.");

/** Kopieert tekst; valt terug op selecteren en kopiëren als de klembordtoegang ontbreekt. */
async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.append(area);
    area.select();
    let copied = false;
    try {
      copied = document.execCommand("copy");
    } catch {
      copied = false;
    }
    area.remove();
    return copied;
  }
}

/** Instellingen: widgetcodes voor de Scriptable-widget op het beginscherm van de iPhone. */
export function WidgetSettings() {
  const [list, setList] = useState<TokenList | null>(null);
  const [scripts, setScripts] = useState({ photos: "", list: "" });
  const [style, setStyle] = useState<"photos" | "list">("photos");
  const [created, setCreated] = useState<Created | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState("");

  const load = useCallback(async () => {
    try {
      setList(await api<TokenList>("/widget/tokens"));
    } catch (e) {
      setError(errorText(e));
    }
  }, []);

  useEffect(() => {
    void load();
    // De scripts vooraf laden: iOS staat kopiëren alleen direct na een tik toe.
    const fetchScript = (path: string) =>
      fetch(path, { cache: "no-store" })
        .then((response) => (response.ok ? response.text() : Promise.reject(new Error())))
        .then((source) => fillWidgetScript(source, window.location.origin))
        .catch(() => "");
    void Promise.all([fetchScript(WIDGET_PHOTO_SCRIPT_PATH), fetchScript(WIDGET_SCRIPT_PATH)]).then(
      ([photos, list]) => setScripts({ photos, list }),
    );
  }, [load]);

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const name = String(new FormData(event.currentTarget).get("name") ?? "").trim() || "iPhone";
    setBusy("create");
    setError("");
    setNotice("");
    try {
      const result = await api<Created>("/widget/tokens", send("POST", { name }));
      setCreated(result);
      await load();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy("");
    }
  }

  async function revoke(token: WidgetToken) {
    if (!window.confirm(`Widgetcode "${token.name}" intrekken? De widget toont daarna geen artikelen meer.`)) return;
    setBusy("revoke:" + token.id);
    setError("");
    setNotice("");
    try {
      await api(`/widget/tokens/${token.id}`, { method: "DELETE" });
      if (created?.item.id === token.id) setCreated(null);
      setNotice("Widgetcode ingetrokken.");
      await load();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy("");
    }
  }

  async function copy(text: string, done: string) {
    setError("");
    setNotice("");
    if (await copyText(text)) setNotice(done);
    else setError("Kopiëren lukte niet. Selecteer de tekst en kopieer die zelf.");
  }

  const full = list ? list.tokens.length >= list.max_tokens : false;
  const script = scripts[style];

  return (
    <section id="widget" className="card settings-card widget-settings" aria-labelledby="widget-titel">
      <h2 id="widget-titel">
        <LayoutGrid size={18} aria-hidden="true" /> Widget op beginscherm
      </h2>
      <p className="muted">
        Zie de belangrijkste artikelen uit Voor jou op het beginscherm van je iPhone, via de gratis app Scriptable.
        De widget gebruikt een eigen widgetcode die alleen deze lijst kan lezen: niets wijzigen, geen andere
        gegevens. Je kunt de code hier altijd intrekken.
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

      {created && (
        <div className="widget-token-new">
          <label>
            Nieuwe widgetcode voor {created.item.name}
            <input
              readOnly
              value={created.token}
              spellCheck={false}
              autoCapitalize="none"
              autoComplete="off"
              onFocus={(event) => event.currentTarget.select()}
            />
          </label>
          <small className="muted">Je ziet deze code maar één keer. Bewaar hem nergens anders dan in Scriptable.</small>
          <div className="form-actions">
            <button type="button" className="desk-primary" onClick={() => void copy(created.token, "Widgetcode gekopieerd.")}>
              <Copy size={15} aria-hidden="true" /> Code kopiëren
            </button>
            <button type="button" className="desk-secondary" onClick={() => setCreated(null)}>
              Klaar
            </button>
          </div>
        </div>
      )}

      <h3 className="appearance-heading">Zo zet je de widget op je beginscherm</h3>
      <ol className="widget-steps">
        <li>Installeer de gratis app <strong>Scriptable</strong> uit de App Store.</li>
        <li>
          Kies hieronder een stijl en tik op <strong>Script kopiëren</strong>. Open Scriptable, tik op <strong>+</strong>, plak het script
          en noem het <em>Lezen</em>.
        </li>
        <li>
          Maak hieronder een widgetcode en kopieer die. Tik in Scriptable op het script en plak de code als erom wordt
          gevraagd.
        </li>
        <li>
          Houd een lege plek op het beginscherm ingedrukt, tik op <strong>Wijzig</strong> › <strong>Voeg widget toe</strong>{" "}
          (of op <strong>+</strong>), kies Scriptable en een formaat (met foto&apos;s: middel of groot, 2 artikelen; tekstlijst: klein 2, middel 4, groot 6
          artikelen).
        </li>
        <li>
          Houd de widget ingedrukt, tik op <strong>Wijzig widget</strong> en kies bij Script <em>Lezen</em>.
        </li>
      </ol>
      <p className="muted">
        Lezen is alleen via Tailscale bereikbaar: laat Tailscale op de iPhone aan staan (bijvoorbeeld met VPN op
        aanvraag). iOS bepaalt zelf wanneer de widget ververst, meestal ongeveer elk kwartier. Tik op een artikel
        om het in Lezen te openen.
      </p>
      <fieldset className="widget-style">
        <legend>Stijl van de widget</legend>
        <label>
          <input type="radio" name="widget-style" checked={style === "photos"} onChange={() => setStyle("photos")} />{" "}
          Foto&apos;s: de twee bovenste artikelen als fotokaarten
        </label>
        <label>
          <input type="radio" name="widget-style" checked={style === "list"} onChange={() => setStyle("list")} />{" "}
          Tekstlijst: meer artikelen zonder foto
        </label>
      </fieldset>
      <div className="form-actions">
        <button
          type="button"
          className="desk-secondary"
          disabled={!script}
          onClick={() => void copy(script, "Script gekopieerd. Plak het in Scriptable.")}
        >
          <Copy size={15} aria-hidden="true" /> Script kopiëren
        </button>
      </div>
      {script && (
        <details className="widget-script">
          <summary>Script tonen</summary>
          <textarea readOnly value={script} rows={8} spellCheck={false} aria-label="Script voor Scriptable" />
        </details>
      )}

      <h3 className="appearance-heading">Widgetcodes</h3>
      {!list && !error && <p role="status">Laden…</p>}
      {list && list.tokens.length === 0 && <p className="muted">Nog geen widgetcode gemaakt.</p>}
      {list && list.tokens.length > 0 && (
        <ul className="mailbox-list">
          {list.tokens.map((token) => (
            <li key={token.id}>
              <div>
                <strong>{token.name}</strong>
                <small className="muted">
                  Gemaakt {itemDate(token.created_at)} ·{" "}
                  {token.last_used_at ? `laatst gebruikt ${itemDate(token.last_used_at)}` : "nog niet gebruikt"}
                </small>
              </div>
              <div className="mailbox-actions">
                <button
                  type="button"
                  className="desk-secondary is-danger"
                  disabled={busy !== ""}
                  onClick={() => void revoke(token)}
                >
                  <Trash2 size={15} aria-hidden="true" /> {busy === "revoke:" + token.id ? "Intrekken…" : "Intrekken"}
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {list && !full && (
        <form className="widget-token-form" onSubmit={create}>
          <label>
            Naam van het toestel
            <input name="name" maxLength={60} defaultValue="iPhone" autoComplete="off" />
          </label>
          <div className="form-actions">
            <button className="desk-primary" disabled={busy === "create"}>
              <Plus size={15} aria-hidden="true" /> {busy === "create" ? "Maken…" : "Widgetcode maken"}
            </button>
          </div>
        </form>
      )}
      {list && full && <p className="muted">Je hebt het maximum van {list.max_tokens} widgetcodes. Trek er eerst een in.</p>}
    </section>
  );
}
