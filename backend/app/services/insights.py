"""Comparing what businesses post, in a way that survives uneven data.

Raw counts mislead: a competitor with 50 collected posts will "lead" every topic
over a business with 5. Everything here is therefore compared as a share of each
business's own analysed posts, says how much data it rests on, and lists the
posts behind it. Nothing in this module asks an AI for a number.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from statistics import mean
from typing import Callable, Iterable, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.analysis import AIAnalysis
from app.models.competitor import ProjectCompetitor
from app.models.post import Post
from app.models.profile import BusinessProfile
from app.models.project import Project
from app.models.scrape import COLLECTED_STATUSES, ScrapeRun, ScrapeRunCompetitor
from app.repositories.post_repo import visible_posts
from app.schemas.categories import as_read
from app.services.business_matching import normalize_text

SYNTHETIC_PROVIDERS = ("fake", "fake_provider")
SYNTHETIC_EXCLUDED_KEYWORDS = {
    "fake", "test", "testing", "dummy", "placeholder", "mock", "sample",
    "none", "n/a", "null", "undefined", "unknown", "na",
}
MAX_EVIDENCE = 10
MIN_POSTS_FOR_CHANGE = 5
MIN_POSTS_FOR_SHARE = 3  # One post is a sample: "100% of its posts" would say nothing.
_FILLER = {"a", "an", "and", "at", "for", "in", "of", "on", "our", "the", "to", "with", "your"}


def is_synthetic_keyword(value) -> bool:
    cleaned = str(value or "").strip().casefold()
    return cleaned in SYNTHETIC_EXCLUDED_KEYWORDS or len(cleaned) <= 1


def _singular(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("ches", "shes", "sses", "xes", "zes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def label_key(label: Optional[str]) -> str:
    """The same key for "Weekend Brunches" and "brunch at the weekend"."""
    words = {_singular(w) for w in normalize_text(label).split() if w not in _FILLER}
    return " ".join(sorted(words)) or normalize_text(label)


def aware(value: Optional[datetime]) -> Optional[datetime]:
    return value.replace(tzinfo=timezone.utc) if value and value.tzinfo is None else value


@dataclass
class AnalysisFacts:
    """What comparisons use of an analysis, in the current spelling of the categories."""
    topic: Optional[str]
    keywords: Optional[list]
    content_type: Optional[str]
    cta_type: Optional[str]
    offer_or_promotion: Optional[str]

    def __post_init__(self):
        for name in ("content_type", "cta_type", "offer_or_promotion"):
            setattr(self, name, as_read(name, getattr(self, name)))


@dataclass
class PostRecord:
    id: str
    business_id: str
    text: str
    published: Optional[datetime]
    precision: Optional[str]
    url: Optional[str]
    analysis: Optional[AnalysisFacts]


@dataclass
class ProjectData:
    project: Project
    own_id: Optional[str]
    competitor_ids: list[str]
    names: dict[str, str]
    posts: list[PostRecord]
    days: Optional[int]
    undated_left_out: int = 0
    by_business: dict[str, list[PostRecord]] = field(default_factory=dict)
    # Businesses whose last visit showed the latest post at most, and among them those
    # where it showed nothing, so that it is unknown whether they post.
    limited: set[str] = field(default_factory=set)
    unchecked: set[str] = field(default_factory=set)
    # Businesses with posts somebody chose to add by hand.
    by_hand: set[str] = field(default_factory=set)
    last_collected: Optional[datetime] = None

    def analysed(self, business_id: Optional[str]) -> list[PostRecord]:
        return [p for p in self.by_business.get(business_id, []) if p.analysis]

    @property
    def incomplete(self) -> set[str]:
        """Businesses whose posts are only partly known, so their rhythm cannot be told."""
        return self.limited | self.by_hand

    @property
    def share_reliable(self) -> bool:
        """Shares mean something only when every compared business has a few analysed posts."""
        amounts = [len(self.analysed(b)) for b in {*self.competitor_ids, self.own_id} if b]
        return all(n == 0 or n >= MIN_POSTS_FOR_SHARE for n in amounts)


def load_project_data(db: Session, project: Project, days: Optional[int] = None) -> ProjectData:
    """Everything needed for comparisons. With `days`, only posts published in that window."""
    competitor_ids = [
        row.business_id
        for row in db.query(ProjectCompetitor.business_id)
        .filter_by(project_id=project.id, is_active=True)
        .order_by(ProjectCompetitor.created_at)
        if row.business_id != project.own_business_id
    ]
    ids = competitor_ids + ([project.own_business_id] if project.own_business_id else [])
    names = dict(db.query(BusinessProfile.id, BusinessProfile.business_name).filter(BusinessProfile.id.in_(ids)).all())

    wanted, undated = [Post.business_id.in_(ids), visible_posts(project.workspace_id)], 0
    by_hand = {b for b, in db.query(Post.business_id).filter(*wanted, Post.workspace_id.isnot(None)).distinct()}
    if days:
        undated = db.query(func.count(Post.id)).filter(*wanted, Post.published_date.is_(None)).scalar()
        wanted.append(Post.published_date >= datetime.now(timezone.utc) - timedelta(days=days))
    analyses = best_analyses(db, wanted)
    # Only the columns in use: whole rows with the raw AI answers take ten times as long.
    posts = [
        PostRecord(
            row.id, row.business_id, row.text_content or "", aware(row.published_date), row.published_precision,
            row.source_url, analyses.get(row.id),
        )
        for row in db.query(
            Post.id, Post.business_id, Post.text_content, Post.published_date, Post.published_precision,
            Post.source_url,
        ).filter(*wanted)
    ]
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    posts.sort(key=lambda p: (p.published or oldest, p.id), reverse=True)
    limited, unchecked = _limited_businesses(db, project.id, ids)
    data = ProjectData(
        project, project.own_business_id, competitor_ids, names, posts, days, undated,
        limited=limited, unchecked=unchecked, by_hand=by_hand,
        last_collected=aware(
            db.query(func.max(Post.scraped_date)).filter(*wanted, Post.workspace_id.is_(None)).scalar()
        ),
    )
    for post in posts:
        data.by_business.setdefault(post.business_id, []).append(post)
    return data


def _limited_businesses(db: Session, project_id: str, business_ids: list[str]) -> tuple[set[str], set[str]]:
    """What the last visit that gave an answer could see of each business."""
    newest = func.row_number().over(
        partition_by=ScrapeRunCompetitor.business_id,
        order_by=(ScrapeRunCompetitor.completed_at.desc(), ScrapeRunCompetitor.id),
    ).label("position")
    visits = (
        select(ScrapeRunCompetitor.business_id, ScrapeRunCompetitor.status, ScrapeRunCompetitor.reason_code, newest)
        .join(ScrapeRun, ScrapeRun.id == ScrapeRunCompetitor.scrape_run_id)
        .where(
            ScrapeRun.project_id == project_id,
            ScrapeRunCompetitor.business_id.in_(business_ids),
            ScrapeRunCompetitor.completed_at.isnot(None),
            ScrapeRunCompetitor.status.in_((*COLLECTED_STATUSES, "NOT_CHECKED")),
            func.coalesce(ScrapeRunCompetitor.reason_code, "") != "POSTS_OFF",
        )
        .subquery()
    )
    rows = db.execute(
        select(visits.c.business_id, visits.c.status)
        .where(visits.c.position == 1, visits.c.reason_code == "LIMITED_VIEW")
    ).all()
    return {b for b, _ in rows}, {b for b, status in rows if status == "NOT_CHECKED"}


def best_analyses(db: Session, wanted: list) -> dict[str, AnalysisFacts]:
    """One analysis per wanted post: the newest. Changing model must not count a post twice."""
    query = (
        db.query(
            AIAnalysis.post_id, AIAnalysis.topic, AIAnalysis.keywords, AIAnalysis.content_type,
            AIAnalysis.cta_type, AIAnalysis.offer_or_promotion,
        )
        .join(Post, Post.id == AIAnalysis.post_id)
        .filter(*wanted)
    )
    if settings.AI_PROVIDER not in SYNTHETIC_PROVIDERS and settings.APP_ENV != "test":
        query = query.filter(AIAnalysis.provider.notin_(SYNTHETIC_PROVIDERS))
    # Later rows replace earlier ones, so the newest wins.
    newest = {post_id: facts for post_id, *facts in query.order_by(AIAnalysis.analyzed_at, AIAnalysis.id)}
    return {post_id: AnalysisFacts(*facts) for post_id, facts in newest.items()}


# --- what a post is about -------------------------------------------------

def topic_labels(post: PostRecord) -> list[str]:
    return [post.analysis.topic] if post.analysis.topic else []


def keyword_labels(post: PostRecord) -> list[str]:
    words = post.analysis.keywords if isinstance(post.analysis.keywords, list) else []
    return [w for w in words if not is_synthetic_keyword(w)]


def content_type_labels(post: PostRecord) -> list[str]:
    return [post.analysis.content_type] if post.analysis.content_type else []


def _unless_none(value: Optional[str], *empty: str) -> list[str]:
    return [value] if value and value.strip().casefold() not in {"none", "unknown", "n/a", *empty} else []


def cta_labels(post: PostRecord) -> list[str]:
    return _unless_none(post.analysis.cta_type)


def offer_labels(post: PostRecord) -> list[str]:
    return _unless_none(post.analysis.offer_or_promotion, "no offer")


# --- comparison -----------------------------------------------------------

def compare(data: ProjectData, labels_of: Callable[[PostRecord], Iterable[str]]) -> list[dict]:
    """How often each label appears for the competitors and for the own business."""
    groups: dict[str, dict[str, list[PostRecord]]] = defaultdict(lambda: defaultdict(list))
    spellings: dict[str, Counter] = defaultdict(Counter)
    for post in data.posts:
        if not post.analysis:
            continue
        labels = {label_key(label): label.strip() for label in labels_of(post) if label and label.strip()}
        for key, label in labels.items():
            groups[key][post.business_id].append(post)
            spellings[key][label] += 1

    analysed = {b: len(data.analysed(b)) for b in data.names}
    compared = [c for c in data.competitor_ids if analysed.get(c)]
    own_analysed = analysed.get(data.own_id, 0)
    reliable = data.share_reliable

    items = []
    for key, per_business in groups.items():
        theirs = [c for c in compared if per_business.get(c)]
        own_posts = per_business.get(data.own_id, [])
        their_posts = [p for c in theirs for p in per_business[c]]
        # Averaging shares gives each competitor one vote, however much it posts.
        their_share = mean(len(per_business.get(c, [])) / analysed[c] for c in compared) * 100 if compared else 0.0
        own_share = len(own_posts) / own_analysed * 100 if own_analysed else None
        newest_first = sorted(
            their_posts or own_posts,
            key=lambda p: p.published or datetime.min.replace(tzinfo=timezone.utc), reverse=True,
        )
        items.append({
            "label": spellings[key].most_common(1)[0][0],
            "competitor_frequency": len(their_posts),
            "project_frequency": len(own_posts),
            "competitor_count": len(theirs),
            "competitors_compared": len(compared),
            "competitor_names": [data.names.get(c, "Unknown") for c in theirs],
            "competitor_share": round(their_share, 1),
            "own_share": None if own_share is None else round(own_share, 1),
            "gap_score": round(their_share - (own_share or 0.0), 1),
            "share_reliable": reliable,
            "confidence": _confidence(len(their_posts), len(theirs), own_analysed) if reliable else "weak",
            "evidence_post_ids": [p.id for p in newest_first[:MAX_EVIDENCE]],
        })
    items.sort(key=lambda i: (-i["competitor_frequency"] - i["project_frequency"], i["label"].casefold()))
    return items


def _confidence(posts: int, competitors: int, own_analysed: int) -> str:
    if posts >= 5 and competitors >= 2 and own_analysed >= 5:
        return "strong"
    if posts >= 3 and own_analysed >= 3:
        return "moderate"
    return "weak"


def describe_share(item: dict) -> str:
    """The figures of a comparison in words, without a percentage that rests on a post or two."""
    if item["share_reliable"]:
        return f"{item['competitor_share']:.0f}% of competitor posts, {item['own_share'] or 0:.0f}% of ours"
    return (
        f"{item['competitor_count']} of {item['competitors_compared']} competitors, "
        f"{item['competitor_frequency']} of their posts, {item['project_frequency']} of ours"
    )


def shown_gap(item: dict) -> dict:
    """A gap as an AI may see it: figures that are not reliable are left out."""
    if item.get("share_reliable", True):
        return item
    return {k: v for k, v in item.items() if k not in ("competitor_share", "own_share", "gap_score")}


def gaps(items: list[dict]) -> list[dict]:
    """What competitors talk about more than the own business, biggest difference first."""
    found = [i for i in items if i["competitor_frequency"] and i["gap_score"] > 0]
    if not all(i["share_reliable"] for i in found):
        # The order must not rest on shares that are not shown.
        return sorted(found, key=lambda i: (-i["competitor_count"], -i["competitor_frequency"], i["label"].casefold()))
    order = {"strong": 0, "moderate": 1, "weak": 2}
    return sorted(found, key=lambda i: (-i["gap_score"], order[i["confidence"]], i["label"].casefold()))


# --- activity -------------------------------------------------------------

def activity(data: ProjectData) -> list[dict]:
    """Posting rhythm per business, from the dates that are known."""
    now = datetime.now(timezone.utc)
    rows = []
    for business_id in ([data.own_id] if data.own_id else []) + data.competitor_ids:
        posts = data.by_business.get(business_id, [])
        dated = [p.published for p in posts if p.published]
        weeks = None
        partial = business_id in data.incomplete
        if partial:
            pass  # Posts between visits were missed, so any rate would be too low.
        elif data.days:
            weeks = data.days / 7
        elif len(dated) >= 2 and (now - min(dated)).days >= 14:
            weeks = (now - min(dated)).days / 7
        # A weekday can only be read from a date that is exact to the day.
        exact = [p.published for p in posts if p.published and p.precision in ("exact", "hour", "day")]
        weekdays = Counter(d.strftime("%A") for d in exact)
        rows.append({
            "business_id": business_id,
            "business_name": data.names.get(business_id, "Unknown"),
            "is_own": business_id == data.own_id,
            "partial": partial,
            "count": len(posts),
            "analyzed": len(data.analysed(business_id)),
            "undated": len(posts) - len(dated),
            "first_post_at": min(dated, default=None),
            "last_post_at": max(dated, default=None),
            "days_since_last_post": (now - max(dated)).days if dated else None,
            "posts_per_week": round(len(dated) / weeks, 2) if weeks else None,
            "weekdays": dict(weekdays),
        })
    return rows


def timeline(data: ProjectData) -> dict:
    """Posts per week or month. Dates known only to the month are never put in a week."""
    dated = [p for p in data.posts if p.published]
    weekly = bool(data.days and data.days <= 120)
    too_vague = ("month", "year") if weekly else ("year",)
    usable = [p for p in dated if p.precision not in too_vague]

    def bucket(moment: datetime) -> datetime:
        day = moment.replace(hour=0, minute=0, second=0, microsecond=0)
        return day - timedelta(days=day.weekday()) if weekly else day.replace(day=1)

    counts: dict[datetime, Counter] = defaultdict(Counter)
    for post in usable:
        counts[bucket(post.published)][post.business_id] += 1
    periods = []
    if counts:
        now = datetime.now(timezone.utc)
        current = min(counts)
        last = bucket(now)
        while current <= last:
            # Quiet periods are part of the picture, so they are listed too.
            periods.append({"start": current.date().isoformat(), "counts": dict(counts.get(current, {}))})
            current = bucket(current + timedelta(days=7 if weekly else 32))
    return {"unit": "week" if weekly else "month", "periods": periods[-60:], "too_vague": len(dated) - len(usable)}


def matrix(data: ProjectData, topics: list[dict], limit: int = 8) -> dict:
    """What each business talks about: topic shares side by side."""
    shown = [t["label"] for t in topics[:limit]]
    rows = []
    for business_id in ([data.own_id] if data.own_id else []) + data.competitor_ids:
        posts = data.analysed(business_id)
        used = Counter(label_key(label) for p in posts for label in topic_labels(p))
        rows.append({
            "business_id": business_id,
            "business_name": data.names.get(business_id, "Unknown"),
            "is_own": business_id == data.own_id,
            "analyzed": len(posts),
            "shares": [round(used[label_key(t)] / len(posts) * 100, 1) if posts else None for t in shown],
            "counts": [used[label_key(t)] for t in shown],
        })
    return {"topics": shown, "rows": rows, "share_reliable": data.share_reliable}


def changes(data: ProjectData, days: int) -> dict:
    """The last `days` against the same number of days before. `data` must hold all posts.

    A collection reads only the newest posts of a business. If none of them is older than
    the earlier period, that period may be incomplete, so the business is left out. So is
    one whose posts are only partly known.
    """
    now = datetime.now(timezone.utc)
    middle, start = now - timedelta(days=days), now - timedelta(days=2 * days)
    businesses, before, after = [], [], []
    for business_id in ([data.own_id] if data.own_id else []) + data.competitor_ids:
        dated = [p for p in data.by_business.get(business_id, []) if p.published]
        earlier = [p for p in dated if start <= p.published < middle]
        recent = [p for p in dated if p.published >= middle]
        comparable = business_id not in data.incomplete and any(p.published < start for p in dated)
        if comparable and business_id != data.own_id:
            before += earlier
            after += recent
        businesses.append({
            "business_id": business_id, "business_name": data.names.get(business_id, "Unknown"),
            "is_own": business_id == data.own_id, "comparable": comparable,
            "before": len(earlier) if comparable else None, "after": len(recent),
        })

    def share(posts: list[PostRecord]) -> tuple[Counter, dict[str, str], int]:
        used, names = Counter(), {}
        analysed = [p for p in posts if p.analysis]
        for post in analysed:
            for label in topic_labels(post):
                used[label_key(label)] += 1
                names.setdefault(label_key(label), label)
        return used, names, len(analysed)

    old, old_names, old_total = share(before)
    new, new_names, new_total = share(after)
    topics = []
    if old_total >= MIN_POSTS_FOR_CHANGE and new_total >= MIN_POSTS_FOR_CHANGE:
        for key in {*old, *new}:
            was, is_now = old[key] / old_total * 100, new[key] / new_total * 100
            topics.append({
                "topic": new_names.get(key) or old_names[key], "before": old[key], "after": new[key],
                "before_share": round(was, 1), "after_share": round(is_now, 1), "change": round(is_now - was, 1),
                "evidence_post_ids": [
                    p.id for p in after + before if p.analysis and key in map(label_key, topic_labels(p))
                ][:MAX_EVIDENCE],
            })
        # One post more or less is chance, not a change.
        topics = [t for t in topics if abs(t["after"] - t["before"]) >= 2 and t["change"]]
        topics.sort(key=lambda t: (-abs(t["change"]), t["topic"].casefold()))
    return {
        "days": days, "businesses": businesses, "topics": topics[:10],
        "posts_before": old_total, "posts_after": new_total,
        "enough_data": old_total >= MIN_POSTS_FOR_CHANGE and new_total >= MIN_POSTS_FOR_CHANGE,
    }


# --- how much this rests on -----------------------------------------------

def coverage(data: ProjectData) -> dict:
    """What was and was not available, in words a reader can act on."""
    own_posts = data.by_business.get(data.own_id, [])
    own_analysed = len(data.analysed(data.own_id))
    with_posts = [c for c in data.competitor_ids if data.by_business.get(c)]
    analysed = sum(1 for p in data.posts if p.analysis)
    image_only = sum(1 for p in data.posts if not p.analysis and not p.text.strip())
    collected = data.last_collected

    warnings = []
    if not data.own_id:
        warnings.append("Your own business is not set, so competitors cannot be compared with you.")
    elif not own_posts and data.own_id in data.unchecked:
        warnings.append("The posts of your own business could not be checked, so every topic looks like a gap.")
    elif not own_posts:
        warnings.append("No posts from your own business were found, so every topic looks like a gap.")
    elif own_analysed < 5:
        warnings.append(f"Only {own_analysed} of your own posts could be compared. Treat gaps as hints.")
    unchecked = [c for c in data.competitor_ids if c in data.unchecked]
    glimpsed = [c for c in data.competitor_ids if c in data.limited - data.unchecked]
    if glimpsed:
        warnings.append(
            f"Of {len(glimpsed)} of {len(data.competitor_ids)} competitors Google showed only the latest post, "
            "so older posts are missing and posting rates are not given."
        )
    if unchecked:
        warnings.append(
            f"{len(unchecked)} of {len(data.competitor_ids)} competitors could not be checked in the last collection, "
            "so it is unknown whether they posted."
        )
    if data.by_hand:
        warnings.append(
            f"Posts of {len(data.by_hand)} businesses were added by hand, so posting rates are not given for them."
            if len(data.by_hand) > 1
            else "Posts of 1 business were added by hand, so its posting rate is not given."
        )
    silent = sum(1 for c in data.competitor_ids if c not in with_posts and c not in data.unchecked)
    if silent and data.competitor_ids:
        warnings.append(f"{silent} of {len(data.competitor_ids)} competitors have no posts in this period.")
    sizes = [len(data.by_business[c]) for c in with_posts]
    if not data.share_reliable:
        warnings.append(
            f"At least one business has fewer than {MIN_POSTS_FOR_SHARE} analysed posts, "
            "so numbers of posts are shown instead of percentages."
        )
    elif len(sizes) > 1 and max(sizes) >= 5 * min(sizes):
        warnings.append(
            f"Posting is uneven ({min(sizes)} to {max(sizes)} posts per competitor), so shares are used instead of totals."
        )
    waiting = len(data.posts) - analysed - image_only
    if waiting:
        warnings.append(f"{waiting} of {len(data.posts)} posts have not been analysed yet.")
    if image_only:
        warnings.append(f"{image_only} of {len(data.posts)} posts are image only, so their topic is unknown.")
    if data.undated_left_out:
        warnings.append(f"{data.undated_left_out} posts have no known date and are left out of this period.")
    if collected and (datetime.now(timezone.utc) - collected).days > 30:
        warnings.append("The newest collection is more than 30 days old.")
    return {
        "days": data.days,
        "posts": len(data.posts),
        "posts_analyzed": analysed,
        "posts_image_only": image_only,
        "own_posts": len(own_posts),
        "own_posts_analyzed": own_analysed,
        "competitors": len(data.competitor_ids),
        "competitors_with_posts": len(with_posts),
        "competitors_limited": len(glimpsed),
        "competitors_not_checked": len(unchecked),
        "last_collected_at": collected,
        "warnings": warnings,
    }
