from __future__ import annotations

import re


_COMMENT_KEYWORD_STOPWORDS = frozenset({
    "the", "this", "that", "with", "from", "your", "here", "below", "what", "when", "how",
    "you", "are", "can", "has", "have", "was", "were", "not", "but", "all", "any", "get",
    "will", "just", "like", "one", "our", "out", "day", "now", "see", "way", "who", "its",
    "say", "per", "may", "use", "why", "did", "his", "him", "her", "she", "too", "off",
    "put", "end", "let", "try", "ask", "and", "for", "via", "using", "about", "video",
    "post", "reel", "link", "free", "full", "more", "some", "only", "each", "every",
    "dm", "pls", "please", "thanks", "thank",
})

# Single-token public comments that are almost never the gated keyword (UI / social noise).
COMMENT_MINING_SKIP_WORDS = frozenset(
    _COMMENT_KEYWORD_STOPWORDS
    | {
        "reply",
        "replies",
        "like",
        "likes",
        "liked",
        "ago",
        "edited",
        "view",
        "see",
        "more",
        "hide",
        "translate",
        "original",
        "audio",
        "comments",
        "comment",
        "following",
        "follow",
        "followers",
        "verified",
        "pin",
        "pinned",
        "load",
        "heart",
        "yes",
        "no",
        "ok",
        "wow",
        "nice",
        "love",
        "fire",
        "me",
        "hi",
        "hey",
        "hello",
    }
)


def _kw_ok(word: str) -> bool:
    w = (word or "").strip()
    return bool(w) and w.lower() not in _COMMENT_KEYWORD_STOPWORDS and len(w) <= 32


def detect_gated_pattern(caption: str) -> tuple[str | None, str | None]:
    """
    Detect gated funnel type and optional **exact** comment keyword from caption text.

    Keywords keep **original casing** from the caption — many automations match case-sensitively.
    """
    caption_lower = (caption or "").lower()

    if "link in bio" in caption_lower or "check bio" in caption_lower or "in my bio" in caption_lower:
        return "bio_link", None

    comment_match = re.search(
        r'(?i)\bcomment\s+["\u201c\u201d\']?([a-zA-Z0-9][a-zA-Z0-9_-]{1,})["\u201c\u201d\']?'
        r'(?:(?:\s+(?:and|to|for|below|if)\b)|(?:\s*&\s*))',
        caption,
    )
    if comment_match and _kw_ok(comment_match.group(1)):
        return "comment_keyword", comment_match.group(1)

    type_match = re.search(
        r'(?i)\b(?:type|drop)\s+["\u201c\u201d\']?([a-zA-Z0-9][a-zA-Z0-9_-]{1,})["\u201c\u201d\']?'
        r'(?:(?:\s+(?:in|below|to|if)\b)|(?:\s*&\s*))',
        caption,
    )
    if type_match and _kw_ok(type_match.group(1)):
        return "comment_keyword", type_match.group(1)

    reply_with = re.search(
        r'(?i)\b(?:reply|respond)\s+with\s+["\u201c\u201d\']?([a-zA-Z0-9][a-zA-Z0-9_-]{1,})["\u201c\u201d\']?',
        caption,
    )
    if reply_with and _kw_ok(reply_with.group(1)):
        return "comment_keyword", reply_with.group(1)

    say_below = re.search(
        r'(?i)\bsay\s+["\u201c\u201d\']?([a-zA-Z0-9][a-zA-Z0-9_-]{1,})["\u201c\u201d\']?\s+'
        r"(?:below|in\s+(?:the\s+)?comments?)",
        caption,
    )
    if say_below and _kw_ok(say_below.group(1)):
        return "comment_keyword", say_below.group(1)

    keyword_is = re.search(
        r'(?i)\bkeyword\s+is\s+["\u201c\u201d\']?([a-zA-Z0-9][a-zA-Z0-9_-]{1,})["\u201c\u201d\']?',
        caption,
    )
    if keyword_is and _kw_ok(keyword_is.group(1)):
        return "comment_keyword", keyword_is.group(1)

    use_word = re.search(
        r'(?i)\buse\s+(?:the\s+)?word\s+["\u201c\u201d\']?([a-zA-Z0-9][a-zA-Z0-9_-]{1,})["\u201c\u201d\']?',
        caption,
    )
    if use_word and _kw_ok(use_word.group(1)):
        return "comment_keyword", use_word.group(1)

    comment_below = re.search(
        r'(?i)\bcomment\s+["\u201c\u201d\']?([a-zA-Z0-9][a-zA-Z0-9_-]{1,})["\u201c\u201d\']?\s+below',
        caption,
    )
    if comment_below and _kw_ok(comment_below.group(1)):
        return "comment_keyword", comment_below.group(1)

    write_below = re.search(
        r'(?i)\bwrite\s+["\u201c\u201d\']?([a-zA-Z0-9][a-zA-Z0-9_-]{1,})["\u201c\u201d\']?\s+(?:below|here)\b',
        caption,
    )
    if write_below and _kw_ok(write_below.group(1)):
        return "comment_keyword", write_below.group(1)

    loose_kw = re.search(
        r'(?i)\bcomment\s+["\u201c\u201d\']?([a-z][a-z0-9]{2,}|[A-Z]{2,})["\u201c\u201d\']?(?:\s|[,.!?]|$)',
        caption,
    )
    if loose_kw:
        word = loose_kw.group(1)
        if _kw_ok(word):
            return "comment_keyword", word

    loose_type = re.search(
        r'(?i)\b(?:type|drop)\s+["\u201c\u201d\']?([a-z][a-z0-9]{2,}|[A-Z]{2,})["\u201c\u201d\']?(?:\s|[,.!?]|$)',
        caption,
    )
    if loose_type:
        word = loose_type.group(1)
        if _kw_ok(word):
            return "comment_keyword", word

    word_kw = re.search(
        r'(?i)\b(?:the\s+)?word\s+["\u201c\u201d\']?([a-z][a-z0-9]{2,}|[A-Z]{2,})["\u201c\u201d\']?\b',
        caption,
    )
    if word_kw:
        word = word_kw.group(1)
        if _kw_ok(word):
            return "comment_keyword", word

    if any(kw in caption_lower for kw in ["dm me", "dm for", "send me a dm", "message me"]):
        return "dm_request", None

    if "follow" in caption_lower and any(w in caption_lower for w in ["get", "receive", "send", "guide", "link"]):
        return "dm_request", None

    if re.search(
        r"(?i)\b(comment|reply)\b.*\b(dm|direct|message|inbox|sent|send)\b",
        caption,
    ) or re.search(r"(?i)\b(comment|reply)\b.*\b(link|guide|resource|pdf|template)\b", caption):
        return "dm_request", None

    return None, None
