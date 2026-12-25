import abc
from typing import List, Optional

from pydantic import BaseModel, Field

from app.core.geo import haversine_km
from app.schemas.discovery import DiscoveryCandidateSchema
from app.services.business_matching import is_duplicate_listing


class DiscoveryError(RuntimeError):
    """A search that did not complete. The message is safe to show to the user."""


class DiscoveryResult(BaseModel):
    candidates: List[DiscoveryCandidateSchema] = Field(default_factory=list)
    # The point the search was actually centred on, if any.
    center_latitude: Optional[float] = None
    center_longitude: Optional[float] = None
    center_name: Optional[str] = None
    # Position of each candidate in the provider's own order, and how many were ranked.
    ranks: List[int] = Field(default_factory=list)
    ranked: int = 0
    closed_skipped: int = 0
    outside_radius: int = 0
    duplicates_skipped: int = 0
    unreadable: int = 0
    more_available: bool = False

    def add(self, found: DiscoveryCandidateSchema, radius: Optional[float] = None) -> None:
        """Take the next listing unless it lies outside the circle or repeats another one."""
        rank, self.ranked = self.ranked, self.ranked + 1
        distance = self.distance_to(found)
        if distance is not None and radius and distance > radius:
            self.outside_radius += 1
            return
        for i, other in enumerate(self.candidates):
            if other.source_identifier == found.source_identifier or is_duplicate_listing(other, found):
                self.duplicates_skipped += 1
                # Keep the listing customers actually use, at the better position.
                if (found.review_count or 0) > (other.review_count or 0):
                    self.candidates[i] = found
                return
        self.candidates.append(found)
        self.ranks.append(rank)

    def distance_to(self, found: DiscoveryCandidateSchema) -> Optional[float]:
        """Kilometres from the centre, or None when either position is unknown."""
        if None in (self.center_latitude, self.center_longitude, found.latitude, found.longitude):
            return None
        return haversine_km(self.center_latitude, self.center_longitude, found.latitude, found.longitude)


class DiscoveryProvider(abc.ABC):
    """Finds businesses that match a search.

    Implementations raise DiscoveryError when a search fails. An empty result
    means the search worked and nothing matched.
    """

    @property
    @abc.abstractmethod
    def provider_name(self) -> str:
        pass

    @abc.abstractmethod
    async def discover(
        self,
        query: Optional[str] = None,
        location: Optional[str] = None,
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
        radius: Optional[float] = None,
        category: Optional[str] = None,
        max_results: int = 20,
    ) -> DiscoveryResult:
        """Search for businesses. radius is in kilometres.

        Implementations pass every listing to DiscoveryResult.add, which leaves out what
        the user did not ask for, and max_results counts only what remains.
        """

    @abc.abstractmethod
    async def close(self):
        """Cleanup resources."""
