"""Finding statements in generated copy that the owner never supplied.

An AI draft that promises "20% off" or "voted best in town" can cost a business
money or trust, so such phrases are pointed out before anyone publishes them.
"""
import re
from typing import List

_NUMBERS = re.compile(
    r"(?:[$€£₹]|\b(?:rs|inr|usd|eur|gbp)\.?)\s?\d[\d,.]*|\d[\d,.]*\s?(?:%|percent\b|(?:years?|yrs)\b)", re.I
)
_PROMISES = {
    r"\b(?:free|complimentary)\b(?! to\b)": "free",
    r"\bbuy one,? get one\b|\bbogo\b": "buy one get one",
    r"\bhalf[- ]price\b": "half price",
    r"\bdiscounts?\b": "discount",
    r"\bguarantee[ds]?\b": "guarantee",
    r"\baward[- ]winning\b": "award-winning",
    r"\b(?:voted|rated|ranked)\b": "voted, rated or ranked",
    r"\b(?:#\s?1|number one)\b": "number one",
    r"\bcustomers? (?:say|love|rave)\b": "what customers say",
}


def unsupported_claims(draft: str, known: str) -> List[str]:
    """Prices, figures and promises in the draft that do not occur in `known`."""
    source = _squash(known)
    found = [m.group().strip(" .,") for m in _NUMBERS.finditer(draft) if _squash(m.group()) not in source]
    for pattern, name in _PROMISES.items():
        if re.search(pattern, draft, re.I) and not re.search(pattern, known, re.I):
            found.append(name)
    return list(dict.fromkeys(found))


def _squash(text: str) -> str:
    return re.sub(r"[\s,]", "", text.casefold()).strip(".")


def shingle_similarity(a: str, b: str, size: int = 3) -> float:
    """Shared word triples, from 0 to 1. Finds near copies without any AI."""
    def shingles(text: str) -> set:
        words = re.findall(r"\w+", text.casefold())
        return {tuple(words[i:i + size]) for i in range(max(1, len(words) - size + 1))} if words else set()

    left, right = shingles(a), shingles(b)
    return len(left & right) / len(left | right) if left and right else 0.0
