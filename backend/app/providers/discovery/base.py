import abc
from typing import List, Optional

from pydantic import BaseModel, Field

from app.schemas.discovery import DiscoveryCandidateSchema


class DiscoveryError(RuntimeError):
    """A search that did not complete. The message is safe to show to the user."""


class DiscoveryResult(BaseModel):
    candidates: List[DiscoveryCandidateSchema] = Field(default_factory=list)
    # The point the search was actually centred on, if any.
    center_latitude: Optional[float] = None
    center_longitude: Optional[float] = None
    center_name: Optional[str] = None
    closed_skipped: int = 0
    unreadable: int = 0
    more_available: bool = False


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
        """Search for businesses. radius is in kilometres."""

    @abc.abstractmethod
    async def close(self):
        """Cleanup resources."""
