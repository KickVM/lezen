"use client";
import Link from "next/link";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  ChevronDown,
  ChevronRight,
  Mail,
  Newspaper,
  Plus,
  RefreshCw,
  Rss,
  Search,
  Sparkles,
  Trash2,
} from "lucide-react";
import { api, send } from "@/lib/api";
import { itemDate } from "@/lib/format";
import {
  catalogGroups,
  groupSources,
  topicPreferences,
  type NewspaperLogin,
  type ReadingProfile,
  type ReadingSource,
  type SourceGroup,
  type SourcesOverview,
} from "@/lib/reading";
import { Dialog } from "./ui/dialog";

const errorText = (e: unknown) =>
  e instanceof Error ? e.message : "Dit is niet gelukt. Probeer opnieuw.";

/**
 * Instellingen: kranten, nieuwsbrieven uit de mailbox en interesses.
 * `refreshKey` verandert zodra een mailbox is toegevoegd, getest of verwijderd.
 */
export function ReadingSettings({ refreshKey = 0 }: { refreshKey?: number }) {
  const [data, setData] = useState<SourcesOverview | null>(null),
    [profile, setProfile] = useState<ReadingProfile | null>(null),
    [error, setError] = useState(""),
    [notice, setNotice] = useState(""),
    [busy, setBusy] = useState(""),
    [adding, setAdding] = useState(false);
  const load = useCallback(
    () =>
      Promise.all([
        api<SourcesOverview>("/reading/sources"),
        api<ReadingProfile>("/reading/profile"),
      ])
        .then(([sources, value]) => {
          setData(sources);
          setProfile(value);
        })
        .catch((e) => setError(errorText(e))),
    [],
  );
  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  /** Fetch new sources right away; a recent refresh (429) is fine to skip. */
  function fetchSoon() {
    api("/reading/refresh", send("POST"))
      .then(() => load())
      .catch(() => undefined);
  }

  async function run(key: string, work: () => Promise<unknown>, done?: string) {
    setBusy(key);
    setError("");
    setNotice("");
    try {
      await work();
      if (done) setNotice(done);
      await load();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy("");
    }
  }

  const add = (body: Record<string, unknown>, label: string) =>
    run(
      "add:" + label,
      async () => {
        await api("/reading/sources", send("POST", body));
        fetchSoon();
      },
      `${label} toegevoegd. De eerste artikelen worden opgehaald.`,
    );

  const update = (source: ReadingSource, changes: Partial<ReadingSource>) =>
    run("source:" + source.id, () =>
      api(
        `/reading/sources/${source.id}`,
        send("PATCH", { version: source.version, ...changes }),
      ),
    );

  const remove = (source: ReadingSource) => {
    if (
      !window.confirm(
        `${source.name} verwijderen? Artikelen die je bij Later lezen hebt bewaard, blijven staan.`,
      )
    )
      return;
    void run(
      "source:" + source.id,
      () =>
        api(`/reading/sources/${source.id}?version=${source.version}`, {
          method: "DELETE",
        }),
      `${source.name} verwijderd.`,
    );
  };

  const toggleGroup = (group: SourceGroup, on: boolean) =>
    run("group:" + group.name, async () => {
      for (const source of group.sources)
        if (source.enabled !== on)
          await api(
            `/reading/sources/${source.id}`,
            send("PATCH", { version: source.version, enabled: on }),
          );
    });
  const sections: [string, SourceGroup[]][] = data
    ? (() => {
        const grouped = groupSources(data.sources, data.catalog);
        return [
          ["Met abonnement", grouped.subscribed],
          ["Gratis", grouped.free],
          ["Nieuwsbrieven uit je mail", grouped.newsletters],
        ];
      })()
    : [];

  return (
    <>
      <section
        className="card settings-card reading-settings"
        aria-labelledby="reading-sources"
      >
        <h2 id="reading-sources">
          <Newspaper size={18} aria-hidden /> Kranten en nieuwsbrieven
        </h2>
        <p className="muted">
          Lees artikelen in Lezen. Gebruik bij betaalde kranten de login van je eigen
          abonnement. Lezen bewaart de login versleuteld. Open een bron en kies
          “Altijd tonen in Voor jou” voor een bron die je nooit wilt missen.
        </p>
        {error && (
          <p className="fin-error" role="alert">
            {error}
          </p>
        )}
        {notice && <p role="status">{notice}</p>}
        {!data && !error && <p role="status">Laden…</p>}
        {data && (
          <>
            {data.sources.length === 0 && (
              <p className="muted">
                Nog geen bronnen. Voeg hieronder je kranten toe.
              </p>
            )}
            {sections.map(([title, groups]) =>
              groups.length ? (
                <div key={title} className="reading-source-section">
                  <h3 className="appearance-heading">
                    {title} <span className="muted">({groups.length})</span>
                  </h3>
                  <ul className="reading-source-list">
                    {groups.map((group) => (
                      <SourceGroupRow
                        key={group.name + group.sources[0].kind}
                        group={group}
                        busy={busy}
                        logins={data.logins}
                        reload={load}
                        onToggleAll={(on) => void toggleGroup(group, on)}
                        onUpdate={(source, changes) =>
                          void update(source, changes)
                        }
                        onRemove={remove}
                      />
                    ))}
                  </ul>
                </div>
              ) : null,
            )}
            {data.sources.length > 0 && (
              <p className="reading-settings-actions">
                <button
                  className="desk-secondary"
                  disabled={busy === "refresh"}
                  onClick={() =>
                    void run("refresh", async () => {
                      const result = await api<{ articles: number }>(
                        "/reading/refresh",
                        send("POST"),
                      );
                      setNotice(
                        `${result.articles} nieuwe artikelen opgehaald.`,
                      );
                    })
                  }
                >
                  <RefreshCw size={15} aria-hidden /> Nu ophalen
                </button>
                <Link className="desk-secondary" href="/">
                  Naar Lezen
                </Link>
                <button
                  className="desk-secondary"
                  aria-expanded={adding}
                  aria-controls="reading-add"
                  onClick={() => setAdding((value) => !value)}
                >
                  <Plus size={15} aria-hidden />{" "}
                  {adding ? "Bron toevoegen sluiten" : "Bron toevoegen"}
                </button>
              </p>
            )}
            <div id="reading-add" hidden={data.sources.length > 0 && !adding}>
              <h3 className="appearance-heading">Kranten toevoegen</h3>
              <p className="muted">
                Je kranten en nieuwssites met een openbare feed. Bij je betaalde
                abonnementen staat “Abonnement” al aan. Per krant kun je ook
                losse secties kiezen, zoals Opinie of Economie.
              </p>
              <div className="reading-catalog">
                {catalogGroups(data.catalog).map(([publisher, items]) => (
                  <fieldset key={publisher} className="reading-catalog-group">
                    <legend>{publisher}</legend>
                    {items.map((item) => (
                      <div key={item.key} className="reading-catalog-item">
                        <span>
                          {item.name}
                          {item.section && (
                            <small className="muted"> · {item.section}</small>
                          )}
                          {item.subscribed && (
                            <small className="muted"> · abonnement</small>
                          )}
                        </span>
                        <button
                          className="desk-secondary"
                          disabled={item.added || busy === "add:" + item.name}
                          onClick={() =>
                            void add({ catalog_key: item.key }, item.name)
                          }
                        >
                          {item.added ? (
                            "Toegevoegd"
                          ) : (
                            <>
                              <Plus size={14} aria-hidden /> Toevoegen
                            </>
                          )}
                        </button>
                      </div>
                    ))}
                  </fieldset>
                ))}
              </div>
              <CustomFeed
                onAdd={(url, name) =>
                  add({ feed_url: url, name }, name || "Feed")
                }
              />
              <NewsletterForm
                accounts={data.accounts}
                busy={busy.startsWith("add:")}
                onAdd={(body) => add(body, String(body.name || "Nieuwsbrief"))}
              />
            </div>
          </>
        )}
      </section>
      {profile && <InterestSettings profile={profile} onSaved={setProfile} />}
    </>
  );
}

