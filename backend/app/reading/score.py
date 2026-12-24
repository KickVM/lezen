"""Explainable ranking by news importance, freshness and personal preferences."""

import math
import re
from datetime import UTC, timedelta

from app.reading.catalog import publisher_name
from app.reading.text import (
    COMMON_PLACES,
    GENERIC_TOPICS,
    fold,
    source_topic_names,
    term_matches,
    title_tokens,
)

HALF_LIFE_HOURS = 16
LONG_HALF_LIFE_HOURS = 22
TELETEXT_HALF_LIFE_HOURS = 10
TELETEXT_URL_PREFIX = "https://nos.nl/teletekst#"
WEIGHT_LIMIT = 5.0
MAX_WEIGHTS = 400
FRONT_SECTIONS = {"voorpagina", "home", "homepage", "top", "headlines", "frontpage"}
LEARN = {"open": 0.15, "save": 0.35, "read": 0.2, "hide": -0.15}
SUBSCRIPTION_BONUS = 1.5
LESS_PREFIX = "less:"
MAX_REDUCTION = 10.0
MAX_LEARNED_BONUS = 1.4
MAX_PERSONAL_BONUS = 3.6
HARD_NEWS = re.compile(
    r"\b(?:politiek|kabinet|regering|parlement|gemeenteraad|verkiezing(?:en)?|elections?|"
    r"oorlog|burgeroorlog|conflict|staakt-het-vuren|luchtaanval(?:len)?|ceasefire|"
    r"economie|inflatie|recessie|rente|economy|inflation|recession|markets?|politics|war|ukraine|"
    r"aardbeving(?:en)?|overstroming(?:en)?|ramp(?:en)?|earthquake|"
    r"gezondheid|volksgezondheid|gezondheidszorg|epidemie|pandemie|public health)\b"
)
LOW_VALUE = re.compile(
    r"\b(?:lifestyle|horoscoop|horoscopen|puzzels?|sudoku|aanbieding(?:en)?|kortingscode|"
    r"advertorials?|gesponsord|sponsored|shopping|lijstjes?|"
    r"\d+\s+(?:tips|recepten|ideeen|manieren)|recept(?:en)?|"
    r"(?:sport|voetbal)uitslag(?:en)?|wedstrijdverslag(?:en)?)\b"
)


def article_sources(article):
    """Every source that brought this article: its own and the ones in ``also`` (the same
    address in another feed). Used the same way for the subscription bonus, the reserved place
    and the spread, whichever feed happened to arrive first."""
    return {article.source_id} | {
        item.get("source_id") for item in (getattr(article, "also", None) or [])
        if isinstance(item, dict)
    }


def topic_key(topic):
    return f"topic:{fold(topic).strip()[:60]}"


def _bounded(weights):
    other = {key: value for key, value in weights.items() if not key.startswith("topic:")}
    weights = {key: value for key, value in weights.items() if key.startswith("topic:")}
    weights = {k: round(max(-WEIGHT_LIMIT, min(WEIGHT_LIMIT, v)), 3) for k, v in weights.items()}
    weights = {k: v for k, v in weights.items() if abs(v) >= 0.01}
    if len(weights) > MAX_WEIGHTS:
        kept = sorted(weights.items(), key=lambda kv: abs(kv[1]), reverse=True)[:MAX_WEIGHTS]
        weights = dict(kept)
    return weights | other


def learn(weights, article, action, *, source_names=(), undo=False):
    """New topic weights after the owner opened, saved, read or hid an article.

    With ``undo`` the same amount is taken off again ("Ongedaan maken" of saving, reading or
    hiding), so undoing and repeating an action no longer counts it twice. Only at the weight
    limit can the result differ slightly from before, because the first step was capped.
    """
    result = dict(weights or {})
    step = -LEARN[action] if undo else LEARN[action]
    blocked = blocked_topics([article], source_names)
    keys = list(dict.fromkeys(
        topic_key(topic) for topic in article.topics or []
        if fold(topic).strip() and fold(topic).strip() not in GENERIC_TOPICS | blocked
    ))
    for key in keys[:5]:
        result[key] = result.get(key, 0.0) + step
    return _bounded(result)


