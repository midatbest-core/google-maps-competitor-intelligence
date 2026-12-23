"""Deciding whether two records describe the same real-world business.

A name alone is never enough: chains share names across branches, and business
profiles are shared between workspaces, so a wrong match shows one customer data
about a business they never chose.
"""
import re
import unicodedata
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.geo import haversine_km
from app.core.maps_urls import cid_from_url, normalize_maps_url, place_id_from_url
from app.models.profile import BusinessProfile

DUPLICATE_LISTING_KM = 0.075
DETAIL_FIELDS = (
    "address", "category", "latitude", "longitude", "rating", "review_count", "phone", "website",
)


def normalize_text(value: Optional[str]) -> str:
    folded = unicodedata.normalize("NFKC", value or "").casefold()
    return " ".join(re.findall(r"\w+", folded))


def is_duplicate_listing(a, b) -> bool:
    """True when Google holds two listings for what is plainly one business."""
    name = normalize_text(a.business_name)
    if not name or name != normalize_text(b.business_name):
        return False
    if None not in (a.latitude, a.longitude, b.latitude, b.longitude):
        return haversine_km(a.latitude, a.longitude, b.latitude, b.longitude) <= DUPLICATE_LISTING_KM
    address = normalize_text(a.address)
    return bool(address) and address == normalize_text(b.address)


def find_business(db: Session, place_id: Optional[str], url: Optional[str]) -> Optional[BusinessProfile]:
    """Look up a profile by Google identifiers only."""
    url = normalize_maps_url(url) if url else None
    place_id = place_id or place_id_from_url(url)
    if place_id:
        match = db.query(BusinessProfile).filter_by(canonical_source_id=place_id).first()
        if match:
            return match
    if not url:
        return None
    candidates = {url}
    cid = cid_from_url(url)
    if cid:
        candidates.add(f"https://maps.google.com/?cid={cid}")
    return db.query(BusinessProfile).filter(BusinessProfile.google_maps_url.in_(candidates)).first()


def resolve_business(
    db: Session,
    *,
    name: str,
    place_id: Optional[str] = None,
    url: Optional[str] = None,
    details: Optional[dict] = None,
    from_provider: bool = False,
) -> BusinessProfile:
    """Find or create the profile for a place. Does not commit.

    Details from the provider refresh an existing profile. Details typed by a user
    only fill gaps, because the profile may be shared with other workspaces.
    """
    url = normalize_maps_url(url) if url else None
    place_id = place_id or place_id_from_url(url)
    details = {k: v for k, v in (details or {}).items() if k in DETAIL_FIELDS and v is not None}

    business = find_business(db, place_id, url)
    if business is None:
        try:
            with db.begin_nested():
                business = BusinessProfile(
                    business_name=name.strip(), google_maps_url=url, canonical_source_id=place_id
                )
                db.add(business)
        except IntegrityError:
            # Another request created the same place first.
            business = find_business(db, place_id, url)
            if business is None:
                raise

    if from_provider:
        business.business_name = name.strip()
        business.details_fetched_at = datetime.now(timezone.utc)
    if place_id and (from_provider or not business.canonical_source_id):
        business.canonical_source_id = place_id
    if url and not business.google_maps_url:
        business.google_maps_url = url
    for field, value in details.items():
        if from_provider or getattr(business, field) is None:
            setattr(business, field, value)
    db.flush()
    return business