function SourceGroupRow({
  group,
  busy,
  logins,
  reload,
  onToggleAll,
  onUpdate,
  onRemove,
}: {
  group: SourceGroup;
  busy: string;
  logins: SourcesOverview["logins"];
  reload: () => Promise<void>;
  onToggleAll: (on: boolean) => void;
  onUpdate: (source: ReadingSource, changes: Partial<ReadingSource>) => void;
  onRemove: (source: ReadingSource) => void;
}) {
  const [open, setOpen] = useState(false);
  const panel = `reading-group-${group.sources[0].id}`;
  const newsletter = group.sources[0].kind === "newsletter";
  const publisher = group.sources.find((source) => source.login_publisher)?.login_publisher;
  const login = logins.publishers.find((item) => item.publisher === publisher);
  const many = group.sources.length > 1;
  const working = busy === "group:" + group.name;
  const meta = [
    group.lastSuccessAt
      ? `Opgehaald ${itemDate(group.lastSuccessAt)}`
      : "Nog niet opgehaald",
    group.enabled > 0 ? `${group.lastCount} artikelen laatst` : "",
  ].filter(Boolean);
  return (
    <li className="reading-group">
      <div className="reading-group-head">
        <button
          type="button"
          className="reading-group-toggle"
          aria-expanded={open}
          aria-controls={panel}
          onClick={() => setOpen((value) => !value)}
        >
          {open ? (
            <ChevronDown size={16} aria-hidden />
          ) : (
            <ChevronRight size={16} aria-hidden />
          )}
          <span className="reading-group-title">
            <strong>
              {newsletter ? (
                <Mail size={14} aria-hidden />
              ) : (
                <Rss size={14} aria-hidden />
              )}{" "}
              {group.name}
            </strong>
            <small className="muted">
              {many
                ? `${group.enabled} van ${group.sources.length} secties aan · `
                : group.enabled === 0
                  ? "Uit · "
                  : ""}
              {meta.join(" · ")}
            </small>
          </span>
        </button>
        {group.subscribed && <span className="status-pill positive">Abonnement</span>}
        {group.alwaysShown > 0 && <span className="status-pill neutral">Altijd tonen</span>}
        {!newsletter && (
          <span className={`status-pill reading-login-status ${login?.state === "ok" ? "positive" : ""}`}>
            {login?.status_text ?? "Niet nodig (gratis)"}
          </span>
        )}
        {group.errors > 0 && <span className="status-pill negative">Fout</span>}
        <label className="reading-check">
          <input
            type="checkbox"
            checked={group.enabled > 0}
            disabled={working}
            onChange={(e) => onToggleAll(e.target.checked)}
            aria-label={`${group.name} aan of uit`}
          />
          Aan
        </label>
      </div>
      {open && (
        <div id={panel}>
          {login && <LoginControls login={login} available={logins.configured} reload={reload} />}
          <ul className="reading-group-sections">
          {group.sources.map((source) => (
            <SourceRow
              key={source.id}
              source={source}
              busy={busy === "source:" + source.id || working}
              onUpdate={(changes) => onUpdate(source, changes)}
              onRemove={() => onRemove(source)}
            />
          ))}
          </ul>
        </div>
      )}
    </li>
  );
}

