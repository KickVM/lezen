"""Explainable ranking for "Voor jou" and learning from what the owner reads.

A story (one or more articles about the same news) gets points for personal interest
(own interests, learned weights per source, section and topic) and for quality and
importance (covered by several newspapers, high in a feed, background or analysis,
from a source the owner subscribes to). The total fades with age. Every bonus that
counts has a short Dutch reason, so the owner can see why something is at the top.
There is no language model on the server; everything here is plain arithmetic.
"""

import math
from datetime import UTC, timedelta

from app.reading.text import fold, term_matches, title_tokens

HALF_LIFE_HOURS = 18
LONG_HALF_LIFE_HOURS = 36
TELETEXT_HALF_LIFE_HOURS = 10
TELETEXT_URL_PREFIX = "https://nos.nl/teletekst#"
WEIGHT_LIMIT = 5.0
MAX_WEIGHTS = 400
FRONT_SECTIONS = {"voorpagina", "home", "homepage", "top", "headlines", "frontpage"}
LEARN = {
    # action: (source, section, each topic)
    "open": (0.35, 0.25, 0.22),
    "save": (0.65, 0.45, 0.35),
    "read": (0.3, 0.22, 0.25),
    "hide": (-0.25, -0.2, -0.15),
}
LESS = -1.5


def source_key(source_id):
    return f"source:{source_id}"


def section_key(section):
    return f"section:{fold(section).strip()[:60]}"


def topic_key(topic):
    return f"topic:{fold(topic).strip()[:60]}"


def keys_for(article):
    source = [source_key(article.source_id)] if article.source_id else []
    section = [section_key(article.section)] if (article.section or "").strip() else []
    topics = [topic_key(t) for t in (article.topics or [])[:5] if str(t).strip()]
    return source, section, topics


def _bounded(weights):
    weights = {k: round(max(-WEIGHT_LIMIT, min(WEIGHT_LIMIT, v)), 3) for k, v in weights.items()}
    weights = {k: v for k, v in weights.items() if abs(v) >= 0.01}
    if len(weights) > MAX_WEIGHTS:
        kept = sorted(weights.items(), key=lambda kv: abs(kv[1]), reverse=True)[:MAX_WEIGHTS]
        weights = dict(kept)
    return weights


def learn(weights, article, action):
    """New weights after the owner opened, saved, read or hid an article."""
    deltas = LEARN.get(action)
    if not deltas:
        return dict(weights or {})
    result = dict(weights or {})
    for keys, delta in zip(keys_for(article), deltas, strict=True):
        for key in keys:
            result[key] = result.get(key, 0.0) + delta
    return _bounded(result)


def less(weights, article, target, topic=None):
    """'Minder hiervan' for the source, the section or one topic of an article."""
    source, section, topics = keys_for(article)
    if target == "source":
        keys = source
    elif target == "section":
        keys = section
    else:
        wanted = topic_key(topic) if topic else (topics[0] if topics else None)
        keys = [wanted] if wanted else []
    result = dict(weights or {})
    for key in keys:
        result[key] = min(result.get(key, 0.0), 0.0) + LESS
    return _bounded(result)


