"use client";
import Link from "next/link";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useSearchParams } from "next/navigation";
import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  BookmarkCheck,
  BookmarkPlus,
  Check,
  Clock,
  ExternalLink,
  MoreHorizontal,
  Newspaper,
  Pin,
  RefreshCw,
  Search,
  Share2,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
  Trophy,
  Tv,
  Undo2,
  X,
} from "lucide-react";
import { api, send } from "@/lib/api";
import { useListState, useScrollMemory } from "@/lib/use-list-state";
import { POSITION_MIN, loadPositions, resumeFraction, resumeLabel, savePosition } from "@/lib/reading-position";
import {
  READING_VIEWS,
  alwaysShowAction,
  allReadTargets,
  staleNotice,
  SEARCH_MAX_LENGTH,
  sizedImage,
  isPartialText,
  ago,
  appLabel,
  articleCover,
  applyAction,
  choiceSections,
  isReadingView,
  isReduced,
  isScrollable,
  LIVE_STEP,
  LIVE_VISIBLE,
  liveblogLayout,
  mergeFetchedBody,
  liveTime,
  nextStory,
  otherSourceCount,
  preferredTarget,
  reachedArticleEnd,
  readingProgress,
  reloadOnReturn,
  resolveChoice,
  shouldAutoMarkRead,
  shareMethod,
  hasArticleText,
  SHORT_READ_MS,
  shortTime,
  sourceChoices,
  sportAction,
  storyLinks,
  staysInView,
  type ArticleBlock,
  type CatalogItem,
  type FeedbackChoice,
  type FeedbackDirection,
  type FeedbackUndo,
  type LiveUpdate,
  type NextStory,
  type ReadingArticle,
  type ReadingSource,
  type ReadingView,
  type ScrollMetrics,
  type ShareMethod,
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
import { ARTICLE_PARAM, articleParam, withoutArticleParam } from "@/lib/widget";
import {
  READER_SHORTCUT_HELP,
  SHORTCUT_HELP,
  moveIndex,
  readerCommand,
  shortcutCommand,
  type ShortcutCommand,
} from "@/lib/shortcuts";

const PAGE = 30;
const TOAST_MS = 3000;
const TOAST_FADE_MS = 180;
const feedbackLabels = { more: "Meer hiervan", less: "Minder hiervan" };
const feedbackIcons = { more: ThumbsUp, less: ThumbsDown };
const errorText = (e: unknown) =>
  e instanceof Error ? e.message : "Dit is niet gelukt. Probeer opnieuw.";
const viewIcons: Record<ReadingView, typeof Sparkles> = {
  foryou: Sparkles,
  teletext: Tv,
  latest: Clock,
  sport: Trophy,
  sources: Newspaper,
  saved: BookmarkPlus,
  read: Check,
};
const emptyText: Record<ReadingView, string> = {
  foryou: "Je bent bij. Nieuwe artikelen verschijnen hier vanzelf.",
  teletext: "Er zijn nu geen belangrijke koppen. Kies Nu verversen of kom later terug.",
  latest: "Nog geen artikelen opgehaald. Kies Nu verversen.",
  sport: "Er zijn geen ongelezen sportartikelen.",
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
  // Een link uit de widget (/?artikel=<id>) opent het artikel meteen in de lezer.
  const deepLink = articleParam(useSearchParams().get(ARTICLE_PARAM));
  const [data, setData] = useState<StoryPage | null>(null),
    [sources, setSources] = useState<ReadingSource[]>([]),
    [catalog, setCatalog] = useState<CatalogItem[]>([]),
    [loading, setLoading] = useState(true),
    [more, setMore] = useState(false),
    [error, setError] = useState(""),
    [notice, setNotice] = useState<Notice | null>(null),
    [refreshing, setRefreshing] = useState(false),
    [readerId, setReaderId] = useState<string | null>(deepLink),
    [searchOpen, setSearchOpen] = useState(false),
    [helpOpen, setHelpOpen] = useState(false),
    [reload, setReload] = useState(0);
  const [sportDismissals, setSportDismissals] = useState({ scope: "", keys: new Set<string>() });
  const searchRef = useRef<HTMLInputElement>(null);
  const noticeRequest = useRef(0);
  const listRequestAddress = useRef("");
  const pageRef = useRef<HTMLDivElement>(null);
  const readerStoryId = useRef<string | null>(deepLink);
  const restoreFocus = useRef<string[] | null>(null);
  useEffect(() => {
    if (readerId !== null || !restoreFocus.current) return;
    const ids = restoreFocus.current;
    restoreFocus.current = null;
    const link = ids
      .map((id) => document.getElementById(`story-${id}`)?.querySelector<HTMLElement>(".story-link"))
      .find(Boolean);
    const target = link ?? pageRef.current;
    target?.focus({ preventScroll: true });
    // Na "Volgende" kan het laatst gelezen verhaal buiten beeld staan: schuif het dan in beeld.
    const rect = link?.getBoundingClientRect();
    if (link && rect && (rect.bottom < 0 || rect.top > window.innerHeight)) {
      link.scrollIntoView({ block: "center" });
    }
  }, [readerId, sportDismissals]);
  useScrollMemory("lezen", !loading);
  useEffect(() => {
    // Haal ?artikel= uit het adres, zodat sluiten of verversen de lezer niet opnieuw opent.
    if (!new URLSearchParams(window.location.search).has(ARTICLE_PARAM)) return;
    const { pathname, search: current, hash } = window.location;
    window.history.replaceState(window.history.state, "", pathname + withoutArticleParam(current) + hash);
  }, []);
  const choices = useMemo(() => sourceChoices(sources, catalog), [sources, catalog]);
  const selection = useMemo(
    () => (view === "sources" ? resolveChoice(choices, state.bron, state.sectie) : null),
    [view, choices, state.bron, state.sectie],
  );
  const sourceKey = selection?.ids.join(",") ?? "";
  const address = (offset: number) =>
    articlesAddress(view, query, sourceKey ? sourceKey.split(",") : [], offset);
  const listAddress = address(0);
  // In Nieuwste en Per krant verdwijnt een gemarkeerd verhaal alleen uit de huidige lijst.
  if (sportDismissals.scope !== listAddress) {
    setSportDismissals({ scope: listAddress, keys: new Set() });
  }
  const items = (data?.items ?? []).filter((item) => !sportDismissals.keys.has(item.story_key));
  const allRead = allReadTargets(items, view, query);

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
    listRequestAddress.current = listAddress;
    const controller = new AbortController();
    const timer = setTimeout(() => setLoading(true), 0);
    // Komt het antwoord sneller dan de timer, dan mag die "laden" niet alsnog aanzetten.
    api<StoryPage>(listAddress, { signal: controller.signal })
      .then((value) => {
        clearTimeout(timer);
        setData(value);
        setError("");
        setLoading(false);
      })
      .catch((e) => {
        if (controller.signal.aborted) return;
        clearTimeout(timer);
        setError(errorText(e));
        setLoading(false);
      });
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [view, sourceKey, listAddress, reload]);

  // Terug in de app na een tijd op de achtergrond: werk de lijst stil bij.
  useEffect(() => {
    let hiddenAt: number | null = null;
    const onVisibility = () => {
      if (document.visibilityState === "hidden") {
        hiddenAt = Date.now();
        return;
      }
      if (reloadOnReturn(hiddenAt, Date.now())) setReload((r) => r + 1);
      hiddenAt = null;
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, []);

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
      const items = current.items.flatMap((item) => {
        if (item.story_key !== story.story_key) return [item];
        const updated = item.id === story.id ? keepRanking(story, item) : {
          ...item, opened: story.opened, saved: story.saved, read: story.read, hidden: story.hidden,
        };
        return staysInView(updated, view) ? [updated] : [];
      });
      // Verdwijnt het verhaal uit deze lijst, dan daalt ook het totaal mee.
      const total = Math.max(0, current.total - (current.items.length - items.length));
      return { ...current, items, total };
    });
  }

  async function act(story: Story, action: StoryAction, undo?: StoryAction, openedArticleId?: string) {
    setError("");
    const previous = data;
    const noticeId = undo ? ++noticeRequest.current : null;
    replace(applyAction(story, action));
    try {
      const saved = await api<Story>(
        `/reading/articles/${story.id}/state`,
        send("POST", action === "open"
          ? { action, opened_article_id: openedArticleId }
          : { action, version: story.version }),
      );
      replace(keepRanking(saved, story));
      const refillsSelection = action === "unread"
        || (action === "read" && (view === "foryou" || view === "read"))
        || (action === "save" && view === "saved");
      if (refillsSelection || !data?.items.some((item) => item.id === story.id)) {
        setReload((r) => r + 1);
      }
      if (undo && noticeId === noticeRequest.current)
        setNotice({
          compact: action === "read" || action === "save",
          text:
            action === "read"
              ? "Gelezen"
              : action === "save"
                ? "Bewaard"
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

  /** "Alles hierboven gelezen": de hele getoonde lijst in één keer, met Ongedaan maken. */
  async function markAllRead(ids: string[]) {
    if (!data || ids.length === 0) return;
    setError("");
    setNotice(null);
    const previous = data;
    const keys = new Set(data.items.filter((item) => ids.includes(item.id)).map((item) => item.story_key));
    setData({
      ...data,
      items: data.items.filter((item) => !keys.has(item.story_key)),
      total: Math.max(0, data.total - data.items.filter((item) => keys.has(item.story_key)).length),
    });
    // De knop verdwijnt met de lijst: begin bovenaan de bijgewerkte lijst, met de focus op de pagina.
    window.scrollTo({ top: 0 });
    pageRef.current?.focus({ preventScroll: true });
    try {
      const { changed } = await api<{ changed: string[] }>(
        "/reading/articles/bulk-state", send("POST", { action: "read", ids }),
      );
      setReload((r) => r + 1);
      if (changed.length > 0) {
        setNotice({
          compact: true,
          text: `${changed.length} gelezen`,
          undo: () => void undoAllRead(changed),
        });
      }
    } catch (e) {
      setData(previous);
      setError(errorText(e));
    }
  }

  async function undoAllRead(ids: string[]) {
    setError("");
    setNotice(null);
    try {
      await api("/reading/articles/bulk-state", send("POST", { action: "unread", ids }));
      setNotice({ text: "Weer ongelezen." });
      setReload((r) => r + 1);
    } catch (e) {
      setError(errorText(e));
    }
  }

  async function feedback(story: Story, direction: FeedbackDirection, choice: FeedbackChoice) {
    setError("");
    try {
      const { undo } = await api<{ undo: FeedbackUndo | null }>(
        `/reading/articles/${story.id}/${direction}`,
        send("POST", { ...choice, version: story.version }),
      );
      const what = choice.target === "story" ? "van dit verhaal" : `over ‘${choice.topic}’`;
      setNotice({
        text: `${direction === "more" ? "Meer" : "Minder"} ${what}.`,
        undo: undo ? () => void undoFeedback(direction, undo) : undefined,
      });
      setReload((r) => r + 1);
      return true;
    } catch (e) {
      setError(errorText(e));
    }
  }

  function showSportStory(storyKey: string) {
    setSportDismissals((current) => {
      if (current.scope !== listAddress) return current;
      const keys = new Set(current.keys);
      keys.delete(storyKey);
      return { ...current, keys };
    });
  }

  async function markSport(story: Story, sport: boolean) {
    setError("");
    const noticeId = ++noticeRequest.current;
    const index = items.findIndex((item) => item.story_key === story.story_key);
    if (index >= 0) {
      restoreFocus.current = [items[index + 1]?.id, items[index - 1]?.id].filter(Boolean);
    }
    setSportDismissals((current) => ({
      ...current, keys: new Set([...current.keys, story.story_key]),
    }));
    const endpoint = `/reading/articles/${story.id}/sport`;
    try {
      const { previous } = await api<{ previous: boolean | null }>(endpoint, send("PUT", { sport }));
      if (view === "foryou" || view === "sport" || listRequestAddress.current !== listAddress) {
        setReload((r) => r + 1);
      }
      if (noticeId === noticeRequest.current) {
        setNotice({
          compact: true,
          text: sport ? "Als sport gemarkeerd" : "Geen sport",
          undo: async () => {
            try {
              await api(endpoint, send("PUT", { sport: previous, expected: sport }));
              showSportStory(story.story_key);
              setReload((r) => r + 1);
            } catch (e) {
              setError(errorText(e));
            }
          },
        });
      }
    } catch (e) {
      showSportStory(story.story_key);
      setError(errorText(e));
    }
  }

  /** "Altijd tonen in Voor jou" for the source of a card; Ongedaan maken switches it back. */
  async function setAlwaysShow(sourceId: string, on: boolean, notice?: string) {
    setError("");
    const source = sources.find((item) => item.id === sourceId);
    if (!source) return;
    const noticeId = ++noticeRequest.current;
    try {
      const saved = await api<ReadingSource>(
        `/reading/sources/${source.id}`,
        send("PATCH", { version: source.version, always_show: on }),
      );
      setSources((current) => current.map((item) => (item.id === saved.id ? saved : item)));
      if (view === "foryou") setReload((r) => r + 1);
      if (notice && noticeId === noticeRequest.current) {
        setNotice({
          compact: true,
          text: notice,
          undo: () => void setAlwaysShow(saved.id, !on),
        });
      }
    } catch (e) {
      setError(errorText(e));
      setReload((r) => r + 1);
    }
  }

  async function undoFeedback(direction: FeedbackDirection, undo: FeedbackUndo) {
    setError("");
    try {
      await api(`/reading/profile/undo-${direction}`, send("POST", undo));
      setNotice({ text: "Voorkeur hersteld." });
      setReload((r) => r + 1);
    } catch (e) {
      setError(errorText(e));
    }
  }

  function openReader(story: Story, articleId = story.id) {
    setError("");
    readerStoryId.current = story.id;
    setReaderId(articleId);
  }

  function closeReader(action?: "read" | "save") {
    if (action) {
      const items = data?.items ?? [];
      const index = items.findIndex((story) => story.id === readerStoryId.current);
      if (index >= 0) {
        const story = items[index];
        const target = staysInView(applyAction(story, action), view) ? story : null;
        restoreFocus.current = [target?.id, items[index + 1]?.id, items[index - 1]?.id]
          .filter((id): id is string => Boolean(id));
      } else {
        restoreFocus.current = [];
      }
    } else if (readerStoryId.current && data?.items.some((story) => story.id === readerStoryId.current)) {
      // Gewoon sluiten (Escape of ×): de focus keert terug naar het artikel dat je opende.
      restoreFocus.current = [readerStoryId.current];
    }
    // Teletekst bewaart de eigen focus bij het sluiten van de lezer.
    if (view === "teletext") restoreFocus.current = null;
    setReaderId(null);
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

  const showSearch = searchOpen || Boolean(search);
  const noSources = view !== "saved" && view !== "read"
    && (data ? !data.has_sources : !sources.length && !loading);

  /** Sneltoetsen (lib/shortcuts.ts): j/k, o, s, m, /, r, 1-7 en ?. Niet in Teletekst of een venster. */
  function runShortcut(command: ShortcutCommand) {
    const links = [...document.querySelectorAll<HTMLElement>(".reading-list > li .story-link")];
    const current = links.findIndex((link) => link.closest("li")?.contains(document.activeElement));
    const focusAt = (index: number) => {
      const link = links[index];
      if (!link) return;
      link.focus({ preventScroll: true });
      link.closest("li")?.scrollIntoView({ block: "nearest" });
    };
    switch (command.type) {
      case "next":
      case "previous":
        focusAt(moveIndex(current, links.length, command.type === "next" ? 1 : -1));
        return;
      case "open":
        links[current]?.click();
        return;
      case "save":
      case "read": {
        const story = current >= 0 ? items[current] : undefined;
        if (!story) return;
        const on = command.type === "save" ? story.saved : story.read;
        const action: StoryAction = command.type === "save" ? (on ? "unsave" : "save") : (on ? "unread" : "read");
        const undo: StoryAction = command.type === "save" ? (on ? "save" : "unsave") : (on ? "read" : "unread");
        // Verdwijnt het artikel uit de lijst, dan gaat de focus naar het volgende (of vorige).
        const nearby = [story.id, items[current + 1]?.id, items[current - 1]?.id].filter(Boolean);
        void act(story, action, undo);
        setTimeout(() => {
          const link = nearby
            .map((id) => document.getElementById(`story-${id}`)?.querySelector<HTMLElement>(".story-link"))
            .find(Boolean);
          link?.focus({ preventScroll: true });
          link?.closest("li")?.scrollIntoView({ block: "nearest" });
        }, 0);
        return;
      }
      case "search":
        setSearchOpen(true);
        setTimeout(() => searchRef.current?.focus(), 0);
        return;
      case "refresh":
        if (!refreshing && !noSources) void refresh();
        return;
      case "help":
        setHelpOpen(true);
        return;
      case "view":
        set("tab", command.view);
        setNotice(null);
        return;
    }
  }
  const shortcutRef = useRef(runShortcut);
  useEffect(() => {
    shortcutRef.current = runShortcut;
  });
  const shortcutsActive = view !== "teletext" && readerId === null && !helpOpen;
  useEffect(() => {
    if (!shortcutsActive) return;
    const onKey = (event: KeyboardEvent) => {
      // Een ander venster (zoals het bronkeuzemenu) houdt zijn eigen toetsen.
      if (document.querySelector("dialog[open]")) return;
      const command = shortcutCommand(event, event.target);
      if (!command) return;
      event.preventDefault();
      shortcutRef.current(command);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [shortcutsActive]);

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
      <div
        ref={pageRef}
        tabIndex={-1}
        role="region"
        aria-label={viewLabel(view)}
        className={`reading-page${view === "teletext" ? " is-teletext" : ""}`}
      >
        {view !== "teletext" && (
          <div className="reading-toolbar" id="lezen-zoeken" data-open={showSearch || undefined}>
            <label className="reading-search">
              <Search size={16} aria-hidden="true" />
              <span className="sr-only">Zoeken in artikelen</span>
              <input
                ref={searchRef}
                type="search"
                value={search}
                placeholder="Zoek op woord, krant of datum"
                title='Bijvoorbeeld: "code oranje", storm -voetbal, gisteren, 23 december, vorige week'
                maxLength={SEARCH_MAX_LENGTH}
                aria-describedby={data?.search_note ? "zoek-melding" : undefined}
                onChange={(e) => setSearch(e.target.value)}
              />
            </label>
            {data?.search_note && query.trim() && (
              <p id="zoek-melding" className="muted reading-search-note" role="status">{data.search_note}</p>
            )}
            {data?.updated_at && (
              <span className="muted reading-updated">Bijgewerkt {ago(data.updated_at)}</span>
            )}
            <button type="button" className="reading-link-button reading-shortcuts-button"
              aria-keyshortcuts="?" onClick={() => setHelpOpen(true)}>
              Sneltoetsen
            </button>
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
        <ReadingNotice
          notice={notice}
          dismiss={(shown) => setNotice((current) => current === shown ? null : current)}
        />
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
                      onFeedback={(direction, choice) => void feedback(story, direction, choice)}
                      onSport={(sport) => void markSport(story, sport)}
                      alwaysShow={alwaysShowAction(story, sources, view)}
                      onAlwaysShow={(action) => void setAlwaysShow(action.sourceId, action.on, action.notice)}
                    />
                  </li>
                ))}
              </ol>
            )}
          </>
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
        {allRead.length > 0 && !loading && (
          <p className="reading-selection-end">
            <button type="button" className="desk-secondary reading-all-read"
              onClick={() => void markAllRead(allRead)}>
              <Check size={16} aria-hidden="true" /> Alles hierboven gelezen ({allRead.length})
            </button>
          </p>
        )}
        {view === "saved" && (
          <p className="reading-selection-end"><Link href="/?tab=read">Naar Gelezen</Link></p>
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
      {helpOpen && (
        <Dialog title="Sneltoetsen" close={() => setHelpOpen(false)} className="reading-shortcuts-dialog">
          <p className="muted">Op een computer of tablet met toetsenbord, niet tijdens het typen in een veld.</p>
          <table className="reading-shortcuts">
            <tbody>
              {SHORTCUT_HELP.map(({ keys, label }) => (
                <tr key={label}>
                  <th scope="row">
                    {keys.map((key) => (key === "–" ? <span key={key}> – </span> : <kbd key={key}>{key}</kbd>))}
                  </th>
                  <td>{label}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <h3 className="appearance-heading">In een geopend artikel</h3>
          <table className="reading-shortcuts">
            <tbody>
              {READER_SHORTCUT_HELP.map(({ keys, label }) => (
                <tr key={label}>
                  <th scope="row">{keys.map((key) => <kbd key={key}>{key}</kbd>)}</th>
                  <td>{label}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Dialog>
      )}
      {readerId && (
        <ArticleReader
          key={readerId}
          id={readerId}
          close={closeReader}
          next={view === "teletext" ? null : nextStory(items, readerStoryId.current)}
          openNext={(target) => openReader(target.story, target.articleId)}
          error={error}
          onAction={act}
          sport={sportAction(view)}
          onSport={(story, sport) => {
            void markSport(story, sport);
            closeReader();
          }}
          onFeedback={async (story, direction, choice) => {
            if (await feedback(story, direction, choice)) closeReader();
          }}
        />
      )}
    </>
  );
}

type Notice = { text: string; undo?: () => void; compact?: boolean };

function ReadingNotice({
  notice, dismiss,
}: {
  notice: Notice | null;
  dismiss: (shown: Notice) => void;
}) {
  const [leaving, setLeaving] = useState<Notice | null>(null);
  const [hovering, setHovering] = useState(false);
  const [focused, setFocused] = useState(false);
  const onDismiss = useRef(dismiss);
  useEffect(() => {
    onDismiss.current = dismiss;
  }, [dismiss]);
  useEffect(() => {
    if (!notice?.compact || hovering || focused) return;
    let hide: ReturnType<typeof setTimeout>;
    const fade = setTimeout(() => {
      setLeaving(notice);
      hide = setTimeout(() => onDismiss.current(notice), TOAST_FADE_MS);
    }, TOAST_MS);
    return () => {
      clearTimeout(fade);
      clearTimeout(hide);
    };
  }, [notice, hovering, focused]);

  return (
    <div
      className="reading-notice-slot"
      data-compact={notice?.compact || undefined}
      aria-live="polite"
      aria-atomic="true"
      role="status"
    >
      {notice && (
        <p
          className="reading-notice"
          data-leaving={leaving === notice && !hovering && !focused || undefined}
          onMouseEnter={() => { setLeaving(null); setHovering(true); }}
          onMouseLeave={() => setHovering(false)}
          onFocus={() => { setLeaving(null); setFocused(true); }}
          onBlur={(event) => {
            if (!event.currentTarget.contains(event.relatedTarget)) setFocused(false);
          }}
        >
          {notice.text}
          {notice.undo && (
            <button type="button" className="reading-link-button" onClick={() => {
              notice.undo?.();
              setFocused(false);
              setHovering(false);
              dismiss(notice);
            }}>
              {!notice.compact && <Undo2 size={14} aria-hidden="true" />} Ongedaan maken
            </button>
          )}
        </p>
      )}
    </div>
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

type CardMenu = "actions" | "choose" | FeedbackDirection;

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
  onFeedback,
  onSport,
  alwaysShow = null,
  onAlwaysShow,
}: {
  story: Story;
  view: ReadingView;
  lead?: boolean;
  onOpen: (articleId?: string) => void;
  onAction: (action: StoryAction, undo?: StoryAction, openedArticleId?: string) => void;
  onFeedback: (direction: FeedbackDirection, choice: FeedbackChoice) => void;
  onSport: (sport: boolean) => void;
  alwaysShow?: ReturnType<typeof alwaysShowAction>;
  onAlwaysShow?: (action: NonNullable<ReturnType<typeof alwaysShowAction>>) => void;
}) {
  const links = storyLinks(story.sources);
  const [menu, setMenu] = useState<CardMenu | null>(null);
  const titleId = `story-${story.id}`;
  const target = preferredTarget(story);
  const readerTarget = target.mode === "reader" ? target : null;
  const appName = appLabel(target.sourceName);
  const choose = links.length > 1;
  const others = otherSourceCount(story);
  const sport = sportAction(view);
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
          {story.liveblog && (
            <span className="story-live">
              <span aria-hidden="true"> · </span>Liveblog
            </span>
          )}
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
            {sport && (
              <li>
                <button type="button" onClick={() => { close(); onSport(sport.sport); }}>
                  <span>{sport.label}</span>
                  <Trophy size={16} aria-hidden="true" />
                </button>
              </li>
            )}
            {(["more", "less"] as const).map((direction) => {
              const Icon = feedbackIcons[direction];
              return (
                <li key={direction}>
                  <button type="button" onClick={() => setMenu(direction)}>
                    <span>{feedbackLabels[direction]}</span>
                    <Icon size={16} aria-hidden="true" />
                  </button>
                </li>
              );
            })}
            {alwaysShow && onAlwaysShow && (
              <li>
                <button type="button" onClick={() => { close(); onAlwaysShow(alwaysShow); }}>
                  <span>
                    {alwaysShow.label}
                    {alwaysShow.on && <small>Nieuwe artikelen bovenaan Voor jou, tot 7 dagen</small>}
                  </span>
                  <Pin size={16} aria-hidden="true" />
                </button>
              </li>
            )}
          </ul>
        </Dialog>
      )}
      {(menu === "more" || menu === "less") && (
        <FeedbackDialog story={story} direction={menu} close={close} onChoose={(choice) => {
          close();
          onFeedback(menu, choice);
        }} />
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
                      {source.liveblog && <small className="reading-choice-note">Liveblog</small>}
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
                    <span>
                      {source.name}
                      {source.liveblog && <small className="reading-choice-note">Liveblog</small>}
                    </span>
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
  next,
  openNext,
  error,
  onAction,
  onFeedback,
  sport,
  onSport,
}: {
  id: string;
  close: (action?: "read" | "save") => void;
  /** Het volgende verhaal uit de lijst dat in Lezen opent; null aan het eind van de lijst. */
  next: NextStory | null;
  openNext: (target: NextStory) => void;
  error: string;
  onAction: (story: Story, action: StoryAction, undo?: StoryAction) => Promise<Story | undefined>;
  onFeedback: (story: Story, direction: FeedbackDirection, choice: FeedbackChoice) => Promise<void>;
  sport: ReturnType<typeof sportAction>;
  onSport: (story: Story, sport: boolean) => void;
}) {
  const [article, setArticle] = useState<ReadingArticle | null>(null);
  const [fetching, setFetching] = useState(false);
  const [changing, setChanging] = useState(false);
  const [problem, setProblem] = useState("");
  const endRef = useRef<HTMLDivElement>(null);
  const progressRef = useRef<HTMLDivElement>(null);
  const reachedBottomRef = useRef(false);
  const manualUnreadRef = useRef(false);
  const closingRef = useRef(false);
  const address = `/reading/articles/${id}`;
  const openApp = Boolean(article?.opens_externally && !article.body.blocks && !article.body.can_fetch);
  const cover = article ? articleCover(article.image_url, article.body.blocks) : null;
  const onActionRef = useRef(onAction);
  useEffect(() => {
    onActionRef.current = onAction;
  });
  // Verder lezen waar je was: de laatste scrollverhouding en of de tekst echt te lezen was.
  const fractionRef = useRef(0);
  const resumableRef = useRef(false);
  const resumePendingRef = useRef(false);
  const [resume, setResume] = useState<number | null>(null);

  // Leesvoortgang: de balk onder de kop volgt het scrollen, zonder opnieuw te renderen.
  useEffect(() => {
    const bar = progressRef.current;
    const scroller = bar?.closest("dialog");
    if (!bar || !scroller) return;
    let frame = 0;
    const update = () => {
      frame = 0;
      const progress = readingProgress({
        scrollTop: scroller.scrollTop,
        clientHeight: scroller.clientHeight,
        scrollHeight: scroller.scrollHeight,
      });
      bar.style.transform = `scaleX(${progress})`;
      fractionRef.current = progress;
      // Zelf verder gescrold: de knop om naar de vorige plek te springen is dan overbodig.
      if (resumePendingRef.current && progress >= POSITION_MIN) {
        resumePendingRef.current = false;
        setResume(null);
      }
    };
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(update);
    };
    update();
    scroller.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule);
    // Meer tekst (volledige tekst opgehaald, oudere liveblogupdates) verandert de verhouding.
    const body = scroller.querySelector(".invoice-dialog-body");
    const observer = typeof ResizeObserver === "undefined" || !body ? undefined : new ResizeObserver(schedule);
    if (body) observer?.observe(body);
    return () => {
      if (frame) cancelAnimationFrame(frame);
      scroller.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
      observer?.disconnect();
    };
  }, []);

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
        // Een liveblog met oudere tekst wordt bij openen opnieuw opgehaald (nieuwe updates).
        if (detail.body.can_fetch || detail.body.refresh) {
          setFetching(true);
          const result = await api<ReadingArticle>(`${address}/fulltext`, {
            ...send("POST", { force: false, refresh: Boolean(detail.body.refresh) }),
            signal: controller.signal,
          });
          if (!controller.signal.aborted) setArticle((current) => mergeFetchedBody(current, result));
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

  // Verder lezen: na het laden van een gewoon artikel met tekst de bewaarde plek aanbieden, en bij
  // sluiten, doorgaan of wegschakelen (pagehide op iOS) de plek bewaren of vergeten.
  const resumable = Boolean(article && !article.liveblog && hasArticleText(article.body.blocks, problem));
  const readRef = useRef(false);
  useEffect(() => {
    resumableRef.current = resumable;
    readRef.current = Boolean(article?.read);
  }, [resumable, article?.read]);
  const offeredRef = useRef(false);
  useEffect(() => {
    if (!ready || !resumable || offeredRef.current) return;
    offeredRef.current = true;
    const found = resumeFraction(loadPositions(), id, Date.now());
    if (found !== null) {
      resumePendingRef.current = true;
      setResume(found);
    }
  }, [ready, resumable, id]);
  useEffect(() => {
    const store = () => {
      if (!resumableRef.current) return;
      // Niet gescrold terwijl de knop nog stond: de oude plek blijft bewaard.
      if (resumePendingRef.current && fractionRef.current < POSITION_MIN) return;
      // Uitgelezen of als gelezen gemarkeerd: vergeten (1 ligt boven POSITION_MAX).
      savePosition(id, reachedBottomRef.current || readRef.current ? 1 : fractionRef.current);
    };
    window.addEventListener("pagehide", store);
    return () => {
      window.removeEventListener("pagehide", store);
      store();
    };
  }, [id]);

  // Sneltoetsen in de lezer: n volgende verhaal, s Later lezen, m Gelezen (alleen als er geen
  // ander venster boven de lezer open staat).
  const keyRef = useRef<(event: KeyboardEvent) => void>(() => undefined);
  keyRef.current = (event: KeyboardEvent) => {
    if (document.querySelectorAll("dialog[open]").length > 1) return;
    const command = readerCommand(event, event.target);
    if (!command || !article) return;
    if (command.type === "next") {
      if (!next) return;
      event.preventDefault();
      goNext(next);
    } else if (command.type === "save") {
      event.preventDefault();
      void change(article.saved ? "unsave" : "save");
    } else {
      event.preventDefault();
      void change(article.read ? "unread" : "read");
    }
  };
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => keyRef.current(event);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  function jumpToResume() {
    const scroller = progressRef.current?.closest("dialog");
    if (scroller && resume !== null) {
      scroller.scrollTo({ top: resume * (scroller.scrollHeight - scroller.clientHeight) });
    }
    resumePendingRef.current = false;
    setResume(null);
  }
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

  /** Uitgelezen (onderaan, tekst getoond) en nog niet gelezen: dan telt verlaten als gelezen. */
  function finishedReading() {
    return Boolean(
      article && !changing &&
      shouldAutoMarkRead({
        loaded: true,
        // Alleen het openbare deel vóór een betaalmuur is niet uitgelezen.
        textAvailable: hasArticleText(article.body.blocks, problem) && !isPartialText(article.body.blocks),
        read: article.read,
        reachedEnd: reachedBottomRef.current,
        manualUnread: manualUnreadRef.current,
        liveblog: article.liveblog,
      }),
    );
  }

  function handleClose() {
    if (closingRef.current) return;
    closingRef.current = true;
    if (article && finishedReading()) {
      void onAction(article, "read", "unread");
      close("read");
      return;
    }
    close();
  }

  function goNext(target: NextStory) {
    if (closingRef.current) return;
    closingRef.current = true;
    if (article && finishedReading()) void onAction(article, "read", "unread");
    openNext(target);
  }

  async function fetchText() {
    setFetching(true);
    setProblem("");
    try {
      const result = await api<ReadingArticle>(`${address}/fulltext`, send("POST", { force: true }));
      setArticle((current) => mergeFetchedBody(current, result));
    } catch (e) {
      setProblem(errorText(e));
    } finally {
      setFetching(false);
    }
  }

  async function change(action: StoryAction) {
    if (!article || changing || closingRef.current) return;
    if (action === "read" || action === "save") {
      closingRef.current = true;
      void onAction(article, action, action === "read" ? "unread" : "unsave");
      close(action);
      return;
    }
    if (action === "unread") manualUnreadRef.current = true;
    setChanging(true);
    try {
      const updated = await onAction(article, action);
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
      headerExtra={<div ref={progressRef} className="reading-progress" aria-hidden="true" />}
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
              {article.liveblog && <span>Liveblog</span>}
              {article.body.minutes && !article.liveblog && <span>{article.body.minutes} min leestijd</span>}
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
              <ReaderFeedback story={article} disabled={changing}
                onFeedback={(direction, choice) => void onFeedback(article, direction, choice)} />
              {sport && (
                <button type="button" className="desk-secondary" aria-label={sport.label}
                  disabled={changing} onClick={() => onSport(article, sport.sport)}>
                  <Trophy size={15} aria-hidden="true" />
                  <span className="reading-action-label">{sport.label}</span>
                </button>
              )}
              {!openApp && (
                <a className="desk-secondary" href={article.url} target="_blank" rel="noopener noreferrer">
                  <ExternalLink size={15} aria-hidden /> Openen op de site
                </a>
              )}
              <ShareButton title={article.title} url={article.url} />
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
            {resume !== null && (
              <p className="reading-resume">
                <button type="button" className="desk-secondary" onClick={jumpToResume}>
                  <ArrowDown size={16} aria-hidden="true" /> {resumeLabel(resume)}
                </button>
              </p>
            )}
            {cover && <ArticleImage key={cover} src={cover} cover />}
            <div className="reading-article-text">
              {article.body.blocks ? (
                article.liveblog ? (
                  <LiveblogBody blocks={article.body.blocks} refreshing={fetching}
                    stale={staleNotice(article.body)} onRetry={() => void fetchText()} />
                ) : (
                  article.body.blocks.map((block, index) => <ReadBlock key={index} block={block} />)
                )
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
            {next && (
              <nav className="reading-next" aria-label="Volgend artikel">
                <button type="button" className="reading-next-link" onClick={() => goNext(next)}>
                  <span className="reading-next-label">
                    Volgende <ArrowRight size={15} aria-hidden="true" />
                  </span>
                  <span className="reading-next-title">{next.story.title}</span>
                  <span className="reading-next-source">{next.sourceName}</span>
                </button>
              </nav>
            )}
          </>
        )}
      </div>
    </Dialog>
  );
}

/** Delen via het deelmenu van het toestel (iPhone), of de link van de krant kopiëren. */
function ShareButton({ title, url }: { title: string; url: string }) {
  const [method, setMethod] = useState<ShareMethod | null>(null);
  const [status, setStatus] = useState<"" | "copied" | "failed">("");
  useEffect(() => setMethod(shareMethod(navigator)), []);
  useEffect(() => {
    if (!status) return;
    const timer = setTimeout(() => setStatus(""), TOAST_MS);
    return () => clearTimeout(timer);
  }, [status]);
  if (!method) return null;

  async function share() {
    try {
      if (method === "share") {
        await navigator.share({ title, url });
      } else {
        await navigator.clipboard.writeText(url);
        setStatus("copied");
      }
    } catch (e) {
      // Sluiten van het deelmenu is geen fout.
      if (e instanceof DOMException && e.name === "AbortError") return;
      setStatus("failed");
    }
  }

  const label = status === "copied"
    ? "Link gekopieerd"
    : status === "failed"
      ? "Delen lukte niet"
      : method === "share" ? "Delen" : "Link kopiëren";
  return (
    <>
      <button type="button" className="desk-secondary" onClick={() => void share()}>
        {status === "copied" ? <Check size={15} aria-hidden="true" /> : <Share2 size={15} aria-hidden="true" />}
        <span className="reading-action-label">{label}</span>
      </button>
      <span className="sr-only" role="status">
        {status === "copied" ? "Link gekopieerd" : status === "failed" ? "Delen lukte niet" : ""}
      </span>
    </>
  );
}

function CardThumb({ src, lead = false }: { src: string; lead?: boolean }) {
  const [failed, setFailed] = useState(false);
  if (failed) return null;
  return (
    // Images run through Lezen's proxy or public URL without sending a referrer.
    // eslint-disable-next-line @next/next/no-img-element
    <img
      className="story-thumb"
      src={sizedImage(src, lead ? "lead" : "thumb")}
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

/**
 * Een liveblog behapbaar: eerst de intro, dan de updates nieuwste eerst als compacte items (tijd,
 * kop, eerste alinea; de rest achter "Lees verder"). Standaard vijf updates, daarna "Oudere updates
 * tonen". Zijn de updates niet te scheiden, dan de gewone tekst ingekort met "Alles tonen".
 */
function LiveblogBody({ blocks, refreshing, stale, onRetry }: {
  blocks: ArticleBlock[];
  refreshing: boolean;
  /** Melding als het bijwerken mislukte (staleNotice), anders null. */
  stale: string | null;
  onRetry: () => void;
}) {
  const layout = useMemo(() => liveblogLayout(blocks), [blocks]);
  const [shown, setShown] = useState(LIVE_VISIBLE);
  const [all, setAll] = useState(false);
  const warning = stale && !refreshing && (
    <p className="liveblog-stale">
      <span>{stale}</span>
      <button type="button" className="desk-secondary" onClick={onRetry}>
        <RefreshCw size={15} aria-hidden="true" /> Opnieuw proberen
      </button>
    </p>
  );
  if (layout.kind === "plain") {
    return (
      <>
        {warning}
        {(all ? blocks.filter((block) => block.type !== "time") : layout.visible).map((block, index) => (
          <ReadBlock key={index} block={block} />
        ))}
        {!all && layout.hidden > 0 && (
          <button type="button" className="desk-secondary liveblog-more" onClick={() => setAll(true)}>
            Alles tonen
          </button>
        )}
      </>
    );
  }
  const visible = layout.updates.slice(0, shown);
  const older = layout.updates.length - visible.length;
  return (
    <>
      {layout.intro.map((block, index) => <ReadBlock key={`intro-${index}`} block={block} />)}
      <section className="liveblog" aria-label="Updates van het liveblog">
        {warning}
        <p className="liveblog-heading" role={refreshing ? "status" : undefined}>
          {refreshing ? "Nieuwe updates ophalen…" : `${layout.updates.length} updates, nieuwste eerst`}
        </p>
        <ol className="liveblog-updates">
          {visible.map((update, index) => <LiveItem key={`${update.at ?? update.text}-${index}`} update={update} />)}
        </ol>
        {older > 0 && (
          <button type="button" className="desk-secondary liveblog-more"
            onClick={() => setShown((count) => count + LIVE_STEP)}>
            Oudere updates tonen ({older})
          </button>
        )}
      </section>
    </>
  );
}

function LiveItem({ update }: { update: LiveUpdate }) {
  const [open, setOpen] = useState(false);
  const time = liveTime(update);
  return (
    <li className="liveblog-update">
      {time && <time className="liveblog-time" dateTime={update.at ?? undefined}>{time}</time>}
      {update.title && <h3 className="liveblog-title">{update.title}</h3>}
      {update.lead && <ReadBlock block={update.lead} />}
      {open && update.rest.map((block, index) => <ReadBlock key={index} block={block} />)}
      {update.rest.length > 0 && (
        <button type="button" className="liveblog-toggle" aria-expanded={open}
          onClick={() => setOpen((value) => !value)}>
          {open ? "Minder tonen" : "Lees verder"}
        </button>
      )}
    </li>
  );
}

function ReadBlock({ block }: { block: ArticleBlock }) {
  switch (block.type) {
    case "time": {
      const time = liveTime({ text: block.text, at: block.at ?? null });
      return time ? <p className="liveblog-time">{time}</p> : null;
    }
    case "paywall":
      return (
        <p className="muted reading-paywall-note" role="note">
          De rest van dit artikel staat achter de betaalmuur. Lees verder met Openen op de site.
        </p>
      );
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

function FeedbackDialog({
  story, direction, close, onChoose,
}: {
  story: Story;
  direction: FeedbackDirection;
  close: () => void;
  onChoose: (choice: FeedbackChoice) => void;
}) {
  const topics = story.less_topics ?? [];
  return (
    <Dialog title={feedbackLabels[direction]} close={close} className="reading-choice-dialog">
      {topics.length === 0 && <p className="muted">Geen onderwerpen beschikbaar.</p>}
      <ul className="reading-choice-list">
        {topics.map((topic) => (
          <li key={topic}>
            <button type="button" onClick={() => onChoose({ target: "topic", topic })}>
              {topic}
            </button>
          </li>
        ))}
        {direction === "less" && (
          <li>
            <button type="button" onClick={() => onChoose({ target: "story" })}>
              Dit verhaal
            </button>
          </li>
        )}
      </ul>
    </Dialog>
  );
}

function ReaderFeedback({
  story,
  disabled,
  onFeedback,
}: {
  story: Story;
  disabled: boolean;
  onFeedback: (direction: FeedbackDirection, choice: FeedbackChoice) => void;
}) {
  const [direction, setDirection] = useState<FeedbackDirection | null>(null);
  return (
    <>
      {(["more", "less"] as const).map((value) => {
        const Icon = feedbackIcons[value];
        return (
          <button key={value} type="button" className="desk-secondary" aria-label={feedbackLabels[value]}
            aria-haspopup="dialog" disabled={disabled} onClick={() => setDirection(value)}>
            <Icon size={15} aria-hidden="true" />
            <span className="reading-action-label">{feedbackLabels[value]}</span>
          </button>
        );
      })}
      {direction && (
        <FeedbackDialog story={story} direction={direction} close={() => setDirection(null)}
          onChoose={(choice) => {
            setDirection(null);
            onFeedback(direction, choice);
          }} />
      )}
    </>
  );
}
