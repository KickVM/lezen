"""Explainable ranking for "Voor jou" and learning from what the owner reads.

A story (one or more articles about the same news) gets points for personal interest
(own interests, learned weights per source, section and topic) and for quality and
importance (covered by several newspapers, high in a feed, background or analysis,
from a source the owner subscribes to). The total fades with age. Every bonus that
counts has a short Dutch reason, so the owner can see why something is at the top.
There is no language model on the server; everything here is plain arithmetic.
"""

import math
from datetime import UTC

from app.reading.text import fold, term_matches

HALF_LIFE_HOURS = 18
LONG_HALF_LIFE_HOURS = 36
TELETEXT_HALF_LIFE_HOURS = 10
TELETEXT_URL_PREFIX = "https://nos.nl/teletekst#"
WEIGHT_LIMIT = 5.0
MAX_WEIGHTS = 400
FRONT_SECTIONS = {"voorpagina", "home", "homepage", "top", "headlines", "frontpage"}
LEARN = {
    # action: (source, section, each topic)
    "open": (0.3, 0.2, 0.12),
    "save": (0.6, 0.4, 0.25),
    "read": (0.15, 0.1, 0.05),
    "hide": (-0.2, -0.15, -0.1),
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
    if source_weight >= 1.0:
        reasons.append((0.5 * source_weight, "Van een bron die je vaak leest"))
    section = (lead.section or "").strip()
    section_weight = weights.get(section_key(section), 0.0) if section else 0.0
    total += 0.4 * section_weight
    if section_weight >= 1.0:
        reasons.append((0.4 * section_weight, f"Je leest vaak {section}"))
    topic_weights = sorted(
        ((weights.get(topic_key(t), 0.0), str(t)) for t in (lead.topics or [])[:8]),
        reverse=True,
    )
    positive = [tw for tw in topic_weights if tw[0] > 0][:3]
    negative = sum(w for w, _ in topic_weights if w < 0)
    topic_points = 0.35 * sum(w for w, _ in positive) + 0.35 * negative
    total += topic_points
    if positive and positive[0][0] >= 1.0:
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
