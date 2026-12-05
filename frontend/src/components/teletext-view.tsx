"use client";
import { useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type TouchEvent } from "react";
import {
  TELETEXT_INDEX,
  appLabel,
  berichten,
  briefParagraphs,
  parseTeletextPage,
  preferredTarget,
  teletextClock,
  teletextIndexLines,
  teletextPages,
  teletextStep,
  type Story,
  type StoryAction,
} from "@/lib/reading";

/** Namen van alle bronnen van een verhaal, zonder dubbelen: "NOS, de Volkskrant". */
function reportedBy(story: Story): string {
  const names = story.sources.map((source) => source.name);
  return [...new Set(names.length ? names : [story.source_name])].join(", ");
}

function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName);
}

/** Minimale veegafstand in px; een veeg moet duidelijk meer zijwaarts dan verticaal gaan. */
const SWIPE = 56;

/** Eén kop op 101: titel in wit (gelezen in cyaan), stippels en paginanummer in geel. */
function IndexLines({ title, page }: { title: string; page: number }) {
  const lines = teletextIndexLines(title, page);
  return (
    <>
      {lines.map((line, i) => {
        const last = line.match(/^(.*?)(\.{2,})(\d{3}) $/);
        if (i < lines.length - 1 || !last) {
          return (
            <span key={i} className="tt-line" aria-hidden="true">
              <span className="tt-title-text">{line}</span>
            </span>
          );
        }
        return (
          <span key={i} className="tt-line" aria-hidden="true">
            <span className="tt-title-text">{last[1]}</span>
            <span className="tt-dots">{last[2]}</span>
            <span className="tt-num">{last[3]}</span>{" "}
          </span>
        );
      })}
    </>
  );
}

/**
 * Lezen op de Teletekst-manier: een zwart scherm van 40 tekens breed in een teletekstletter, met
 * kopregel (P101, datum en tijd), een blauwe balk, op 101 de koppen met stippels naar het
 * paginanummer en per verhaal een eigen pagina (102 t/m 116) met de korte samenvatting.
 * Onderaan de vier fastext-knoppen (rood, groen, geel, cyaan). Bedienen kan met een getypt
 * paginanummer, cijfertoetsen, pijltoetsen en veegbewegingen.
 */