def aware(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def story_names(articles):
    """The distinct names of the sources that carry this story."""
    names = {a.source_name for a in articles}
    for article in articles:
        names.update(item.get("name", "") for item in (article.also or []))
    names.discard("")
    return names


def story_haystack(articles):
    lead = articles[0]
    return fold(
        " ".join(
            [a.title for a in articles]
            + [lead.summary or "", lead.section or ""]
            + [str(t) for t in lead.topics or []]
        )
    )


def score_story(articles, profile, subscribed, now):
    """{"score", "reasons", "muted"} for a story; ``articles`` all share one story_key."""
    lead = articles[0]
    weights = (profile.weights if profile else None) or {}
    interests = (profile.interests if profile else None) or []
    muted_terms = (profile.muted if profile else None) or []
    names = story_names(articles)
    haystack = story_haystack(articles)
    reasons = []  # (points, text)
    total = 0.0

    count = len(names)
    if count >= 2:
        points = 1.2 * math.log2(count)
        total += points
        reasons.append((points, f"Bij {count} kranten"))

    matched = [term for term in interests if term_matches(term, haystack)]
    if matched:
        points = 1.8 + 0.6 * (min(len(matched), 3) - 1)
        total += points
        reasons.append((points, "Past bij: " + ", ".join(matched[:3])))
    muted = any(term_matches(term, haystack) for term in muted_terms)

    source_weight = max(
        (weights.get(source_key(a.source_id), 0.0) for a in articles if a.source_id), default=0.0
    )
    total += 0.5 * source_weight
    if source_weight >= 0.7:
        reasons.append((0.5 * source_weight, "Van een bron die je vaak leest"))
    section = (lead.section or "").strip()
    section_weight = weights.get(section_key(section), 0.0) if section else 0.0
    total += 0.4 * section_weight
    if section_weight >= 0.6:
        reasons.append((0.4 * section_weight, f"Je leest vaak {section}"))
    topic_weights = sorted(
        ((weights.get(topic_key(t), 0.0), str(t)) for t in (lead.topics or [])[:8]),
        reverse=True,
    )
    positive = [tw for tw in topic_weights if tw[0] > 0][:3]
    negative = sum(w for w, _ in topic_weights if w < 0)
    topic_points = 0.35 * sum(w for w, _ in positive) + 0.35 * negative
    total += topic_points
    if positive and positive[0][0] >= 0.45:
        reasons.append((0.35 * positive[0][0], f"Je leest vaak over {positive[0][1]}"))

    best = min(articles, key=lambda a: a.position)
    if best.position <= 2:
        points = (0.8, 0.5, 0.3)[best.position]
        total += points
        reasons.append((points, f"Bovenaan bij {best.source_name}"))
    if any(fold(a.section).strip() in FRONT_SECTIONS for a in articles):
        total += 0.3
    # The real length counts once the full text is known (about 1200 words or more).
    long_read = any(a.long_read or (getattr(a, "body_words", None) or 0) >= 1200 for a in articles)
    if long_read:
        total += 0.6
        reasons.append((0.6, "Achtergrond of analyse"))
    if any(a.source_id in subscribed for a in articles):
        total += 0.5
        reasons.append((0.5, "Uit je abonnement"))
    if any(getattr(a, "body_status", None) == "full" for a in articles):
        total += 0.25  # readable in Lezen itself; small, no reason of its own

    newest = max(aware(a.published_at) for a in articles)
    hours = max(0.0, (now - newest).total_seconds() / 3600)
    if hours < 2:
        total += 0.3
        reasons.append((0.3, "Net verschenen"))
    half_life = LONG_HALF_LIFE_HOURS if long_read else HALF_LIFE_HOURS
    decay = 0.5 ** (hours / half_life)
    value = max(0.1, 1.0 + total) * decay
    if muted:
        value *= 0.05
    reasons.sort(key=lambda r: r[0], reverse=True)
    return {
        "score": round(value, 4),
        "reasons": [text for points, text in reasons if points >= 0.3][:3],
        "muted": muted,
    }


def is_teletext_article(article):
    url = getattr(article, "url", None) or ""
    return url.startswith(TELETEXT_URL_PREFIX) or fold(article.section).strip() == "teletekst"


def score_teletext(articles, profile, subscribed, now):
    """News importance of a story for the Teletekst view.

    Returns {"score", "reasons", "muted", "important"}. Unlike ``score_story`` this is about
    what is news, not about taste: several newspapers, NOS Teletekst, the top of a feed and
    front-page sections count most. Own interests give a small bonus; muted terms exclude the
    story. ``important`` is true only for stories that are really big or clearly placed high.
    """
    interests = (profile.interests if profile else None) or []
    muted_terms = (profile.muted if profile else None) or []
    haystack = story_haystack(articles)
    reasons = []  # (points, text)
    total = 0.0

    count = len(story_names(articles))
    if count >= 2:
        points = 1.5 * math.log2(count) + 0.5
        total += points
        reasons.append((points, f"Bij {count} kranten"))

    teletext = any(is_teletext_article(a) for a in articles)
    if teletext:
        total += 2.0
        reasons.append((2.0, "NOS Teletekst"))

    best = min(articles, key=lambda a: a.position)
    if best.position <= 2:
        points = (1.2, 0.8, 0.5)[best.position]
        total += points
        reasons.append((points, "Hoofdpunt" if best.position <= 1 else "Bovenaan"))

    front = teletext or any(
        fold(a.section).strip() in FRONT_SECTIONS | {"teletekst"} for a in articles
    )
    if front:
        total += 0.6
        if best.position <= 4 and not teletext:
            reasons.append((0.6, "Voorpagina"))

    matched = [term for term in interests if term_matches(term, haystack)]
    if matched:
        total += 0.5
        reasons.append((0.5, "Past bij: " + ", ".join(matched[:3])))
    muted = any(term_matches(term, haystack) for term in muted_terms)

    important = (
        count >= 2
        or teletext
        or best.position <= 1
        or (front and best.position <= 4)
        or (bool(matched) and best.position <= 4)
    )

    newest = max(aware(a.published_at) for a in articles)
    hours = max(0.0, (now - newest).total_seconds() / 3600)
    value = max(0.1, 1.0 + total) * 0.5 ** (hours / TELETEXT_HALF_LIFE_HOURS)
    if muted:
        value *= 0.05
    reasons.sort(key=lambda r: r[0], reverse=True)
    return {
        "score": round(value, 4),
        "reasons": [text for points, text in reasons if points >= 0.3][:3],
        "muted": muted,
        "important": important and not muted,
    }


# ---------- Suggestions based on what the owner read ----------

RECOMMEND_LIMIT = 5
RECOMMEND_WINDOW = timedelta(hours=72)
RECOMMEND_HALF_LIFE_HOURS = 24
HISTORY_WINDOW = timedelta(days=30)
HISTORY_LIMIT = 60
HISTORY_RECENCY_DAYS = 10
MATCH_MINIMUM = 0.8
TOKEN_CAP = 2.0
# Section-like categories say little about a story; they are left to the learned section weights.
GENERIC_TOPICS = {
    "nieuws", "algemeen", "binnenland", "buitenland", "economie", "politiek", "sport",
    "opinie", "achtergrond", "voorpagina", "home", "homepage", "top", "headlines",
    "frontpage", "teletekst", "onderzoek", "amsterdam", "utrecht", "ai",
}  # fmt: skip


def interaction_time(article):
    """When the owner last read, opened or saved this article (None if never)."""
    times = [
        aware(value)
        for value in (
            getattr(article, "read_at", None),
            getattr(article, "opened_at", None),
            getattr(article, "saved_at", None),
        )
        if value
    ]
    return max(times) if times else None


def interaction_strength(article):
    """Read and saved count fully (saved a little more), only opened counts lighter."""
    if getattr(article, "saved_at", None):
        return 1.2
    if getattr(article, "read_at", None):
        return 1.0
    return 0.6


def meaning(article):
    """{folded term: (weight, shown text)}: topics count fully, title words less."""
    result = {}
    section = fold(getattr(article, "section", "") or "").strip()
    for topic in (article.topics or [])[:10]:
        key = fold(topic).strip()
        if len(key) >= 3 and key not in GENERIC_TOPICS and key != section:
            result.setdefault(key, (1.0, str(topic).strip()))
    for word in sorted(title_tokens(article.title)):
        if word not in GENERIC_TOPICS and word != section:
            result.setdefault(word, (0.6, word))
    return result


def history_stories(history, now):
    """The read, opened or saved articles as [(article, strength * recency, terms)], newest first.

    Hidden articles, articles older than 30 days and a second article of the same story
    do not count. At most 60.
    """
    items, seen = [], set()
    for article in history:
        when = interaction_time(article)
        if when is None or getattr(article, "hidden_at", None):
            continue
        age = (now - when).total_seconds() / 86400
        if age > HISTORY_WINDOW.days:
            continue
        key = getattr(article, "story_key", None) or id(article)
        items.append((when, key, article, age))
    items.sort(key=lambda item: item[0], reverse=True)
    result = []
    for _, key, article, age in items:
        if key in seen:
            continue
        seen.add(key)
        recency = max(0.3, 0.5 ** (max(0.0, age) / HISTORY_RECENCY_DAYS))
        factor = interaction_strength(article) * recency
        result.append((article, factor, meaning(article)))
        if len(result) >= HISTORY_LIMIT:
            break
    return result


def history_topics(history, now, limit=5):
    """What the owner reads about: the heaviest topics in the history, as shown text."""
    totals, shown = {}, {}
    for _, factor, terms in history_stories(history, now):
        for key, (weight, text) in terms.items():
            if weight >= 1.0:
                totals[key] = totals.get(key, 0.0) + factor
                shown.setdefault(key, text)
    ranked_terms = sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))
    return [shown[key] for key, _ in ranked_terms[:limit]]


