"""JARVIS long-term facts — pure helpers (no database, no AI calls).

A "fact" is one short sentence about the user, in their own words:
"my manager is Ravi", "I wake up at 7". Facts are stored in SQLite by
MemoryDatabase and added to the AI instructions on every chat turn.

Rules enforced here:
- never store secrets (passwords, OTPs, API keys, card / Aadhaar numbers)
- one fact = one short sentence (MAX_FACT_CHARS)
- duplicates are detected by a normalized form (case / punctuation)
"""

import re
from typing import Iterable, List, Optional, Sequence

MAX_FACT_CHARS = 300
PROMPT_MAX_FACTS = 30
PROMPT_MAX_CHARS = 1500

CATEGORIES = ("person", "routine", "work", "likes", "other")

# Words that mark a secret: refuse the whole fact.
_SECRET_WORDS = re.compile(
    r"\b(pass\s?words?|passcodes?|(atm\s?|upi\s?)?pin\s?(number|no)|atm\s?pin|otp|cvv|"
    r"api[\s_-]?keys?|secret|tokens?|aadh?aar|pan\s?(card\s?)?(number|no)|"
    r"card\s?(number|no)|bank\s?account\s?(number|no)|ifsc|upi\s?pin|"
    r"கடவுச்சொல்)\b",
    re.IGNORECASE,
)
# 12-19 digits, optionally split by spaces/dashes: card or Aadhaar numbers.
# Not after "+": "+91 98765 43210" is a phone number, which is allowed.
_LONG_NUMBER = re.compile(r"(?<![+\d])(?:\d[\s-]?){12,19}")
# API-key / token looking strings.
_KEY_LIKE = re.compile(
    r"\b(sk-|gh[opsu]_|AIza|xox[bp]-)[A-Za-z0-9_\-]{8,}|[A-Za-z0-9_\-]{32,}")

_CATEGORY_WORDS = (
    ("person", r"\b(manager|boss|wife|husband|mom|mother|dad|father|amma|appa|"
               r"friend|brother|sister|son|daughter|uncle|aunt|colleague|"
               r"name is|named|birthday)\b"),
    ("routine", r"\b(wake|sleep|every\s?day|daily|morning|evening|night|"
                r"usually|always|lunch|dinner|gym)\b"),
    ("work", r"\b(work|office|project|job|team|meeting|client|company|"
             r"deadline|sprint|repo)\b"),
    ("likes", r"\b(like|love|favou?rite|prefer|hate|enjoy|don'?t like)\b"),
)

_STOPWORDS = {
    "a", "an", "the", "is", "are", "am", "was", "my", "me", "i", "about",
    "that", "this", "of", "to", "and", "or", "in", "on", "at", "for", "it",
    "be", "do", "you", "your", "what", "who", "please", "jarvis",
}


def contains_secret(text: str) -> bool:
    """True if *text* looks like it carries a password, key or ID number."""
    return bool(
        _SECRET_WORDS.search(text)
        or _LONG_NUMBER.search(text)
        or _KEY_LIKE.search(text)
    )


def clean_fact(text: str) -> str:
    """Trim, collapse spaces and drop a trailing full stop."""
    fact = re.sub(r"\s+", " ", (text or "")).strip().strip("\"'").strip()
    return fact.rstrip(".!").strip()


def normalize(text: str) -> str:
    """Comparison key: lowercase words only (for duplicate checks)."""
    return " ".join(re.findall(r"\w+", (text or "").lower()))


def guess_category(fact: str) -> str:
    for category, pattern in _CATEGORY_WORDS:
        if re.search(pattern, fact, re.IGNORECASE):
            return category
    return "other"


def valid_category(category: Optional[str], fact: str) -> str:
    category = (category or "").strip().lower()
    return category if category in CATEGORIES else guess_category(fact)


def keywords(text: str) -> List[str]:
    """Meaningful words of *text* (stopwords removed)."""
    return [w for w in re.findall(r"\w+", (text or "").lower())
            if w not in _STOPWORDS]


def matches(query: str, fact: str) -> bool:
    """True if every keyword of *query* appears in *fact*."""
    words = keywords(query)
    if not words:
        return False
    fact_words = set(re.findall(r"\w+", fact.lower()))
    return all(w in fact_words for w in words)


def select_for_prompt(message: str, facts: Sequence[dict],
                      max_facts: int = PROMPT_MAX_FACTS,
                      max_chars: int = PROMPT_MAX_CHARS) -> List[str]:
    """Pick the facts to send with this message.

    Facts sharing words with *message* come first, then the newest.
    *facts* must be ordered newest first. The total stays under
    *max_chars* so the free-tier prompt stays small.
    """
    wanted = set(keywords(message))

    def score(item: dict) -> int:
        return len(wanted & set(re.findall(r"\w+", item["fact"].lower())))

    # sorted() is stable: equal scores keep the newest-first order
    ranked = sorted(facts, key=score, reverse=True)
    chosen: List[str] = []
    used = 0
    for item in ranked:
        if len(chosen) >= max_facts:
            break
        text = item["fact"]
        if used + len(text) > max_chars:
            continue
        chosen.append(text)
        used += len(text)
    return chosen


def spoken_list(items: Iterable[str], limit: int = 10) -> str:
    """'a; b; c — and 2 more' for voice replies."""
    items = list(items)
    head = "; ".join(items[:limit])
    extra = len(items) - limit
    return f"{head} — and {extra} more" if extra > 0 else head
