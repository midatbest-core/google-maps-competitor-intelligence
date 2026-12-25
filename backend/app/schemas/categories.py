"""The fixed labels an analysis may use, so that equal things are counted together."""
import re
from functools import lru_cache
from typing import Any, Optional

CONTENT_TYPES = (
    "promotion", "product/service", "announcement", "event", "educational", "testimonial/review",
    "seasonal", "informational", "community", "other",
)
CTA_TYPES = (
    "Call", "Visit website", "Book now", "Learn more", "Contact us", "Get directions", "Other", "None",
)
OFFERS = ("discount", "limited time", "seasonal offer", "bundle", "event", "no offer", "other")

LABELS = {"content_type": CONTENT_TYPES, "cta_type": CTA_TYPES, "offer_or_promotion": OFFERS}
NOTHING = {"content_type": None, "cta_type": "None", "offer_or_promotion": "no offer"}

# Other ways the same label has been written.
ALIASES = {
    "content_type": {
        "promotion": ("promotional", "promo"),
        "product/service": ("product", "products", "service", "services", "product or service"),
        "announcement": ("announcements", "news"),
        "event": ("events",),
        "educational": ("education", "tips"),
        "testimonial/review": ("testimonial", "testimonials", "review", "reviews", "customer review"),
        "seasonal": ("holiday",),
        "informational": ("info", "information"),
    },
    "cta_type": {
        "Call": ("call now", "call us", "call today", "phone"),
        "Visit website": ("visit our website", "visit the website", "website"),
        "Book now": ("book", "book online", "book an appointment", "booking", "reserve", "reserve now"),
        "Learn more": ("read more", "find out more"),
        "Contact us": ("contact", "get in touch", "message us"),
        "Get directions": ("directions",),
    },
    "offer_or_promotion": {
        "discount": ("discounts", "discounted", "sale", "percentage discount"),
        "limited time": ("limited time offer", "limited-time offer", "limited-time"),
        "seasonal offer": ("seasonal", "seasonal discount"),
        "bundle": ("bundles", "bundle deal", "bundle offer", "combo", "package"),
        "event": ("events",),
    },
}
_KNOWN = {
    field: {
        **{label.casefold(): label for label in labels},
        **{alias: label for label, aliases in ALIASES[field].items() for alias in aliases},
    }
    for field, labels in LABELS.items()
}
_UNANSWERED = {"", "unknown", "n/a", "na", "null", "undefined", "not specified"}
# "No fee" is an offer, "no offer mentioned" is none.
_NONE = re.compile(r"no(ne)?\b(?! \w*\s?(fees?|charges?|costs?|interest|deposits?|contracts?|obligation)\b)")
_PERCENTAGE = re.compile(r"\d\s?(%|percent)\s?(off|discount)|\bdiscounts?\b")


def recognise(field: str, value: Any) -> tuple[bool, Optional[str]]:
    """Whether the value is understood, and the label it stands for."""
    text = " ".join(str(value if value is not None else "").casefold().split()).strip(" .!")
    if text in _UNANSWERED:
        return True, None
    if text in _KNOWN[field]:
        return True, _KNOWN[field][text]
    if _NONE.match(text):
        return True, NOTHING[field]
    if field == "offer_or_promotion" and _PERCENTAGE.search(text):
        return True, "discount"
    return False, None


def spellings(field: str, label: str) -> list[str]:
    """Every stored form of a label, in lower case, for filtering in the database."""
    return [label.casefold(), *ALIASES[field].get(label, ())]


def enforced(field: str, value: Any) -> Optional[str]:
    """For a new answer: anything not on the list becomes "other", so it is never refused."""
    known, label = recognise(field, value)
    return label if known else LABELS[field][[x.casefold() for x in LABELS[field]].index("other")]


@lru_cache(maxsize=4096)
def as_read(field: str, value: Optional[str]) -> Optional[str]:
    """For a stored answer: known spellings are joined, everything else stays as it was."""
    known, label = recognise(field, value)
    return label if known else value