function LoginControls({
  login,
  available,
  reload,
}: {
  login: NewspaperLogin;
  available: boolean;
  reload: () => Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const path = `/reading/logins/${login.publisher}`;

  async function mutate(action: string, options: RequestInit) {
    setBusy(action);
    setError("");
    try {
      await api(path + (action === "test" ? "/test" : action === "remove" ? `?version=${login.version}` : ""), options);
      setEditing(false);
      await reload();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy("");
    }
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    void mutate("save", send("PUT", {
      email: fields.get("email"),
      password: fields.get("password"),
      version: login.version,
    }));
  }

  return (
    <div className="reading-login-controls">
      {login.note && <p className="muted reading-login-note">{login.note}</p>}
      {login.publisher === "dpg" && !login.browser_only && (
        <p className="muted">Eén DPG-login voor de Volkskrant en AD.</p>
      )}
      {login.configured && (
        <p role="status">
          {login.browser_only
            ? "Er staat nog een eerder opgeslagen login. Lezen gebruikt hem niet meer; je kunt hem verwijderen."
            : login.state === "new"
              ? "Ingesteld"
              : `Ingesteld · ${login.status_text}`}
        </p>
      )}
      {login.error && !login.browser_only && <p className="fin-error">{login.error}</p>}
      {!available && !login.browser_only && (
        <p className="muted">De beveiligde opslag is nog niet ingesteld op de server.</p>
      )}
      {login.browser_only ? (
        login.configured && (
          <div className="reading-actions">
            <button type="button" className="desk-secondary is-danger" disabled={!!busy}
              onClick={() => {
                if (window.confirm(`Login voor ${login.name} verwijderen?`))
                  void mutate("remove", { method: "DELETE" });
              }}>
              Login verwijderen
            </button>
          </div>
        )
      ) : (
        <div className="reading-actions">
          <button type="button" className="desk-secondary" disabled={!available || !!busy}
            onClick={() => { setError(""); setEditing(true); }}>
            {login.configured ? "Login wijzigen" : "Login instellen"}
          </button>
          {login.configured && (
            <>
              <button type="button" className="desk-secondary" disabled={!available || !!busy}
                onClick={() => void mutate("test", send("POST"))}>
                {busy === "test" ? "Inloggen testen…" : "Inloggen testen"}
              </button>
              <button type="button" className="desk-secondary is-danger" disabled={!!busy}
                onClick={() => {
                  if (window.confirm(`Login voor ${login.name} verwijderen?`))
                    void mutate("remove", { method: "DELETE" });
                }}>
                Login verwijderen
              </button>
            </>
          )}
        </div>
      )}
      {!editing && error && <p className="fin-error" role="alert">{error}</p>}
      {editing && (
        <Dialog title={`Login voor ${login.name}`} close={() => setEditing(false)} busy={!!busy}>
          <form className="reading-login-form" onSubmit={save}>
            <label>
              E-mailadres <span aria-hidden="true">*</span>
              <input type="email" name="email" autoComplete="section-krant username" required maxLength={254} />
            </label>
            <label>
              Wachtwoord <span aria-hidden="true">*</span>
              <input type="password" name="password" autoComplete="section-krant current-password" required maxLength={500} />
            </label>
            {error && <p className="fin-error" role="alert">{error}</p>}
            <button className="desk-primary" disabled={!!busy}>
              {busy ? "Opslaan…" : "Login opslaan"}
            </button>
          </form>
        </Dialog>
      )}
    </div>
  );
}

function SourceRow({
  source,
  busy,
  onUpdate,
  onRemove,
}: {
  source: ReadingSource;
  busy: boolean;
  onUpdate: (changes: Partial<ReadingSource>) => void;
  onRemove: () => void;
}) {
  const [section, setSection] = useState(source.section);
  const id = `reading-source-${source.id}`;
  return (
    <li className="reading-source-row">
      <div>
        <strong id={id}>{source.name}</strong>
        <p className="muted">
          {source.kind === "newsletter"
            ? `Nieuwsbrief van ${source.sender} in ${source.account_email ?? "je mailbox"}`
            : source.kind === "teletext"
              ? "Koppen van NOS Teletekst (pagina 101)"
              : source.feed_url}
          {source.last_success_at &&
            ` · Opgehaald ${itemDate(source.last_success_at)}`}
        </p>
        {source.last_error && <p className="fin-error">{source.last_error}</p>}
      </div>
      <div
        className="reading-source-controls"
        role="group"
        aria-labelledby={id}
      >
        <label className="reading-check">
          <input
            type="checkbox"
            checked={source.enabled}
            disabled={busy}
            onChange={(e) => onUpdate({ enabled: e.target.checked })}
          />
          Aan
        </label>
        <label className="reading-check">
          <input
            type="checkbox"
            checked={source.subscribed}
            disabled={busy}
            onChange={(e) => onUpdate({ subscribed: e.target.checked })}
          />
          Abonnement
        </label>
        <label className="reading-check reading-always">
          <input
            type="checkbox"
            role="switch"
            checked={source.always_show}
            disabled={busy || !source.enabled}
            onChange={(e) => onUpdate({ always_show: e.target.checked })}
            aria-describedby={`${id}-always`}
          />
          Altijd tonen in Voor jou
        </label>
        <span id={`${id}-always`} className="sr-only">
          Nieuwe artikelen van deze bron blijven tot 7 dagen bovenaan Voor jou, tot je ze leest.
        </span>
        <label className="reading-section-input">
          <span>Sectie</span>
          <input
            value={section}
            maxLength={80}
            placeholder="Uit de feed"
            disabled={busy}
            onChange={(e) => setSection(e.target.value)}
            onBlur={() =>
              section.trim() !== source.section &&
              onUpdate({ section: section.trim() })
            }
            onKeyDown={(e) => {
              if (e.key === "Enter") (e.target as HTMLInputElement).blur();
            }}
          />
        </label>
        <button
          className="desk-secondary is-danger"
          disabled={busy}
          onClick={onRemove}
          aria-label={`${source.name} verwijderen`}
        >
          <Trash2 size={15} aria-hidden />
        </button>
      </div>
    </li>
  );
}

function CustomFeed({
  onAdd,
}: {
  onAdd: (url: string, name: string) => Promise<unknown>;
}) {
  const [url, setUrl] = useState(""),
    [found, setFound] = useState<{ url: string; title: string }[] | null>(null),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  async function discover(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setFound(null);
    try {
      const result = await api<{ feeds: { url: string; title: string }[] }>(
        "/reading/discover",
        send("POST", { url: url.trim() }),
      );
      setFound(result.feeds);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <form className="reading-form" onSubmit={discover}>
      <h3 className="appearance-heading">Eigen feed of site toevoegen</h3>
      <p className="muted">
        Plak het adres van een RSS- of Atom-feed, of van de website zelf: Lezen
        zoekt dan de feed die de site aankondigt.
      </p>
      <div className="reading-form-row">
        <label>
          <span>
            Adres <span aria-hidden="true">*</span>
          </span>
          <input
            type="url"
            required
            value={url}
            placeholder="https://www.voorbeeldkrant.nl"
            onChange={(e) => setUrl(e.target.value)}
          />
        </label>
        <button className="desk-secondary" disabled={busy || !url.trim()}>
          <Search size={15} aria-hidden /> {busy ? "Zoeken…" : "Feed zoeken"}
        </button>
      </div>
      {error && (
        <p className="fin-error" role="alert">
          {error}
        </p>
      )}
      {found && (
        <ul className="reading-found">
          {found.map((feed) => (
            <li key={feed.url}>
              <span>
                <strong>{feed.title || "Feed"}</strong>
                <small className="muted">{feed.url}</small>
              </span>
              <button
                type="button"
                className="desk-primary"
                onClick={() =>
                  void onAdd(feed.url, feed.title).then(() => {
                    setFound(null);
                    setUrl("");
                  })
                }
              >
                <Plus size={14} aria-hidden /> Toevoegen
              </button>
            </li>
          ))}
        </ul>
      )}
    </form>
  );
}

function NewsletterForm({
  accounts,
  busy,
  onAdd,
}: {
  accounts: SourcesOverview["accounts"];
  busy: boolean;
  onAdd: (body: Record<string, unknown>) => Promise<unknown>;
}) {
  const [account, setAccount] = useState(accounts[0]?.id ?? ""),
    [sender, setSender] = useState(""),
    [name, setName] = useState(""),
    [domain, setDomain] = useState(""),
    [subscribed, setSubscribed] = useState(true);
  const selected = accounts.some((a) => a.id === account) ? account : (accounts[0]?.id ?? "");
  if (!accounts.length)
    return (
      <div className="reading-form">
        <h3 className="appearance-heading">Nieuwsbrieven uit je mail</h3>
        <p className="muted">
          Koppel eerst een mailbox in{" "}
          <a href="#mailboxen">Mailboxen voor nieuwsbrieven</a> hieronder. Lezen
          leest alleen; er wordt niets gemarkeerd of verplaatst.
        </p>
      </div>
    );
  async function submit(event: FormEvent) {
    event.preventDefault();
    await onAdd({
      kind: "newsletter",
      mail_account_id: selected,
      sender: sender.trim(),
      name: name.trim(),
      link_domain: domain.trim(),
      subscribed,
    });
    setSender("");
    setName("");
    setDomain("");
  }
  return (
    <form className="reading-form" onSubmit={submit}>
      <h3 className="appearance-heading">Nieuwsbrieven uit je mail</h3>
      <p className="muted">
        Krijg je de ochtendbrief van je krant per mail? Geef de afzender op;
        Lezen haalt de artikellinks uit de nieuwsbrief. Alleen links naar de site
        van de krant tellen mee, en Lezen volgt geen kliklinks.
      </p>
      <div className="reading-form-grid">
        <label>
          <span>Mailbox</span>
          <select value={selected} onChange={(e) => setAccount(e.target.value)}>
            {accounts.map((a) => (
              <option key={a.id} value={a.id}>
                {a.email}
              </option>
            ))}
          </select>
        </label>
        <label>
          <span>
            Afzender of @domein <span aria-hidden="true">*</span>
          </span>
          <input
            required
            value={sender}
            placeholder="@nieuwsbrief.voorbeeldkrant.nl"
            onChange={(e) => setSender(e.target.value)}
          />
        </label>
        <label>
          <span>Naam</span>
          <input
            value={name}
            maxLength={120}
            placeholder="Ochtendbrief"
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        <label>
          <span>Site van de artikelen</span>
          <input
            value={domain}
            maxLength={253}
            placeholder="Automatisch uit de afzender"
            onChange={(e) => setDomain(e.target.value)}
          />
        </label>
      </div>
      <label className="reading-check">
        <input
          type="checkbox"
          checked={subscribed}
          onChange={(e) => setSubscribed(e.target.checked)}
        />
        Ik heb een abonnement op deze krant
      </label>
      <p>
        <button className="desk-primary" disabled={busy || !sender.trim()}>
          <Plus size={15} aria-hidden /> Nieuwsbrief toevoegen
        </button>
      </p>
    </form>
  );
}

function InterestSettings({
  profile,
  onSaved,
}: {
  profile: ReadingProfile;
  onSaved: (profile: ReadingProfile) => void;
}) {
  const [topic, setTopic] = useState("");
  const [direction, setDirection] = useState<"interests" | "muted">("interests");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const preferences = topicPreferences(profile);
  const stories = profile.learned.filter((item) => item.kind === "story");

  async function update(work: () => Promise<ReadingProfile>) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const updated = await work();
      onSaved(updated);
      return updated;
    } catch (e) {
      setError(errorText(e));
      return undefined;
    } finally {
      setBusy(false);
    }
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    const label = topic.trim().replace(/\s+/g, " ");
    if (!label) return;
    if (profile[direction].length >= 40) {
      setError("Je kunt maximaal 40 onderwerpen per keuze toevoegen.");
      return;
    }
    const updated = await update(() => api<ReadingProfile>(
      "/reading/profile",
      send("PUT", {
        version: profile.version,
        interests: profile.interests,
        muted: profile.muted,
        [direction]: [...profile[direction], label],
      }),
    ));
    if (!updated) return;
    if (!updated[direction].some((term) =>
      term.localeCompare(label, "nl-NL", { sensitivity: "base" }) === 0
    )) {
      // De server weigert alleen namen van kranten en eigen bronnen als onderwerp.
      setError(`"${label}" is de naam van een krant of bron en telt niet als onderwerp. Kies een onderwerp, bijvoorbeeld klimaat of Gaza.`);
      return;
    }
    setTopic("");
    setNotice("Onderwerp opgeslagen.");
  }

  function forget(target: { topic: string } | { key: string }) {
    return update(() => api<ReadingProfile>(
      "/reading/profile/forget", send("POST", { version: profile.version, ...target }),
    ));
  }

  return (
    <section className="card settings-card reading-settings" aria-labelledby="reading-interests">
      <h2 id="reading-interests"><Sparkles size={18} aria-hidden /> Onderwerpen voor Voor jou</h2>
      <form className="reading-form" onSubmit={(event) => void save(event)}>
        <div className="reading-form-grid">
          <label>
            <span>Onderwerp</span>
            <input value={topic} maxLength={60} placeholder="Bijvoorbeeld klimaat"
              onChange={(event) => setTopic(event.target.value)} />
          </label>
          <label>
            <span>Voorkeur</span>
            <select value={direction} onChange={(event) =>
              setDirection(event.target.value === "muted" ? "muted" : "interests")
            }>
              <option value="interests">Meer</option>
              <option value="muted">Liever niet tonen</option>
            </select>
          </label>
        </div>
        <p><button className="desk-primary" disabled={busy || !topic.trim()}>Toevoegen</button></p>
      </form>
      {error && <p className="fin-error" role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {preferences.length > 0 && (
        <ul className="reading-learned">
          {preferences.map((item) => (
            <li key={item.label}>
              <span className="reading-preference">
                <strong>{item.label}</strong>
                {item.more && <span className="status-pill positive">Meer</span>}
                {item.less && <span className="status-pill neutral">Minder</span>}
                {item.muted && <span className="status-pill neutral">Verborgen</span>}
              </span>
              <button className="desk-secondary" disabled={busy}
                aria-label={`Wis onderwerp ${item.label}`}
                onClick={() => void forget({ topic: item.label })}>
                Wissen
              </button>
            </li>
          ))}
        </ul>
      )}
      {stories.length > 0 && (
        <>
          <h3 className="appearance-heading">Afgezwakte verhalen</h3>
          <ul className="reading-learned">
            {stories.map((item) => (
              <li key={item.key}>
                <span className="reading-preference">{item.label}</span>
                <button className="desk-secondary" disabled={busy}
                  aria-label={`Wis voorkeur voor ${item.label}`}
                  onClick={() => void forget({ key: item.key })}>
                  Wissen
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
