import logging
import math
from typing import Any, Optional

import httpx

from app.core.config import settings
from app.providers.discovery.base import (
    DiscoveryError,
    DiscoveryProvider,
    DiscoveryResult,
)
from app.providers.places.google import (
    GooglePlacesAPIError,
    GooglePlacesClient,
    GooglePlacesConfigurationError,
    GooglePlacesResolutionError,
)
from app.schemas.discovery import DiscoveryCandidateSchema

logger = logging.getLogger(__name__)

PAGE_SIZE = 20
MAX_RESULTS = 60  # Text Search never returns more than three pages of twenty.
DISCOVERY_FIELD_MASK = (
    "places.id,places.displayName,places.formattedAddress,places.location,"
    "places.rating,places.userRatingCount,places.googleMapsUri,places.websiteUri,"
    "places.nationalPhoneNumber,places.primaryTypeDisplayName,places.businessStatus,"
    "nextPageToken"
)


def bounding_box(latitude: float, longitude: float, radius_km: float) -> dict[str, Any]:
    """Smallest latitude/longitude rectangle that contains the search circle."""
    d_lat = radius_km / 111.32
    d_lng = radius_km / (111.32 * max(math.cos(math.radians(latitude)), 0.01))
    return {
        "low": {
            "latitude": max(latitude - d_lat, -90.0),
            "longitude": _wrap_longitude(longitude - d_lng),
        },
        "high": {
            "latitude": min(latitude + d_lat, 90.0),
            "longitude": _wrap_longitude(longitude + d_lng),
        },
    }


def _wrap_longitude(value: float) -> float:
    return (value + 180.0) % 360.0 - 180.0


class GooglePlacesDiscoveryProvider(DiscoveryProvider):
    """Finds businesses with the official Places API (New) Text Search."""

    def __init__(self, api_key: Optional[str] = None, http_client: Optional[httpx.AsyncClient] = None):
        self._external_client = http_client
        self._client: Optional[httpx.AsyncClient] = http_client
        self.places = GooglePlacesClient(
            api_key if api_key is not None else settings.GOOGLE_PLACES_API_KEY,
            timeout_seconds=settings.GOOGLE_PLACES_TIMEOUT_SECONDS,
        )

    @property
    def provider_name(self) -> str:
        return "google_places"

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=self.places.timeout_seconds)
        return self._client

    async def discover(
        self,
        query: Optional[str] = None,
        location: Optional[str] = None,
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
        radius: Optional[float] = None,
        category: Optional[str] = None,
        max_results: int = PAGE_SIZE,
    ) -> DiscoveryResult:
        """radius is in kilometres."""
        query = (query or "").strip()
        category = (category or "").strip()
        location = (location or "").strip()
        terms = [query] if query else []
        if category and category.lower() not in query.lower():
            terms.append(category)
        if not terms:
            raise DiscoveryError("Enter what to search for, such as a business type or name")

        client = self._get_client()
        try:
            center_name = None
            if latitude is None or longitude is None:
                latitude = longitude = None
                if location:
                    latitude, longitude, center_name = await self._locate(client, location)

            payload: dict[str, Any] = {"textQuery": " ".join(terms), "pageSize": PAGE_SIZE}
            if latitude is not None:
                payload["locationRestriction"] = {
                    "rectangle": bounding_box(latitude, longitude, radius or 10)
                }

            max_results = max(1, min(max_results, MAX_RESULTS))
            result = DiscoveryResult(
                center_latitude=latitude, center_longitude=longitude, center_name=center_name
            )
            token: str | None = None
            # Every page is a paid request, so another one is asked for only while too few
            # usable businesses were found.
            for _ in range(max(1, settings.GOOGLE_PLACES_MAX_SEARCH_PAGES)):
                page = await self.places.search_text(
                    client,
                    {**payload, "pageToken": token} if token else payload,
                    field_mask=DISCOVERY_FIELD_MASK,
                    operation="business search",
                )
                for place in page["places"]:
                    candidate = self._to_candidate(place)
                    if candidate is None:
                        result.unreadable += 1
                    elif place.get("businessStatus") == "CLOSED_PERMANENTLY":
                        result.closed_skipped += 1
                    else:
                        result.add(candidate, radius)
                token = page.get("nextPageToken")
                if not token or len(result.candidates) >= max_results:
                    break
            result.more_available = bool(token) or len(result.candidates) > max_results
            del result.candidates[max_results:], result.ranks[max_results:]
            if result.unreadable and not (result.ranked or result.closed_skipped):
                raise DiscoveryError("Google returned results in a format that could not be read")
            return result
        except (GooglePlacesConfigurationError, GooglePlacesAPIError, GooglePlacesResolutionError) as exc:
            raise DiscoveryError(str(exc)) from exc

    async def _locate(self, client: httpx.AsyncClient, location: str) -> tuple[float, float, str | None]:
        page = await self.places.search_text(
            client,
            {"textQuery": location, "pageSize": 1},
            field_mask="places.location,places.formattedAddress",
            operation="location lookup",
        )
        for place in page["places"]:
            coords = place.get("location") or {}
            if coords.get("latitude") is not None and coords.get("longitude") is not None:
                return coords["latitude"], coords["longitude"], place.get("formattedAddress")
        # Searching without a centre would return businesses from anywhere and
        # present them as local, so stop here instead.
        raise DiscoveryError(
            f"Google could not find the location '{location}'. Try adding a city or country."
        )

    @staticmethod
    def _to_candidate(place: Any) -> DiscoveryCandidateSchema | None:
        if not isinstance(place, dict):
            return None
        place_id = place.get("id")
        name = (place.get("displayName") or {}).get("text")
        if not place_id or not name:
            return None
        coords = place.get("location") or {}
        return DiscoveryCandidateSchema(
            source_identifier=place_id,
            source_url=place.get("googleMapsUri")
            or f"https://www.google.com/maps/place/?q=place_id:{place_id}",
            business_name=name,
            # Never fall back to the searched category: that would label every
            # untyped result with whatever the user typed.
            category=(place.get("primaryTypeDisplayName") or {}).get("text"),
            address=place.get("formattedAddress"),
            latitude=coords.get("latitude"),
            longitude=coords.get("longitude"),
            rating=place.get("rating"),
            review_count=place.get("userRatingCount"),
            phone=place.get("nationalPhoneNumber"),
            website=place.get("websiteUri"),
            temporarily_closed=place.get("businessStatus") == "CLOSED_TEMPORARILY",
        )

    async def close(self):
        if self._client and not self._external_client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None