def feedback_weight(previous, *, more):
    if more:
        return min(WEIGHT_LIMIT, round(previous + max(0.1, 0.3 * (WEIGHT_LIMIT - previous)), 3))
    return max(-WEIGHT_LIMIT, previous - 1.5)


def article_publisher(article):
    return publisher_name(article.source_name, url=getattr(article, "url", None))


def blocked_topics(articles, source_names=()):
    return source_topic_names(
        set(source_names) | {a.source_name for a in articles}
        | {item.get("name", "") for a in articles for item in (a.also or [])}
    )


def topic_text(articles):
    return fold("\n".join(
        text for a in articles
        for text in [a.title, a.summary or "", a.section or "", *(a.topics or [])]
    ))


def reduction(articles, weights, *, haystack=None, blocked=None):
    """Return the multiplier and explanation for matching explicit preferences."""
    preferences = [
        (key, weight) for key, weight in weights.items()
        if key.startswith(("less:topic:", "less:story:")) and weight < 0
    ]
    if not preferences:
        return 1.0, []
    if haystack is None:
        haystack = topic_text(articles)
    if blocked is None:
        blocked = blocked_topics(articles)
    stories = {getattr(article, "story_key", "") for article in articles}
    hits = []
    for key, weight in preferences:
        _, kind, value = key.split(":", 2)
        if kind == "topic" and value not in blocked and term_matches(value, haystack):
            hits.append((-weight, f"Minder over {value}"))
        elif kind == "story" and value in stories:
            hits.append((-weight, "Minder van dit verhaal"))
    strength = min(MAX_REDUCTION, sum(value for value, _ in hits))
    hits.sort(reverse=True)
    return 1 / (1 + strength), list(dict.fromkeys(label for _, label in hits))


