"use client";
import { BookmarkCheck, BookmarkPlus, Check } from "lucide-react";
import { ago, sourceLine, type Recommendations, type Story, type StoryAction } from "@/lib/reading";

export const SUGGESTIONS_TITLE = "Voorgesteld op basis van wat je las";
export const SUGGESTIONS_HINT = "Lees of bewaar een paar artikelen; daarna doet Lezen hier voorstellen.";

/** "energie", "energie en wonen", "energie, wonen en klimaat". */
function listed(topics: string[]): string {
  if (topics.length < 2) return topics.join("");
  return `${topics.slice(0, -1).join(", ")} en ${topics[topics.length - 1]}`;
}

/**
 * Bovenaan Voor jou: ongelezen verhalen die aansluiten bij wat de eigenaar las, opende of
 * bewaarde, elk met de concrete reden. Zonder leesgeschiedenis staat er alleen één korte regel.
 */
export function ReadingSuggestions({
  suggestions,
  onOpen,
  onAction,
}: {
  suggestions: Recommendations;
  onOpen: (story: Story) => void;
  onAction: (story: Story, action: StoryAction, undo?: StoryAction) => void;
}) {
  if (!suggestions.items.length) {
    return suggestions.based_on === 0 ? (
      <p className="muted reading-suggest-hint">{SUGGESTIONS_HINT}</p>
    ) : null;
  }
  return (
    <section className="reading-suggest" aria-labelledby="reading-suggest-title">
      <h2 id="reading-suggest-title">{SUGGESTIONS_TITLE}</h2>
      {suggestions.topics.length > 0 && (
        <p className="muted reading-suggest-topics">
          Je las veel over {listed(suggestions.topics.slice(0, 3))}.
        </p>
      )}
      <ol className="reading-suggest-list">
        {suggestions.items.map((story) => (
          <li key={story.id}>
            <SuggestionCard story={story} onOpen={onOpen} onAction={onAction} />
          </li>
        ))}
      </ol>
    </section>
  );
}

function SuggestionCard({
  story,
  onOpen,
  onAction,
}: {
  story: Story;
  onOpen: (story: Story) => void;
  onAction: (story: Story, action: StoryAction, undo?: StoryAction) => void;
}) {
  const titleId = `suggest-${story.id}`;
  return (
    <article className="reading-suggest-card" aria-labelledby={titleId}>
      <p className="reading-meta">
        <span className="reading-source">{sourceLine(story)}</span>
        <span aria-hidden="true">·</span>
        <time dateTime={story.published_at}>{ago(story.published_at)}</time>
      </p>
      <h3 id={titleId} className="reading-title">
        <button type="button" aria-haspopup="dialog" onClick={() => onOpen(story)}>
          {story.title}
        </button>
      </h3>
      {story.recommendation_reason && (
        <p className="reading-suggest-reason">{story.recommendation_reason}</p>
      )}
      <div className="reading-actions">
        <button type="button" className="desk-secondary" aria-haspopup="dialog" onClick={() => onOpen(story)}>
          Lezen
        </button>
        <button
          type="button"
          className="desk-secondary"
          aria-pressed={story.saved}
          aria-label="Later lezen"
          onClick={() => (story.saved ? onAction(story, "unsave", "save") : onAction(story, "save", "unsave"))}
        >
          {story.saved ? <BookmarkCheck size={15} aria-hidden="true" /> : <BookmarkPlus size={15} aria-hidden="true" />}
          <span className="reading-action-label">{story.saved ? "Bewaard" : "Later lezen"}</span>
        </button>
        <button
          type="button"
          className="desk-secondary"
          aria-pressed={story.read}
          aria-label="Gelezen"
          onClick={() => (story.read ? onAction(story, "unread") : onAction(story, "read", "unread"))}
        >
          <Check size={15} aria-hidden="true" />
          <span className="reading-action-label">{story.read ? "Gelezen" : "Markeer gelezen"}</span>
        </button>
      </div>
    </article>
  );
}
