"use client";
import { useEffect, useRef, useState } from "react";
import {
  BookmarkCheck,
  BookmarkPlus,
  Check,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  FileText,
  List,
} from "lucide-react";
import {
  TELETEXT_INDEX,
  ago,
  appLabel,
  berichten,
  briefParagraphs,
  preferredTarget,
  teletextClock,
  teletextNeighbours,
  teletextPage,
  type Story,
  type StoryAction,
} from "@/lib/reading";

type Mode = "headlines" | "brief";

const MODES: [Mode, string][] = [
  ["headlines", `Koppen (${TELETEXT_INDEX})`],
  ["brief", "Kort nieuws"],
];

/** Namen van alle bronnen van een verhaal, zonder dubbelen: "NOS, de Volkskrant". */
function reportedBy(story: Story): string {
  const names = story.sources.map((source) => source.name);
  return [...new Set(names.length ? names : [story.source_name])].join(", ");
}

function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName);
}

/**
 * Lezen op de Teletekst-manier: pagina 101 met de belangrijkste koppen (of alle koppen met het
 * korte stuk eronder), en per verhaal een eigen pagina (102 t/m 116) met bladerbalk. Alleen de
 * belangrijkste verhalen komen hier; de server kiest en rangschikt ze.
 */
export function TeletextView({
  items,
  readerOpen,
  onOpenReader,
  onAction,
}: {
  items: Story[];
  /** Zolang de artikeldialoog open is, doen de pijltoetsen hier niets. */
  readerOpen: boolean;
  onOpenReader: (story: Story, articleId?: string) => void;
  onAction: (story: Story, action: StoryAction) => void;
}) {
  const [mode, setMode] = useState<Mode>("headlines");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [now, setNow] = useState(() => new Date());
  const pageRef = useRef<HTMLElement>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const lastOpened = useRef<string | null>(null);

  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), 30_000);
    return () => clearInterval(timer);
  }, []);

  const index = selectedId ? items.findIndex((item) => item.id === selectedId) : -1;
  const story = index >= 0 ? items[index] : null;
  const { previous, next } = story ? teletextNeighbours(items, story.id) : { previous: null, next: null };

  function show(target: Story | null) {
    if (target) lastOpened.current = target.id;
    setSelectedId(target?.id ?? null);
  }

  // Toetsenbord: pijltjes bladeren, Escape gaat terug naar 101.
  useEffect(() => {
    if (!story || readerOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || isTyping(event.target))
        return;
      if (event.key === "ArrowLeft" && previous) {
        event.preventDefault();
        show(previous);
      } else if (event.key === "ArrowRight" && next) {
        event.preventDefault();
        show(next);
      } else if (event.key === "Escape") {
        event.preventDefault();
        show(null);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  // Een nieuwe pagina begint bovenaan met de focus op de kop; terug op 101 staat de focus op de laatste kop.
  useEffect(() => {
    if (story) {
      pageRef.current?.focus({ preventScroll: true });
      pageRef.current?.scrollIntoView({ block: "start" });
    } else if (lastOpened.current) {
      const row = rootRef.current?.querySelector<HTMLElement>(`[data-story="${lastOpened.current}"]`);
      row?.focus({ preventScroll: false });
    }
  }, [story?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  if (story) {
    const paragraphs = briefParagraphs(story.brief);
    const number = teletextPage(story, index);
    const hours = story.published_at;
    const target = preferredTarget(story);
    return (
      <div className="tt" ref={rootRef}>
        <article ref={pageRef} className="tt-page-view" tabIndex={-1} aria-labelledby="tt-page-title">
          <div className="tt-bar">
            <span className="tt-num">{number}</span>
            <span className="tt-title">{(story.section || story.source_name).toUpperCase()}</span>
            <time className="tt-clock" dateTime={hours}>
              {ago(hours, now)}
            </time>
          </div>
          <div className="tt-page-body">
            <h2 id="tt-page-title" className="tt-headline">
              {story.title}
            </h2>
            {paragraphs.length ? (
              paragraphs.map((text, i) => (
                <p key={i} className="tt-brief">
                  {text}
                </p>
              ))
            ) : (
              <p className="tt-brief tt-brief-empty">
                De bron gaf geen samenvatting. Open het volledige artikel om verder te lezen.
              </p>
            )}
            <p className="tt-sources">
              <span>Gemeld door: </span>
              {reportedBy(story)}
            </p>
            {target.mode === "external" && (
              <p className="tt-external">
                Het volledige artikel opent in de eigen app of browser van {target.sourceName}.
              </p>
            )}
            {story.reasons.length > 0 && (
              <ul className="tt-reasons" aria-label="Waarom dit belangrijk is">
                {story.reasons.map((reason) => (
                  <li key={reason}>{reason}</li>
                ))}
              </ul>
            )}
            <div className="tt-actions">
              {target.mode === "external" ? (
                <a
                  className="tt-primary"
                  href={target.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  onClick={() => onAction(story, "open")}
                >
                  <ExternalLink size={16} aria-hidden="true" /> Open in app ({appLabel(target.sourceName)})
                </a>
              ) : (
                <button
                  type="button"
                  className="tt-primary"
                  aria-haspopup="dialog"
                  onClick={() => onOpenReader(story, target.articleId)}
                >
                  <FileText size={16} aria-hidden="true" /> Volledig artikel
                  {target.viaOther ? ` (${target.sourceName})` : ""}
                </button>
              )}
              <button
                type="button"
                className="tt-secondary"
                aria-pressed={story.saved}
                onClick={() => onAction(story, story.saved ? "unsave" : "save")}
              >
                {story.saved ? (
                  <BookmarkCheck size={16} aria-hidden="true" />
                ) : (
                  <BookmarkPlus size={16} aria-hidden="true" />
                )}
                {story.saved ? "Bewaard" : "Later lezen"}
              </button>
              <button
                type="button"
                className="tt-secondary"
                aria-pressed={story.read}
                onClick={() => onAction(story, story.read ? "unread" : "read")}
              >
                <Check size={16} aria-hidden="true" /> {story.read ? "Gelezen" : "Markeer gelezen"}
              </button>
            </div>
          </div>
        </article>
        <nav className="tt-browse" aria-label="Teletekst bladeren">
          <button type="button" onClick={() => show(null)}>
            <List size={16} aria-hidden="true" />
            <span>
              <span className="tt-browse-num">{TELETEXT_INDEX}</span> Overzicht
            </span>
          </button>
          <button type="button" disabled={!previous} onClick={() => show(previous)}>
            <ChevronLeft size={16} aria-hidden="true" /> Vorige
          </button>
          <button type="button" disabled={!next} onClick={() => show(next)}>
            Volgende <ChevronRight size={16} aria-hidden="true" />
          </button>
        </nav>
      </div>
    );
  }

  return (
    <div className="tt" ref={rootRef}>
      <section aria-labelledby="tt-index-title">
        <div className="tt-bar">
          <span className="tt-num">{TELETEXT_INDEX}</span>
          <h2 id="tt-index-title" className="tt-title">
            TELETEKST
          </h2>
          <time className="tt-clock" dateTime={now.toISOString()}>
            {teletextClock(now)}
          </time>
          <span className="tt-count">{berichten(items.length)}</span>
        </div>
        <div className="tt-modes" role="group" aria-label="Weergave van Teletekst">
          {MODES.map(([id, label]) => (
            <button key={id} type="button" aria-pressed={mode === id} onClick={() => setMode(id)}>
              {label}
            </button>
          ))}
        </div>
        <ol className={`tt-list ${mode === "brief" ? "is-brief" : ""}`.trim()}>
          {items.map((item, position) => {
            const number = teletextPage(item, position);
            const paragraphs = mode === "brief" ? briefParagraphs(item.brief, 4) : [];
            return (
              <li key={item.id} className={item.read ? "is-read" : undefined}>
                <button
                  type="button"
                  className="tt-row"
                  data-story={item.id}
                  onClick={() => show(item)}
                >
                  <span className="tt-row-text">
                    <span className="tt-row-title">{item.title}</span>
                    <span className="tt-row-meta">
                      {item.source_name} · {ago(item.published_at, now)}
                      {item.read && <span> · gelezen</span>}
                    </span>
                  </span>
                  <span className="tt-page">
                    <span className="sr-only">Pagina </span>
                    {number}
                  </span>
                </button>
                {mode === "brief" && (
                  <div className="tt-row-brief">
                    {paragraphs.length ? (
                      paragraphs.map((text, i) => <p key={i}>{text}</p>)
                    ) : (
                      <p className="tt-brief-empty">De bron gaf geen samenvatting.</p>
                    )}
                  </div>
                )}
              </li>
            );
          })}
        </ol>
      </section>
    </div>
  );
}
