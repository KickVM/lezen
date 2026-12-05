"use client";
import Link from "next/link";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import {
  ArrowLeft,
  BookmarkCheck,
  BookmarkPlus,
  Check,
  Clock,
  ExternalLink,
  MoreHorizontal,
  Newspaper,
  RefreshCw,
  Search,
  Sparkles,
  ThumbsDown,
  Tv,
  Undo2,
  X,
} from "lucide-react";
import { api, send } from "@/lib/api";
import { useListState, useScrollMemory } from "@/lib/use-list-state";
import {
  READING_VIEWS,
  ago,
  appLabel,
  applyAction,
  choiceSections,
  isReadingView,
  isReduced,
  isScrollable,
  otherSourceCount,
  preferredTarget,
  reachedArticleEnd,
  resolveChoice,
  shouldAutoMarkRead,
  SHORT_READ_MS,
  shortTime,
  sourceChoices,
  storyLinks,
  staysInView,
  type ArticleBlock,
  type CatalogItem,
  type LessChoice,
  type LessUndo,
  type ReadingArticle,
  type ReadingSource,
  type ReadingView,
  type ScrollMetrics,
  type SourcesOverview,
  type Story,
  type StoryAction,
  type StoryPage,
} from "@/lib/reading";
import { PageHeader } from "./ui/page-header";
import { EmptyState } from "./ui/empty-state";
import { Dialog } from "./ui/dialog";
import { TeletextView } from "./teletext-view";
import { HEADER_SLOT_ID } from "@/lib/navigation";

const PAGE = 30;
const errorText = (e: unknown) =>
  e instanceof Error ? e.message : "Dit is niet gelukt. Probeer opnieuw.";
const viewIcons: Record<ReadingView, typeof Sparkles> = {
  foryou: Sparkles,
  teletext: Tv,
  latest: Clock,
  sources: Newspaper,
  saved: BookmarkPlus,
  read: Check,
};
const emptyText: Record<ReadingView, string> = {
  foryou: "Je bent bij. Nieuwe artikelen verschijnen hier vanzelf.",
  teletext: "Er zijn nu geen belangrijke koppen. Kies Nu verversen of kom later terug.",
  latest: "Nog geen artikelen opgehaald. Kies Nu verversen.",
  sources: "Geen artikelen van deze bron in de afgelopen dertig dagen.",
  saved: "Bewaar artikelen met Later lezen; ze blijven hier staan.",
  read: "Artikelen die je als gelezen markeert, vind je hier terug.",
};

function articlesAddress(view: ReadingView, query: string, sourceIds: string[], offset: number) {
  const params = new URLSearchParams({ view, offset: String(offset) });
  if (view !== "foryou") params.set("limit", String(PAGE));
  if (query.trim()) params.set("q", query.trim());
  for (const id of sourceIds) params.append("source_id", id);
  return `/reading/articles?${params}`;
}

function viewLabel(view: ReadingView): string {
  return READING_VIEWS.find(([id]) => id === view)?.[1] ?? "Lezen";
}

/** Zet kleine acties (zoeken, verversen) in de kop van de app; alleen zichtbaar op de telefoon. */
function HeaderActions({ children }: { children: ReactNode }) {
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  useEffect(() => setSlot(document.getElementById(HEADER_SLOT_ID)), []);
  return slot ? createPortal(children, slot) : null;
}

/** The server answers a state change with the plain story; keep what the list view added. */
function keepRanking(saved: Story, story: Story): Story {
  return {
    ...saved,
    score: story.score,
    reasons: story.reasons,
    page_number: story.page_number,
    brief: story.brief,
  };
}

