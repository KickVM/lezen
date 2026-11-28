"""Explainable ranking by news importance, freshness and personal preferences."""

import math
import re
from datetime import UTC, timedelta

from app.reading.text import GENERIC_TOPICS, fold, term_matches, title_tokens

HALF_LIFE_HOURS = 16
LONG_HALF_LIFE_HOURS = 22
TELETEXT_HALF_LIFE_HOURS = 10
TELETEXT_URL_PREFIX = "https://nos.nl/teletekst#"
WEIGHT_LIMIT = 5.0
MAX_WEIGHTS = 400
FRONT_SECTIONS = {"voorpagina", "home", "homepage", "top", "headlines", "frontpage"}
LEARN = {
    # action: (source, section, each topic)
    "open": (0.25, 0.15, 0.15),
    "save": (0.5, 0.35, 0.35),
    "read": (0.25, 0.2, 0.2),
    "hide": (-0.25, -0.2, -0.15),
}
LESS = -1.5
LESS_PREFIX = "less:"
MAX_REDUCTION = 10.0
MAX_LEARNED_BONUS = 1.4
MAX_PERSONAL_BONUS = 3.6
HARD_NEWS = re.compile(
    r"\b(?:politiek|kabinet|regering|parlement|gemeenteraad|verkiezing(?:en)?|elections?|"
    r"oorlog|burgeroorlog|conflict|staakt-het-vuren|luchtaanval(?:len)?|ceasefire|"
    r"economie|inflatie|recessie|rente|economy|inflation|recession|"
    r"aardbeving(?:en)?|overstroming(?:en)?|ramp(?:en)?|earthquake|"
    r"gezondheid|volksgezondheid|gezondheidszorg|epidemie|pandemie|public health)\b"
)
LOW_VALUE = re.compile(
    r"\b(?:lifestyle|horoscoop|horoscopen|puzzels?|sudoku|aanbieding(?:en)?|kortingscode|"
    r"advertorials?|gesponsord|sponsored|shopping|lijstjes?|"
    r"\d+\s+(?:tips|recepten|ideeen|manieren)|recept(?:en)?|"
    r"(?:sport|voetbal)uitslag(?:en)?|wedstrijdverslag(?:en)?)\b"
)
SPORT_RESULT = re.compile(r"\b(?:uitslag(?:en)?|tussenstand|\d+\s*[-–:]\s*\d+)\b")


def source_key(source_id):
    return f"source:{source_id}"


def section_key(section):
    return f"section:{fold(section).strip()[:60]}"


def topic_key(topic):
    return f"topic:{fold(topic).strip()[:60]}"


def keys_for(article):
    source = [source_key(article.source_id)] if article.source_id else []
    section = [section_key(article.section)] if (article.section or "").strip() else []
    topics = [
        topic_key(t)
        for t in (article.topics or [])[:5]
        if str(t).strip() and fold(t).strip() not in GENERIC_TOPICS
    ]
    return source, section, topics


def _bounded(weights):
    explicit = {key: value for key, value in weights.items() if key.startswith(LESS_PREFIX)}
    weights = {key: value for key, value in weights.items() if key not in explicit}
    weights = {k: round(max(-WEIGHT_LIMIT, min(WEIGHT_LIMIT, v)), 3) for k, v in weights.items()}
    weights = {k: v for k, v in weights.items() if abs(v) >= 0.01}
    if len(weights) > MAX_WEIGHTS:
        kept = sorted(weights.items(), key=lambda kv: abs(kv[1]), reverse=True)[:MAX_WEIGHTS]
        weights = dict(kept)
    return weights | explicit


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


def less_key(article, target, topic=None):
    if target == "source":
        return LESS_PREFIX + source_key(article.source_id)
    if target == "section":
        return LESS_PREFIX + section_key(article.section)
    if target == "story":
        return f"{LESS_PREFIX}story:{article.story_key}"
    return LESS_PREFIX + topic_key(topic)


def less(weights, key):
    """Keep explicit feedback separate from weights learned by opening or reading."""
    result = dict(weights or {})
    result[key] = max(-WEIGHT_LIMIT, result.get(key, 0.0) + LESS)
    return result


def reduction(articles, weights):
    """Return the multiplier and explanation for matching explicit preferences."""
    preferences = [
        (key.removeprefix(LESS_PREFIX), weight)
        for key, weight in weights.items()
        if key.startswith(LESS_PREFIX) and weight < 0
    ]
    if not preferences:
        return 1.0, []
    article_keys = set()
    texts = []
    for article in articles:
        if article.source_id:
            article_keys.add(source_key(article.source_id))
        article_keys.update(
            source_key(item["source_id"]) for item in article.also or [] if item.get("source_id")
        )
        if article.section:
            article_keys.add(section_key(article.section))
        article_keys.add(f"story:{getattr(article, 'story_key', '')}")
        texts.extend([article.title, article.summary or "", *(article.topics or [])])
    haystack = fold("\n".join(texts))
    labels = {
        "story": "Minder van dit verhaal",
        "source": "Minder van deze bron",
        "section": "Minder uit deze sectie",
    }
    hits = []
    for key, weight in preferences:
        kind, _, value = key.partition(":")
        if key in article_keys or (kind == "topic" and term_matches(value, haystack)):
            label = f"Minder over {value}" if kind == "topic" else labels[kind]
            hits.append((-weight, label))
    strength = min(MAX_REDUCTION, sum(value for value, _ in hits))
    hits.sort(reverse=True)
    return 1 / (1 + strength), list(dict.fromkeys(label for _, label in hits))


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