def aware(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def story_names(articles):
    """The distinct names of the sources that carry this story."""
    names = {article_publisher(a) for a in articles}
    for article in articles:
        names.update(publisher_name(item.get("name", "")) for item in (article.also or []))
    names.discard("")
    return names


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
        if not LOW_VALUE.search(labels):
            light = False
            hard |= bool(HARD_NEWS.search(labels))
    if hard:
        reasons.append((1.6, "Hard nieuws"))
    if light:
        reasons.append((-1.2, "Licht nieuws of servicebericht"))
    return sum(points for points, _ in reasons), reasons


def score_story(articles, profile, subscribed, now, *, patterns=None, source_names=()):
    """{"score", "reasons", "muted"} for a story; ``articles`` all share one story_key.

    ``patterns`` is the result of ``reading_patterns``: subjects the owner keeps coming back to.
    """
    weights = (profile.weights if profile else None) or {}
    interests = (profile.interests if profile else None) or []
    muted_terms = (profile.muted if profile else None) or []
    haystack = topic_text(articles)
    blocked = blocked_topics(articles, source_names)
    interests = [term for term in interests if fold(term) not in blocked]
    muted_terms = [term for term in muted_terms if fold(term) not in blocked]
    total, reasons = news_value(articles)
    interest_points = 0.0

    matched = [term for term in interests if term_matches(term, haystack)]
    if matched:
        interest_points = 1.8 + 0.6 * (min(len(matched), 3) - 1)
        reasons.append((interest_points, "Past bij: " + ", ".join(matched[:3])))
    muted = any(term_matches(term, haystack) for term in muted_terms)

    excluded_topics = blocked | (GENERIC_TOPICS - COMMON_PLACES)
    topic_weights = sorted(
        (
            (weight, term) for key, weight in weights.items()
            if key.startswith("topic:")
            and (term := key.removeprefix("topic:")) not in excluded_topics
            and term_matches(term, haystack)
        ),
        reverse=True,
    )
    positive = [tw for tw in topic_weights if tw[0] > 0][:3]
    negative = sum(w for w, _ in topic_weights if w < 0)
    learned_points = 0.28 * (sum(w for w, _ in positive) + negative)
    multiplier, less_reasons = reduction(articles, weights, haystack=haystack, blocked=blocked)
    pattern_bonus, pattern_reason, pattern_terms = pattern_match(
        articles, patterns if not less_reasons else None, weights, muted_terms,
        source_names=source_names,
    )
    personal = interest_points + max(
        -MAX_LEARNED_BONUS, min(MAX_LEARNED_BONUS, learned_points + pattern_bonus)
    )
    total += min(MAX_PERSONAL_BONUS, personal)
    if pattern_reason:
        reasons.append((pattern_bonus, pattern_reason))
    if positive and positive[0][0] >= 0.55 and fold(positive[0][1]).strip() not in pattern_terms:
        reasons.append((0.28 * positive[0][0], f"Je leest vaak over {positive[0][1]}"))

    best = min(articles, key=lambda a: a.position)
    if best.position <= 2:
        points = (0.8, 0.5, 0.3)[best.position]
        total += points
        reasons.append((points, f"Bovenaan bij {article_publisher(best)}"))
    if any(fold(a.section).strip() in FRONT_SECTIONS for a in articles):
        total += 0.3
    # The real length counts once the full text is known (about 1200 words or more).
    long_read = any(a.long_read or (getattr(a, "body_words", None) or 0) >= 1200 for a in articles)
    if long_read:
        total += 0.6
        reasons.append((0.6, "Achtergrond of analyse"))
    if any(article_sources(a) & subscribed for a in articles):
        total += SUBSCRIPTION_BONUS
        reasons.append((SUBSCRIPTION_BONUS, "Uit je abonnement"))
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


def score_teletext(articles, profile, subscribed, now, *, source_names=()):
    """News importance of a story for the Teletekst view.

    Returns {"score", "reasons", "muted", "important"}. Unlike ``score_story`` this is about
    what is news, not about taste: several newspapers, NOS Teletekst, the top of a feed and
    front-page sections count most. Own interests give a small bonus; muted terms exclude the
    story. ``important`` is true only for stories that are really big or clearly placed high.
    """
    # The same story text and filters as Voor jou: titles, intros, sections and topics of every
    # article, so a muted word in the second intro also counts (the lead and brief may come
    # from that article), and own source names are no interest or muted word.
    blocked = blocked_topics(articles, source_names)
    interests = [
        term for term in (profile.interests if profile else None) or []
        if fold(term) not in blocked
    ]
    muted_terms = [
        term for term in (profile.muted if profile else None) or [] if fold(term) not in blocked
    ]
    haystack = topic_text(articles)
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


def story_terms(articles, source_names=()):
    """{folded term: shown text}: the specific subjects of a story.

    Topics of the lead article and longer title words. Generic words, section names and
    numbers never count.
    """
    lead = articles[0]
    section = fold(getattr(lead, "section", "") or "").strip()
    blocked = blocked_topics(articles, source_names) | GENERIC_TOPICS | {section}
    result = {}
    for topic in (lead.topics or [])[:10]:
        key = fold(topic).strip()
        if len(key) >= 3 and key not in blocked:
            result.setdefault(key, str(topic).strip())
    for article in articles:
        for word in sorted(title_tokens(article.title)):
            if len(word) >= 5 and not word.isdigit() and word not in blocked:
                result.setdefault(word, word)
    return result


def common_terms(stories, source_names=()):
    """Subjects in more than 12% of the recent stories: too general to be a reading pattern.

    ``stories`` is a list of stories (lists of articles). With fewer than 20 stories the
    share says too little and nothing is returned.
    """
    if len(stories) < COMMON_MIN_STORIES:
        return set()
    counts = {}
    for articles in stories:
        for key in story_terms(articles, source_names):
            counts[key] = counts.get(key, 0) + 1
    limit = COMMON_SHARE * len(stories)
    return {key for key, count in counts.items() if count > limit}


def reading_patterns(history, now, *, common_terms=(), source_names=()):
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
        for key, text in story_terms([article], source_names).items():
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


def pattern_match(articles, patterns, weights, muted_terms, *, source_names=()):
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
    for key, text in story_terms(articles, source_names).items():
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