/** Lezen: articles from all newspapers and newsletters, the best ones first. */
export function ReadingWorkspace() {
  const [state, setAll, set] = useListState(["tab", "q", "bron", "sectie"], { tab: "foryou" });
  const view: ReadingView = isReadingView(state.tab) ? state.tab : "foryou";
  const query = state.q ?? "";
  const [search, setSearch] = useState(query);
  const [data, setData] = useState<StoryPage | null>(null),
    [sources, setSources] = useState<ReadingSource[]>([]),
    [catalog, setCatalog] = useState<CatalogItem[]>([]),
    [loading, setLoading] = useState(true),
    [more, setMore] = useState(false),
    [error, setError] = useState(""),
    [notice, setNotice] = useState<{ text: string; undo?: () => void } | null>(null),
    [refreshing, setRefreshing] = useState(false),
    [readerId, setReaderId] = useState<string | null>(null),
    [searchOpen, setSearchOpen] = useState(false),
    [reload, setReload] = useState(0);
  const searchRef = useRef<HTMLInputElement>(null);
  useScrollMemory("lezen", !loading);
  const choices = useMemo(() => sourceChoices(sources, catalog), [sources, catalog]);
  const selection = useMemo(
    () => (view === "sources" ? resolveChoice(choices, state.bron, state.sectie) : null),
    [view, choices, state.bron, state.sectie],
  );
  const sourceKey = selection?.ids.join(",") ?? "";
  const address = (offset: number) =>
    articlesAddress(view, query, sourceKey ? sourceKey.split(",") : [], offset);

  useEffect(() => {
    api<SourcesOverview>("/reading/sources")
      .then((value) => {
        setSources(value.sources);
        setCatalog(value.catalog);
      })
      .catch(() => undefined);
  }, [reload]);

  useEffect(() => {
    if (view === "sources" && !sourceKey) return;
    const controller = new AbortController();
    const timer = setTimeout(() => setLoading(true), 0);
    api<StoryPage>(articlesAddress(view, query, sourceKey ? sourceKey.split(",") : [], 0), {
      signal: controller.signal,
    })
      .then((value) => {
        setData(value);
        setError("");
        setLoading(false);
      })
      .catch((e) => {
        if (controller.signal.aborted) return;
        setError(errorText(e));
        setLoading(false);
      });
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [view, query, sourceKey, reload]);

  // Typing searches after a short pause; the address keeps the search.
  useEffect(() => {
    const timer = setTimeout(() => set("q", search), 300);
    return () => clearTimeout(timer);
  }, [search, set]);

  async function loadMore() {
    if (!data) return;
    setMore(true);
    try {
      const next = await api<StoryPage>(address(data.items.length));
      setData({
        ...next,
        items: [
          ...data.items,
          ...next.items.filter((n) => !data.items.some((d) => d.id === n.id)),
        ],
      });
    } catch (e) {
      setError(errorText(e));
    } finally {
      setMore(false);
    }
  }

  function replace(story: Story) {
    setData((current) => {
      if (!current) return current;
      const items = current.items
        .map((item) => (item.id === story.id ? story : item))
        .filter((item) => item.id !== story.id || staysInView(item, view));
      // Verdwijnt het verhaal uit deze lijst, dan daalt ook het totaal mee.
      const total = Math.max(0, current.total - (current.items.length - items.length));
      return { ...current, items, total };
    });
  }

  async function act(story: Story, action: StoryAction, undo?: StoryAction, openedArticleId?: string) {
    setError("");
    const previous = data;
    replace(applyAction(story, action));
    try {
      const saved = await api<Story>(
        `/reading/articles/${story.id}/state`,
        send("POST", action === "open"
          ? { action, opened_article_id: openedArticleId }
          : { action, version: story.version }),
      );
      replace(keepRanking(saved, story));
      const refillsSelection = view === "foryou" && (action === "read" || action === "unread");
      if (refillsSelection || !data?.items.some((item) => item.id === story.id)) {
        setReload((r) => r + 1);
      }
      if (undo)
        setNotice({
          text:
            action === "read"
              ? "Gemarkeerd als gelezen."
              : action === "save"
                ? "Bewaard bij Later lezen."
                : action === "unsave"
                  ? "Uit Later lezen gehaald."
                  : "Bijgewerkt.",
          undo: () => void act(keepRanking(saved, story), undo),
        });
      return saved;
    } catch (e) {
      if (action === "open") return; // the article opened anyway
      setData(previous);
      setError(errorText(e));
    }
  }

  async function less(story: Story, choice: LessChoice) {
    setError("");
    try {
      const { undo } = await api<{ undo: LessUndo | null }>(
        `/reading/articles/${story.id}/less`,
        send("POST", { ...choice, version: story.version }),
      );
      const what =
        choice.target === "source"
          ? story.source_name
          : choice.target === "section"
            ? `de sectie ${story.section}`
            : choice.target === "story"
              ? "dit verhaal"
              : `‘${choice.topic}’`;
      setNotice({
        text: `Minder van ${what}.`,
        undo: undo ? () => void undoLess(undo) : undefined,
      });
      setReload((r) => r + 1);
      return true;
    } catch (e) {
      setError(errorText(e));
    }
  }

  async function undoLess(undo: LessUndo) {
    setError("");
    try {
      await api("/reading/profile/undo-less", send("POST", undo));
      setNotice({ text: "Voorkeur hersteld." });
      setReload((r) => r + 1);
    } catch (e) {
      setError(errorText(e));
    }
  }

  function openReader(story: Story, articleId = story.id) {
    setError("");
    setReaderId(articleId);
  }

  async function refresh() {
    setRefreshing(true);
    setError("");
    setNotice(null);
    try {
      const result = await api<{ articles: number; sources: number; failed: number }>(
        "/reading/refresh",
        send("POST"),
      );
      setNotice({
        text:
          (result.articles === 1
            ? "1 nieuw artikel"
            : `${result.articles} nieuwe artikelen`) +
          (result.failed
            ? ` · ${result.failed} ${result.failed === 1 ? "bron lukte" : "bronnen lukten"} niet`
            : ""),
      });
      setReload((r) => r + 1);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setRefreshing(false);
    }
  }

  const items = data?.items ?? [];
  const showSearch = searchOpen || Boolean(search);
  const noSources = data ? !data.has_sources : !sources.length && !loading;
  return (
    <>
      <PageHeader
        className="reading-header"
        title={viewLabel(view)}
        lead={
          <nav className="desk-navigation reading-views" aria-label="Weergaven van Lezen">
            {READING_VIEWS.map(([id, label]) => {
              const Icon = viewIcons[id];
              return (
                <button
                  key={id}
                  aria-current={view === id ? "page" : undefined}
                  onClick={() => {
                    set("tab", id);
                    setNotice(null);
                  }}
                >
                  <Icon size={16} aria-hidden="true" />
                  {label}
                </button>
              );
            })}
          </nav>
        }
        actions={
          <button
            className="desk-secondary"
            onClick={() => void refresh()}
            disabled={refreshing || noSources}
          >
            <RefreshCw size={15} className={refreshing ? "spin" : ""} aria-hidden="true" />
            {refreshing ? "Verversen…" : "Nu verversen"}
          </button>
        }
      />
      <HeaderActions>
        {view !== "teletext" && (
          <button
            type="button"
            className="icon-button"
            aria-label={showSearch ? "Zoeken sluiten" : "Zoeken"}
            aria-expanded={showSearch}
            aria-controls="lezen-zoeken"
            onClick={() => {
              if (showSearch) {
                setSearch("");
                setSearchOpen(false);
              } else {
                setSearchOpen(true);
                setTimeout(() => searchRef.current?.focus(), 0);
              }
            }}
          >
            {showSearch ? <X size={20} aria-hidden="true" /> : <Search size={20} aria-hidden="true" />}
          </button>
        )}
        <button
          type="button"
          className="icon-button"
          aria-label={
            refreshing
              ? "Verversen…"
              : `Nu verversen${data?.updated_at ? `, bijgewerkt ${ago(data.updated_at)}` : ""}`
          }
          onClick={() => void refresh()}
          disabled={refreshing || noSources}
        >
          <RefreshCw size={20} className={refreshing ? "spin" : ""} aria-hidden="true" />
        </button>
      </HeaderActions>
      <div className={`reading-page${view === "teletext" ? " is-teletext" : ""}`}>
        {view !== "teletext" && (
          <div className="reading-toolbar" id="lezen-zoeken" data-open={showSearch || undefined}>
            <label className="reading-search">
              <Search size={16} aria-hidden="true" />
              <span className="sr-only">Zoeken in artikelen</span>
              <input
                ref={searchRef}
                type="search"
                value={search}
                placeholder="Zoek op titel, krant of sectie"
                onChange={(e) => setSearch(e.target.value)}
              />
            </label>
            {data?.updated_at && (
              <span className="muted reading-updated">Bijgewerkt {ago(data.updated_at)}</span>
            )}
          </div>
        )}
        {view === "sources" && choices.length > 0 && selection && (
          <>
            <div className="reading-chips" role="group" aria-label="Kies een krant">
              {choices.map((choice) => (
                <button
                  key={choice.id}
                  className="reading-chip"
                  aria-pressed={selection.choice.id === choice.id}
                  aria-label={choice.shortName === choice.fullName ? undefined : choice.fullName}
                  onClick={() => setAll({ bron: choice.id, sectie: "" })}
                >
                  {choice.shortName}
                  {choice.errors > 0 && (
                    <span
                      className="reading-chip-dot"
                      title={choice.sources.find((source) => source.last_error)?.last_error ?? ""}
                    />
                  )}
                </button>
              ))}
            </div>
            <SourceHeader
              selection={selection}
              onSection={(id) => setAll({ bron: selection.choice.id, sectie: id })}
            />
          </>
        )}
        {error && (
          <p className="fin-error" role="alert">
            {error}
          </p>
        )}
        <div aria-live="polite" className="reading-notice-slot">
          {notice && (
            <p className="reading-notice" role="status">
              {notice.text}
              {notice.undo && (
                <button
                  className="reading-link-button"
                  onClick={() => {
                    notice.undo?.();
                    setNotice(null);
                  }}
                >
                  <Undo2 size={14} aria-hidden="true" /> Ongedaan maken
                </button>
              )}
            </p>
          )}
        </div>
        {noSources ? (
          <EmptyState
            icon={Newspaper}
            title="Nog geen kranten gekoppeld"
            description="Kies je kranten en nieuwsbrieven om hier artikelen te lezen."
            action={
              <Link className="desk-primary" href="/instellingen">
                Kranten kiezen
              </Link>
            }
          />
        ) : loading && !data ? (
          <p className="muted" role="status">
            Artikelen laden…
          </p>
        ) : items.length === 0 ? (
          <EmptyState
            icon={view === "foryou" ? Sparkles : view === "teletext" ? Tv : Newspaper}
            title={query ? "Niets gevonden" : "Geen artikelen"}
            description={query ? "Probeer een ander woord." : emptyText[view]}
            compact
          />
        ) : (
          <>
            {view === "teletext" ? (
              <TeletextView
                items={items}
                readerOpen={readerId !== null}
                onOpenReader={(story, articleId) => openReader(story, articleId)}
                onAction={(story, action) => void act(story, action)}
              />
            ) : (
              <ol className="reading-list" aria-busy={loading} aria-label={viewLabel(view)}>
                {items.map((story, position) => (
                  <li key={story.id}>
                    <StoryCard
                      story={story}
                      view={view}
                      lead={view === "foryou" && position === 0 && !query && Boolean(story.image_url)}
                      onOpen={(articleId) => openReader(story, articleId)}
                      onAction={(action, undo, opened) => void act(story, action, undo, opened)}
                      onLess={(target) => void less(story, target)}
                    />
                  </li>
                ))}
              </ol>
            )}
            {view !== "foryou" && view !== "teletext" && data && data.items.length < data.total && (
              <button
                className="desk-secondary reading-more"
                onClick={() => void loadMore()}
                disabled={more}
              >
                {more ? "Laden…" : "Meer artikelen"}
              </button>
            )}
          </>
        )}
        {view === "foryou" && !noSources && !loading && data && (
          <p className="reading-selection-end">
            {query ? "Meer zoeken in " : "Je bent bij. Meer in "}
            <Link href={query ? `/?tab=latest&q=${encodeURIComponent(query)}` : "/?tab=latest"}>
              Nieuwste
            </Link>
          </p>
        )}
      </div>
      {readerId && (
        <ArticleReader
          key={readerId}
          id={readerId}
          close={() => setReaderId(null)}
          error={error}
          onAction={act}
          onLess={async (story, target) => {
            if (await less(story, target)) setReaderId(null);
          }}
        />
      )}
    </>
  );
}

/** De volledige naam van de gekozen krant, met (alleen bij meer secties) het sectiefilter. */
function SourceHeader({
  selection,
  onSection,
}: {
  selection: NonNullable<ReturnType<typeof resolveChoice>>;
  onSection: (sourceId: string) => void;
}) {
  const sections = choiceSections(selection.choice);
  const failing = selection.choice.sources.filter(
    (source) => source.last_error && selection.ids.includes(source.id),
  );
  return (
    <div className="reading-source-header">
      <h2>{selection.choice.fullName}</h2>
      {failing.length > 0 && (
        <p className="reading-source-error" role="status">
          Het laatste ophalen lukte niet voor {failing.map((source) => source.name).join(", ")}.
        </p>
      )}
      {sections.length > 0 && (
        <div className="reading-sections" role="group" aria-label={`Secties van ${selection.choice.fullName}`}>
          <button
            type="button"
            className="reading-chip"
            aria-pressed={!selection.section}
            onClick={() => onSection("")}
          >
            Alles
          </button>
          {sections.map((section) => (
            <button
              key={section.id}
              type="button"
              className="reading-chip"
              aria-pressed={selection.section?.id === section.id}
              onClick={() => onSection(section.id)}
            >
              {section.label}
              {section.error && <span className="reading-chip-dot" title={section.error} />}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

type CardMenu = "actions" | "choose" | "less";

/**
 * Compacte rij zoals in een nieuwsapp: titel (twee regels), metaregel met bron, tijd en "+4" voor
 * andere bronnen, en rechts een kleine vierkante foto. Bovenaan Voor jou staat één hoofdverhaal met
 * een brede foto. De hele rij opent het artikel; later lezen, gelezen, kies krant en minder hiervan
 * zitten in het "…"-menu. Redenen van de rangschikking staan niet meer op de kaart.
 */
function StoryCard({
  story,
  view,
  lead = false,
  onOpen,
  onAction,
  onLess,
}: {
  story: Story;
  view: ReadingView;
  lead?: boolean;
  onOpen: (articleId?: string) => void;
  onAction: (action: StoryAction, undo?: StoryAction, openedArticleId?: string) => void;
  onLess: (choice: LessChoice) => void;
}) {
  const links = storyLinks(story.sources);
  const [menu, setMenu] = useState<CardMenu | null>(null);
  const titleId = `story-${story.id}`;
  const target = preferredTarget(story);
  const readerTarget = target.mode === "reader" ? target : null;
  const appName = appLabel(target.sourceName);
  const choose = links.length > 1;
  const others = otherSourceCount(story);
  const classes = [
    "story",
    lead && "is-lead",
    story.read && view !== "read" && "is-read",
    isReduced(story) && "is-reduced",
  ].filter(Boolean).join(" ");
  const close = () => setMenu(null);
  return (
    <article className={classes} aria-labelledby={titleId}>
      {story.image_url && <CardThumb src={story.image_url} lead={lead} />}
      <div className="story-body">
        <h3 id={titleId} className="story-title">
          {target.mode === "external" ? (
            <a className="story-link" href={target.url} target="_blank" rel="noopener noreferrer"
              onClick={() => onAction("open")}>
              {story.title}
              <span className="sr-only"> (opent in de app of browser van {appName})</span>
            </a>
          ) : (
            <button type="button" className="story-link" aria-haspopup="dialog"
              onClick={() => onOpen(target.articleId)}>
              {story.title}
            </button>
          )}
        </h3>
        {story.summary && <p className="story-intro">{story.summary}</p>}
        <p className="story-meta">
          <span className="story-source">{story.source_name}</span>
          <span aria-hidden="true"> · </span>
          <time dateTime={story.published_at}>{shortTime(story.published_at)}</time>
          {others > 0 && (
            <span className="story-others">
              <span aria-hidden="true">+{others}</span>
              <span className="sr-only">, en {others === 1 ? "1 andere bron" : `${others} andere bronnen`}</span>
            </span>
          )}
          {target.mode === "external" && <ExternalLink className="story-external" size={12} aria-hidden="true" />}
          <button type="button" className="story-more" aria-haspopup="dialog"
            aria-label={`Opties voor ${story.title}`} onClick={() => setMenu("actions")}>
            <MoreHorizontal size={18} aria-hidden="true" />
          </button>
        </p>
      </div>
      {menu === "actions" && (
        <Dialog title="Opties" close={close} className="reading-choice-dialog">
          <ul className="reading-choice-list">
            <li>
              {target.mode === "external" ? (
                <a href={target.url} target="_blank" rel="noopener noreferrer"
                  onClick={() => { close(); onAction("open"); }}>
                  <span>Open in {appName}<small>Opent in de app of browser van de krant</small></span>
                  <ExternalLink size={16} aria-hidden="true" />
                </a>
              ) : (
                <button type="button" onClick={() => { close(); onOpen(readerTarget?.articleId); }}>
                  <span>{readerTarget?.viaOther ? `Lezen via ${readerTarget.sourceName}` : "Lezen"}</span>
                </button>
              )}
            </li>
            {choose && (
              <li>
                <button type="button" onClick={() => setMenu("choose")}>
                  <span>Kies krant<small>{links.length} kranten hebben dit verhaal</small></span>
                  <Newspaper size={16} aria-hidden="true" />
                </button>
              </li>
            )}
            <li>
              <button type="button" onClick={() => {
                close();
                if (story.saved) onAction("unsave", "save");
                else onAction("save", "unsave");
              }}>
                <span>{story.saved ? "Uit Later lezen halen" : "Later lezen"}</span>
                {story.saved ? <BookmarkCheck size={16} aria-hidden="true" /> : <BookmarkPlus size={16} aria-hidden="true" />}
              </button>
            </li>
            <li>
              <button type="button" onClick={() => {
                close();
                if (story.read) onAction("unread");
                else onAction("read", "unread");
              }}>
                <span>{story.read ? "Markeer als ongelezen" : "Markeer als gelezen"}</span>
                <Check size={16} aria-hidden="true" />
              </button>
            </li>
            <li>
              <button type="button" onClick={() => setMenu("less")}>
                <span>Minder hiervan</span>
                <ThumbsDown size={16} aria-hidden="true" />
              </button>
            </li>
          </ul>
        </Dialog>
      )}
      {menu === "less" && (
        <Dialog title="Minder hiervan" close={close} className="reading-choice-dialog">
          <LessOptions story={story} onLess={(choice) => { close(); onLess(choice); }} />
        </Dialog>
      )}
      {menu === "choose" && (
        <Dialog title="Open bij een krant" close={close} className="reading-choice-dialog">
          <ul className="reading-choice-list">
            {links.map((source) => (
              <li key={source.url}>
                {source.opens_externally ? (
                  <a href={source.url} target="_blank" rel="noopener noreferrer"
                    onClick={() => {
                      close();
                      onAction("open", undefined, source.article_id);
                    }}>
                    <span>
                      {source.name}
                      <small className="reading-choice-external">
                        <ExternalLink size={12} aria-hidden="true" /> Opent in app/browser
                      </small>
                    </span>
                    <ExternalLink size={16} aria-hidden="true" />
                  </a>
                ) : (
                  <button type="button" onClick={() => {
                    close();
                    onOpen(source.article_id);
                  }}>
                    {source.name}
                  </button>
                )}
              </li>
            ))}
          </ul>
        </Dialog>
      )}
    </article>
  );
}

function ArticleReader({
  id,
  close,
  error,
  onAction,
  onLess,
}: {
  id: string;
  close: () => void;
  error: string;
  onAction: (story: Story, action: StoryAction, undo?: StoryAction) => Promise<Story | undefined>;
  onLess: (story: Story, choice: LessChoice) => Promise<void>;
}) {
  const [article, setArticle] = useState<ReadingArticle | null>(null);
  const [fetching, setFetching] = useState(false);
  const [changing, setChanging] = useState(false);
  const [problem, setProblem] = useState("");
  const endRef = useRef<HTMLDivElement>(null);
  const reachedBottomRef = useRef(false);
  const manualUnreadRef = useRef(false);
  const address = `/reading/articles/${id}`;
  const openApp = Boolean(article?.opens_externally && !article.body.blocks && !article.body.can_fetch);
  const onActionRef = useRef(onAction);
  useEffect(() => {
    onActionRef.current = onAction;
  });

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const detail = await api<ReadingArticle>(address, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setArticle(detail);
        if (!detail.opened) {
          setChanging(true);
          void onActionRef.current(detail, "open").then((updated) => {
            if (updated && !controller.signal.aborted) {
              setArticle((current) => current && {
                ...current, opened: updated.opened, version: Math.max(current.version, updated.version),
              });
            }
          }).finally(() => {
            if (!controller.signal.aborted) setChanging(false);
          });
        }
        if (detail.body.can_fetch) {
          setFetching(true);
          const result = await api<ReadingArticle>(`${address}/fulltext`, {
            ...send("POST", { force: false }),
            signal: controller.signal,
          });
          if (!controller.signal.aborted) setArticle((current) => mergeBody(current, result));
        }
      } catch (e) {
        if (!controller.signal.aborted) setProblem(errorText(e));
      } finally {
        if (!controller.signal.aborted) setFetching(false);
      }
    }
    void load();
    return () => controller.abort();
  }, [address]);

  // Onderaan het artikel gekomen? Pas na het laden en na het ophalen van de volledige tekst.
  const ready = Boolean(article) && !fetching;
  useEffect(() => {
    reachedBottomRef.current = false;
    const end = endRef.current;
    const scroller = end?.closest("dialog");
    if (!ready || !end || !scroller) return;
    const metrics = (): ScrollMetrics => ({
      scrollTop: scroller.scrollTop,
      clientHeight: scroller.clientHeight,
      scrollHeight: scroller.scrollHeight,
    });
    const check = () => {
      if (reachedArticleEnd(metrics())) reachedBottomRef.current = true;
    };
    scroller.addEventListener("scroll", check, { passive: true });
    let observer: IntersectionObserver | undefined;
    if (typeof IntersectionObserver !== "undefined") {
      observer = new IntersectionObserver(
        ([entry]) => {
          if (entry?.isIntersecting && isScrollable(metrics()) && scroller.scrollTop > 0) {
            reachedBottomRef.current = true;
          }
        },
        { root: scroller },
      );
      observer.observe(end);
    }
    // Een kort artikel past al in het scherm: een korte leestijd telt als uitgelezen.
    const timer = setTimeout(() => {
      if (isScrollable(metrics())) check();
      else reachedBottomRef.current = true;
    }, SHORT_READ_MS);
    return () => {
      clearTimeout(timer);
      scroller.removeEventListener("scroll", check);
      observer?.disconnect();
    };
  }, [ready]);

  function handleClose() {
    if (
      article &&
      shouldAutoMarkRead({
        loaded: true,
        read: article.read,
        reachedEnd: reachedBottomRef.current,
        manualUnread: manualUnreadRef.current,
      })
    ) {
      void onAction(article, "read", "unread");
    }
    close();
  }

  async function fetchText() {
    setFetching(true);
    setProblem("");
    try {
      const result = await api<ReadingArticle>(`${address}/fulltext`, send("POST", { force: true }));
      setArticle((current) => mergeBody(current, result));
    } catch (e) {
      setProblem(errorText(e));
    } finally {
      setFetching(false);
    }
  }

  async function change(action: StoryAction, undo?: StoryAction) {
    if (!article) return;
    if (action === "unread") manualUnreadRef.current = true;
    if (action === "read") manualUnreadRef.current = false;
    setChanging(true);
    try {
      const updated = await onAction(article, action, undo);
      if (updated) setArticle((current) => current && {
        ...current, saved: updated.saved, read: updated.read, version: updated.version,
      });
    } finally {
      setChanging(false);
    }
  }

  return (
    <Dialog
      title={article?.title ?? "Artikel lezen"}
      close={handleClose}
      className="reading-article-dialog"
      footer={
        <div className="reading-article-bar">
          <button type="button" className="desk-secondary reading-back" onClick={handleClose}>
            <ArrowLeft size={16} aria-hidden="true" /> Terug
          </button>
          {article && (
            <>
              <button type="button" className="desk-secondary" disabled={changing}
                aria-pressed={article.saved} aria-label="Later lezen"
                onClick={() => void change(article.saved ? "unsave" : "save")}>
                <BookmarkPlus size={16} aria-hidden="true" />
                <span className="reading-bar-label">Later lezen</span>
              </button>
              <button type="button" className="desk-secondary" disabled={changing}
                aria-pressed={article.read} aria-label="Gelezen"
                onClick={() => void change(article.read ? "unread" : "read")}>
                <Check size={16} aria-hidden="true" />
                <span className="reading-bar-label">Gelezen</span>
              </button>
            </>
          )}
        </div>
      }
    >
      <div className="reading-article-content">
        {(problem || error) && <p role="alert" className="fin-error">{problem || error}</p>}
        {!article && !problem && <p role="status">Artikel laden…</p>}
        {article && (
          <>
            <p className="reading-meta">
              <strong>{article.source_name}</strong>
              {article.section && <span>{article.section}</span>}
              {article.author && <span>{article.author}</span>}
              <time dateTime={article.published_at}>{ago(article.published_at)}</time>
              {article.body.minutes && <span>{article.body.minutes} min leestijd</span>}
            </p>
            <div className="reading-actions">
              <button type="button" className="desk-secondary reading-top-toggle" disabled={changing}
                aria-pressed={article.saved} onClick={() => void change(article.saved ? "unsave" : "save")}>
                <BookmarkPlus size={15} aria-hidden /> Later lezen
              </button>
              <button type="button" className="desk-secondary reading-top-toggle" disabled={changing}
                aria-pressed={article.read} onClick={() => void change(article.read ? "unread" : "read")}>
                <Check size={15} aria-hidden /> Gelezen
              </button>
              <LessMenu story={article} disabled={changing} onLess={(target) => void onLess(article, target)} />
              {!openApp && (
                <a className="desk-secondary" href={article.url} target="_blank" rel="noopener noreferrer">
                  <ExternalLink size={15} aria-hidden /> Openen op de site
                </a>
              )}
              {article.body.can_fetch && (
                <button type="button" className="desk-secondary" disabled={fetching}
                  onClick={() => void fetchText()}>
                  {fetching ? "Tekst ophalen…" : "Volledige tekst ophalen"}
                </button>
              )}
            </div>
            {openApp && (
              <div className="reading-external-note" role="note">
                <a className="desk-primary" href={article.url} target="_blank" rel="noopener noreferrer">
                  <ExternalLink size={16} aria-hidden /> Open in {appLabel(article.source_name)}-app / site
                </a>
                <p className="muted">
                  {article.body.publisher ?? article.source_name} blokkeert automatisch inloggen, dus Lezen kan dit artikel
                  niet zelf ophalen. De link opent het artikel in de eigen app of browser van de krant;
                  op een iPhone opent de krantenapp als die is geïnstalleerd.
                </p>
              </div>
            )}
            {article.image_url && !article.body.blocks?.some((block) => block.type === "img" && block.src === article.image_url) && (
              <ArticleImage src={article.image_url} cover />
            )}
            <div className="reading-article-text">
              {article.body.blocks ? (
                article.body.blocks.map((block, index) => <ReadBlock key={index} block={block} />)
              ) : (
                <>
                  {article.summary && <p>{article.summary}</p>}
                  {!openApp && (
                    <p className="muted" role="status">
                      {fetching ? "Lezen haalt de volledige tekst op…" : article.body.reason ?? "De volledige tekst is nog niet beschikbaar."}
                    </p>
                  )}
                </>
              )}
              {ready && !openApp && <div ref={endRef} className="reading-article-end" aria-hidden="true" />}
            </div>
          </>
        )}
      </div>
    </Dialog>
  );
}

function mergeBody(current: ReadingArticle | null, result: ReadingArticle): ReadingArticle {
  if (!current) return result;
  return { ...current, body: result.body, image_url: result.image_url, author: result.author };
}

function CardThumb({ src, lead = false }: { src: string; lead?: boolean }) {
  const [failed, setFailed] = useState(false);
  if (failed) return null;
  return (
    // Images run through Lezen's proxy or public URL without sending a referrer.
    // eslint-disable-next-line @next/next/no-img-element
    <img
      className="story-thumb"
      src={src}
      alt=""
      loading={lead ? "eager" : "lazy"}
      referrerPolicy="no-referrer"
      onError={() => setFailed(true)}
    />
  );
}

function ArticleImage({
  src,
  caption,
  cover = false,
}: {
  src: string;
  caption?: string;
  cover?: boolean;
}) {
  const [failed, setFailed] = useState(false);
  if (!src.startsWith("/api/reading/articles/") || failed) return null;
  return (
    <figure className={cover ? "reading-article-cover" : undefined}>
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src={src}
        alt=""
        referrerPolicy="no-referrer"
        loading={cover ? "eager" : "lazy"}
        onError={() => setFailed(true)}
      />
      {caption && <figcaption>{caption}</figcaption>}
    </figure>
  );
}

function ReadBlock({ block }: { block: ArticleBlock }) {
  switch (block.type) {
    case "h": return <h3>{block.text}</h3>;
    case "p": return <p>{block.text}</p>;
    case "quote": return <blockquote>{block.text}</blockquote>;
    case "img": return <ArticleImage src={block.src} caption={block.caption} />;
    case "list": {
      const List = block.ordered ? "ol" : "ul";
      return <List>{block.items.map((item, index) => <li key={index}>{item}</li>)}</List>;
    }
  }
}

/** De keuzes van Minder hiervan: onderwerpen uit titel en intro, dit verhaal, de bron en de sectie. */
function LessOptions({ story, onLess }: { story: Story; onLess: (choice: LessChoice) => void }) {
  const options: { choice: LessChoice; label: string; detail?: string }[] =
    (story.less_topics ?? []).map((topic) => ({ choice: { target: "topic", topic }, label: topic }));
  options.push({ choice: { target: "story" }, label: "Dit verhaal" });
  if (story.source_id) {
    options.push({ choice: { target: "source" }, label: "Deze bron", detail: story.source_name });
  }
  if (story.section) {
    options.push({ choice: { target: "section" }, label: "Deze sectie", detail: story.section });
  }
  return (
    <ul className="reading-choice-list">
      {options.map(({ choice, label, detail }) => (
        <li key={choice.topic ?? choice.target}>
          <button type="button" onClick={() => onLess(choice)}>
            <span>
              {label}
              {detail && <small>{detail}</small>}
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}

function LessMenu({
  story,
  disabled,
  onLess,
}: {
  story: Story;
  disabled?: boolean;
  onLess: (choice: LessChoice) => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" className="desk-secondary" aria-label="Minder hiervan"
        aria-haspopup="dialog" disabled={disabled} onClick={() => setOpen(true)}>
        <ThumbsDown size={15} aria-hidden="true" />
        <span className="reading-action-label">Minder hiervan</span>
      </button>
      {open && (
        <Dialog title="Minder hiervan" close={() => setOpen(false)} className="reading-choice-dialog">
          <LessOptions story={story} onLess={(choice) => {
            setOpen(false);
            onLess(choice);
          }} />
        </Dialog>
      )}
    </>
  );
}