def news_value(articles):
    """Signed news points and the factors behind them, independent of the reader."""
    reasons = []
    count = len(story_names(articles))
    if count >= 2:
        label = f"Groot verhaal: {count} bronnen" if count >= 3 else "Bij 2 kranten"
        reasons.append((2.5 * math.log2(count), label))

    teletext = [a.position for a in articles if is_teletext_article(a)]
    if teletext:
        points = 3.5 if min(teletext) <= 2 else 3.0
        reasons.append((points, "Op NOS Teletekst"))

    # Use specific words and feed labels. A mixed cluster can have a news version
    # as well as a lighter follow-up, so judge the articles individually.
    hard, light = False, True
    for item in articles:
        labels = fold("\n".join([item.section or "", item.title, *(item.topics or [])]))
        sport_result = fold(item.section).strip() == "sport" and SPORT_RESULT.search(labels)
        if not LOW_VALUE.search(labels) and not sport_result:
            light = False
            hard |= bool(HARD_NEWS.search(labels))
    if hard:
        reasons.append((1.6, "Hard nieuws"))
    if light:
        reasons.append((-1.2, "Licht nieuws of servicebericht"))
    return sum(points for points, _ in reasons), reasons


def score_story(articles, profile, subscribed, now, *, patterns=None):
    """{"score", "reasons", "muted"} for a story; ``articles`` all share one story_key.

    ``patterns`` is the result of ``reading_patterns``: subjects the owner keeps coming back to.
    """
    lead = articles[0]
    weights = (profile.weights if profile else None) or {}
    interests = (profile.interests if profile else None) or []
    muted_terms = (profile.muted if profile else None) or []
    haystack = story_haystack(articles)
    total, reasons = news_value(articles)
    interest_points = 0.0

    matched = [term for term in interests if term_matches(term, haystack)]
    if matched:
        interest_points = 1.8 + 0.6 * (min(len(matched), 3) - 1)
        reasons.append((interest_points, "Past bij: " + ", ".join(matched[:3])))
    muted = any(term_matches(term, haystack) for term in muted_terms)

    source_weight = max(
        (weights.get(source_key(a.source_id), 0.0) for a in articles if a.source_id), default=0.0
    )
    if source_weight >= 1.0:
        reasons.append((0.5 * source_weight, "Van een bron die je vaak leest"))
    section = (lead.section or "").strip()
    section_weight = weights.get(section_key(section), 0.0) if section else 0.0
    if section_weight >= 0.8:
        reasons.append((0.4 * section_weight, f"Je leest vaak {section}"))
    topic_weights = sorted(
        (
            (weights.get(topic_key(t), 0.0), str(t))
            for t in (lead.topics or [])[:8]
            if fold(t).strip() not in GENERIC_TOPICS
        ),
        reverse=True,
    )
    positive = [tw for tw in topic_weights if tw[0] > 0][:3]
    negative = sum(w for w, _ in topic_weights if w < 0)
    learned_points = (
        0.5 * source_weight + 0.4 * section_weight + 0.35 * (sum(w for w, _ in positive) + negative)
    )
    multiplier, less_reasons = reduction(articles, weights)
    pattern_bonus, pattern_reason, pattern_terms = pattern_match(
        articles, patterns if not less_reasons else None, weights, muted_terms
    )
    personal = interest_points + min(MAX_LEARNED_BONUS, learned_points + pattern_bonus)
    total += min(MAX_PERSONAL_BONUS, personal)
    if pattern_reason:
        reasons.append((pattern_bonus, pattern_reason))
    if positive and positive[0][0] >= 0.55 and fold(positive[0][1]).strip() not in pattern_terms:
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
    value = max(0.1, 1.0 + total) * decay * multiplier
    if muted:
        value *= 0.05
    reasons.sort(key=lambda r: abs(r[0]), reverse=True)
    return {
        "score": round(value, 4),
        "reasons": (
            less_reasons + [text for points, text in reasons if abs(points) >= 0.3]
        )[:3],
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


# ---------- Reading patterns: what the owner keeps coming back to ----------

HISTORY_WINDOW = timedelta(days=30)
HISTORY_LIMIT = 60
HISTORY_RECENCY_DAYS = 10
PATTERN_MIN_READ = 2  # different read or saved stories about one subject
PATTERN_MIN_OPENED = 3  # different opened stories about one subject
PATTERN_BONUS_MAX = 1.6
COMMON_MIN_STORIES = 20
COMMON_SHARE = 0.12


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


def story_terms(articles):
    """{folded term: shown text}: the specific subjects of a story.

    Topics of the lead article and longer title words. Generic words, section names and
    numbers never count.
    """
    lead = articles[0]
    section = fold(getattr(lead, "section", "") or "").strip()
    result = {}
    for topic in (lead.topics or [])[:10]:
        key = fold(topic).strip()
        if len(key) >= 3 and key not in GENERIC_TOPICS and key != section:
            result.setdefault(key, str(topic).strip())
    for article in articles:
        for word in sorted(title_tokens(article.title)):
            if len(word) >= 5 and not word.isdigit() and word not in GENERIC_TOPICS:
                if word != section:
                    result.setdefault(word, word)
    return result


def common_terms(stories):
    """Subjects in more than 12% of the recent stories: too general to be a reading pattern.

    ``stories`` is a list of stories (lists of articles). With fewer than 20 stories the
    share says too little and nothing is returned.
    """
    if len(stories) < COMMON_MIN_STORIES:
        return set()
    counts = {}
    for articles in stories:
        for key in story_terms(articles):
            counts[key] = counts.get(key, 0) + 1
    limit = COMMON_SHARE * len(stories)
    return {key for key, count in counts.items() if count > limit}


def reading_patterns(history, now, *, common_terms=()):
    """{folded term: (score, shown text)} for subjects the owner reads about repeatedly.

    Looks at read, saved or opened articles of the last 30 days (hidden ones and a second
    article of the same story do not count; at most 60). A subject is a pattern only with
    at least 2 different read or saved stories, or at least 3 different opened stories. One
    single article never makes a pattern. Recent stories weigh more (half-life 10 days).
    """
    items, seen = [], set()
    ordered = sorted(
        (
            (when, article)
            for article in history
            if (when := interaction_time(article)) is not None
            and not getattr(article, "hidden_at", None)
        ),
        key=lambda item: item[0],
        reverse=True,
    )
    for when, article in ordered:
        age = max(0.0, (now - when).total_seconds() / 86400)
        key = getattr(article, "story_key", None) or id(article)
        if age > HISTORY_WINDOW.days or key in seen:
            continue
        seen.add(key)
        items.append((article, age))
        if len(items) >= HISTORY_LIMIT:
            break
    skip = {fold(term).strip() for term in common_terms}
    engaged, opened, totals, shown = {}, {}, {}, {}
    for article, age in items:
        recency = max(0.3, 0.5 ** (age / HISTORY_RECENCY_DAYS))
        is_engaged = bool(getattr(article, "read_at", None) or getattr(article, "saved_at", None))
        is_opened = bool(getattr(article, "opened_at", None))
        for key, text in story_terms([article]).items():
            if key in skip:
                continue
            if is_engaged:
                engaged[key] = engaged.get(key, 0) + 1
            if is_opened:
                opened[key] = opened.get(key, 0) + 1
            totals[key] = totals.get(key, 0.0) + interaction_strength(article) * recency
            shown.setdefault(key, text)
    return {
        key: (round(totals[key], 4), shown[key])
        for key in totals
        if engaged.get(key, 0) >= PATTERN_MIN_READ or opened.get(key, 0) >= PATTERN_MIN_OPENED
    }


def join_terms(terms):
    return terms[0] if len(terms) == 1 else ", ".join(terms[:-1]) + " en " + terms[-1]


def pattern_match(articles, patterns, weights, muted_terms):
    """(bonus, reason, folded terms) of a story that fits a reading pattern; calm and limited.

    Stories the owner already touched, subjects with a negative learned weight (Minder
    hiervan) and muted subjects get nothing.
    """
    none = (0.0, None, set())
    if not patterns:
        return none
    if any(
        getattr(a, field, None) for a in articles for field in ("read_at", "opened_at", "saved_at")
    ):
        return none
    hits = []
    for key, text in story_terms(articles).items():
        if key not in patterns or weights.get(topic_key(key), 0.0) < 0:
            continue
        if any(fold(m).strip() == key or term_matches(m, key) for m in muted_terms):
            continue
        hits.append((patterns[key][0], text, key))
    if not hits:
        return none
    hits.sort(key=lambda hit: (-hit[0], hit[2]))
    top = hits[:2]
    points = [min(PATTERN_BONUS_MAX, 0.6 + 0.4 * value) for value, _, _ in top]
    bonus = min(PATTERN_BONUS_MAX, points[0] + 0.3 * sum(points[1:]))
    reason = "Omdat je vaker las over " + join_terms([text for _, text, _ in top])
    return round(bonus, 4), reason, {key for _, _, key in top}