def short_title(title, limit=60):
    title = " ".join(str(title).split())
    if len(title) <= limit:
        return title
    cut = title[:limit].rsplit(" ", 1)[0].rstrip(",.:;–-")
    return cut + "…"


def join_terms(terms):
    return terms[0] if len(terms) == 1 else ", ".join(terms[:-1]) + " en " + terms[-1]


def recommend_stories(candidates, history, profile, subscribed, now):
    """Unread stories that match what the owner read, opened or saved, best first (at most 5).

    ``candidates`` is a list of stories (lists of articles sharing a story_key); ``history`` the
    owner's recent read, opened or saved articles. A story needs a real match with the history:
    shared topics or title words (read and saved count most, opened a bit less, recent more
    than old). Learned weights for topic, section and source only support a match; the
    result fades with age. Without a match or without history nothing is returned.
    Returns [{"articles", "score", "reason", "matched"}].
    """
    past = history_stories(history, now)
    if not past:
        return []
    weights = (profile.weights if profile else None) or {}
    muted_terms = (profile.muted if profile else None) or []
    past_keys = {getattr(article, "story_key", None) for article, _, _ in past} - {None}
    result = []
    for articles in candidates:
        if not articles:
            continue
        lead = articles[0]
        if getattr(lead, "story_key", None) in past_keys:
            continue
        if any(
            getattr(a, field, None)
            for a in articles
            for field in ("read_at", "opened_at", "saved_at", "hidden_at")
        ):
            continue
        newest = max(aware(a.published_at) for a in articles)
        hours = max(0.0, (now - newest).total_seconds() / 3600)
        if hours > RECOMMEND_WINDOW.total_seconds() / 3600:
            continue
        haystack = story_haystack(articles)
        if any(term_matches(term, haystack) for term in muted_terms):
            continue
        terms = {}
        for article in articles:
            for key, value in meaning(article).items():
                if key not in terms or value[0] > terms[key][0]:
                    terms[key] = value
        contributions, best = {}, None  # best: ((count, factor), shared terms, article)
        for article, factor, theirs in past:
            shared = [key for key in terms if key in theirs]
            for key in shared:
                kind = min(terms[key][0], theirs[key][0])
                contributions[key] = contributions.get(key, 0.0) + kind * factor
            rank = (len(shared), factor)
            if len(shared) >= 2 and (best is None or rank > best[0]):
                best = (rank, shared, article)
        match = sum(min(value, TOKEN_CAP) for value in contributions.values())
        if match < MATCH_MINIMUM:
            continue
        positive = sorted(
            (weights.get(topic_key(t), 0.0) for t in (lead.topics or [])[:8]), reverse=True
        )
        support = 0.3 * min(3.0, sum(w for w in positive[:3] if w > 0))
        support += 0.15 * max(
            (weights.get(source_key(a.source_id), 0.0) for a in articles if a.source_id),
            default=0.0,
        )
        section = (lead.section or "").strip()
        support += 0.1 * (weights.get(section_key(section), 0.0) if section else 0.0)
        support = max(0.0, min(support, 1.5))
        if any(a.source_id in subscribed for a in articles):
            support += 0.15
        value = (1.0 + match + support) * 0.5 ** (hours / RECOMMEND_HALF_LIFE_HOURS)
        ordered = sorted(contributions, key=lambda key: (-contributions[key], key))
        if best:
            reason = f"Sluit aan bij: «{short_title(best[2].title)}»"
            matched = [terms[key][1] for key in best[1]]
        else:
            top = set(ordered[:2])
            matched = [text for key, (_, text) in terms.items() if key in top]
            reason = f"Omdat je eerder las over {join_terms(matched)}"
        result.append(
            {
                "articles": articles,
                "score": round(value, 4),
                "reason": reason,
                "matched": matched,
                "newest": newest,
            }
        )
    result.sort(key=lambda item: (item["score"], item["newest"]), reverse=True)
    return result[:RECOMMEND_LIMIT]