export function TeletextView({
  items,
  readerOpen,
  onOpenReader,
  onAction,
}: {
  items: Story[];
  /** Zolang de artikeldialoog open is, doen de toetsen hier niets. */
  readerOpen: boolean;
  onOpenReader: (story: Story, articleId?: string) => void;
  onAction: (story: Story, action: StoryAction) => void;
}) {
  const pages = teletextPages(items);
  const [current, setCurrent] = useState(TELETEXT_INDEX);
  const [typed, setTyped] = useState<string | null>(null);
  const [missing, setMissing] = useState<number | null>(null);
  const [now, setNow] = useState(() => new Date());
  const screenRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const lastOpened = useRef<number | null>(null);
  const touch = useRef<{ x: number; y: number } | null>(null);

  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), 30_000);
    return () => clearInterval(timer);
  }, []);

  const position = pages.indexOf(current);
  const story = position > 0 ? items[position - 1] : null;

  function go(page: number) {
    setTyped(null);
    if (!pages.includes(page)) {
      setMissing(page);
      return;
    }
    setMissing(null);
    if (page !== TELETEXT_INDEX) lastOpened.current = page;
    setCurrent(page);
  }
  const step = (delta: 1 | -1) => go(teletextStep(pages, current, delta));

  function typeDigit(digit: string) {
    const next = `${typed ?? ""}${digit}`.slice(-3);
    if (next.length === 3) {
      const page = parseTeletextPage(next);
      if (page) go(page);
      else {
        setTyped(null);
        setMissing(Number(next));
      }
    } else setTyped(next);
  }

  // Toetsenbord: cijfers typen een paginanummer, pijltjes bladeren, Escape gaat naar 101.
  useEffect(() => {
    if (readerOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || isTyping(event.target))
        return;
      if (/^[0-9]$/.test(event.key)) {
        event.preventDefault();
        typeDigit(event.key);
      } else if (event.key === "ArrowLeft") {
        event.preventDefault();
        step(-1);
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        step(1);
      } else if (event.key === "Escape" && current !== TELETEXT_INDEX) {
        event.preventDefault();
        go(TELETEXT_INDEX);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  // Een nieuwe pagina begint bovenaan; terug op 101 staat de focus op de laatst geopende kop.
  const firstRender = useRef(true);
  useEffect(() => {
    if (firstRender.current) {
      firstRender.current = false;
      return;
    }
    const screen = screenRef.current;
    if (!screen) return;
    if (screen.getBoundingClientRect().top < 0) screen.scrollIntoView({ block: "start" });
    const active = document.activeElement;
    const keepFocus = active instanceof HTMLElement && (active === inputRef.current || active.closest(".tt-fastext"));
    if (keepFocus) return;
    if (current === TELETEXT_INDEX && lastOpened.current) {
      screen.querySelector<HTMLElement>(`[data-page="${lastOpened.current}"]`)?.focus({ preventScroll: true });
    } else {
      screen.focus({ preventScroll: true });
    }
  }, [current]);

  function onInputKey(event: ReactKeyboardEvent<HTMLInputElement>) {
    if (event.key === "Enter") {
      event.preventDefault();
      const page = parseTeletextPage(event.currentTarget.value);
      if (page) go(page);
      else setMissing(Number(event.currentTarget.value) || null);
    } else if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      event.preventDefault();
      step(event.key === "ArrowLeft" ? -1 : 1);
    } else if (event.key === "Escape") {
      setTyped(null);
      event.currentTarget.blur();
    }
  }

  function onTouchEnd(event: TouchEvent) {
    const start = touch.current;
    touch.current = null;
    const end = event.changedTouches[0];
    if (!start || !end) return;
    const dx = end.clientX - start.x;
    const dy = end.clientY - start.y;
    if (Math.abs(dx) >= SWIPE && Math.abs(dx) > Math.abs(dy) * 1.5) step(dx < 0 ? 1 : -1);
  }

  const target = story ? preferredTarget(story) : null;
  const paragraphs = story ? briefParagraphs(story.brief) : [];
  const barText = story ? (story.section || "Nieuws").toUpperCase() : "NIEUWS";

  return (
    <div className="tt">
      <div
        ref={screenRef}
        className="tt-screen"
        tabIndex={-1}
        aria-label={`Teletekst pagina ${current}`}
        role="region"
        onTouchStart={(event) => {
          const t = event.touches[0];
          touch.current = t && event.touches.length === 1 ? { x: t.clientX, y: t.clientY } : null;
        }}
        onTouchEnd={onTouchEnd}
      >
        <div className="tt-head">
          <label className="tt-page-label">
            <span aria-hidden="true">P</span>
            <span className="sr-only">Paginanummer, typ drie cijfers</span>
            <input
              ref={inputRef}
              className="tt-page-input"
              type="text"
              inputMode="numeric"
              pattern="[0-9]*"
              maxLength={3}
              autoComplete="off"
              enterKeyHint="go"
              value={typed ?? String(current)}
              onFocus={(event) => event.currentTarget.select()}
              onChange={(event) => {
                const digits = event.currentTarget.value.replace(/\D/g, "").slice(0, 3);
                if (digits.length === 3) {
                  const page = parseTeletextPage(digits);
                  if (page) go(page);
                  else {
                    setTyped(null);
                    setMissing(Number(digits));
                  }
                } else setTyped(digits);
              }}
              onBlur={() => setTyped(null)}
              onKeyDown={onInputKey}
            />
          </label>
          <span className="tt-head-name">Teletekst</span>
          <time className="tt-head-clock" dateTime={now.toISOString()}>
            {teletextClock(now)}
          </time>
        </div>
        <div className="tt-bar">
          <span>{` ${barText}`}</span>
          <span className="tt-bar-side">{story ? `${position}/${pages.length - 1} ` : `${berichten(items.length)} `}</span>
        </div>
        {missing !== null && (
          <p className="tt-missing" role="status">
            {` Pagina ${missing} bestaat niet.`}
          </p>
        )}

        {story && target ? (
          <article className="tt-article" aria-labelledby="tt-page-title">
            <h2 id="tt-page-title" className="tt-headline">
              {story.title}
            </h2>
            {paragraphs.length ? (
              paragraphs.map((text, i) => (
                <p key={i} className="tt-text">
                  {text}
                </p>
              ))
            ) : (
              <p className="tt-text">De bron gaf geen samenvatting. Open het volledige artikel om verder te lezen.</p>
            )}
            <p className="tt-sources">Bron: {reportedBy(story)}</p>
            {target.mode === "external" && (
              <p className="tt-note">Het artikel opent in de app of browser van {target.sourceName}.</p>
            )}
            <div className="tt-actions">
              {target.mode === "external" ? (
                <a
                  className="tt-action is-green"
                  href={target.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  onClick={() => onAction(story, "open")}
                >
                  {`> Open in ${appLabel(target.sourceName)}`}
                </a>
              ) : (
                <button
                  type="button"
                  className="tt-action is-green"
                  aria-haspopup="dialog"
                  onClick={() => onOpenReader(story, target.articleId)}
                >
                  {`> Volledig artikel${target.viaOther ? ` (${target.sourceName})` : ""}`}
                </button>
              )}
              <button
                type="button"
                className="tt-action is-magenta"
                onClick={() => onAction(story, story.saved ? "unsave" : "save")}
              >
                {story.saved ? "> Uit Later lezen" : "> Later lezen"}
              </button>
              <button
                type="button"
                className="tt-action is-cyan"
                onClick={() => onAction(story, story.read ? "unread" : "read")}
              >
                {story.read ? "> Markeer ongelezen" : "> Markeer gelezen"}
              </button>
            </div>
          </article>
        ) : (
          <section aria-labelledby="tt-index-title">
            <h2 id="tt-index-title" className="sr-only">
              Pagina {TELETEXT_INDEX}: de belangrijkste koppen
            </h2>
            <ol className="tt-index">
              {items.map((item, i) => {
                const page = pages[i + 1];
                return (
                  <li key={item.id} className={item.read ? "is-read" : undefined}>
                    <button type="button" className="tt-index-row" data-page={page} onClick={() => go(page)}>
                      <IndexLines title={item.title} page={page} />
                      <span className="sr-only">
                        {item.title}, pagina {page}
                        {item.read ? ", gelezen" : ""}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ol>
          </section>
        )}
      </div>
      <nav className="tt-fastext" aria-label="Teletekst bladeren">
        <button type="button" className="is-red" onClick={() => step(-1)}>
          Vorige
        </button>
        <button type="button" className="is-green" onClick={() => step(1)}>
          Volgende
        </button>
        <button type="button" className="is-yellow" onClick={() => go(TELETEXT_INDEX)}>
          Index
        </button>
        {story && target ? (
          target.mode === "external" ? (
            <a className="is-cyan" href={target.url} target="_blank" rel="noopener noreferrer"
              onClick={() => onAction(story, "open")}>
              Artikel
            </a>
          ) : (
            <button type="button" className="is-cyan" aria-haspopup="dialog"
              onClick={() => onOpenReader(story, target.articleId)}>
              Artikel
            </button>
          )
        ) : (
          <button type="button" className="is-cyan" disabled={pages.length < 2} onClick={() => go(pages[1])}>
            Nieuws
          </button>
        )}
      </nav>
    </div>
  );
}
