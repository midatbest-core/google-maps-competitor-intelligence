from .base import DiscoveryError, DiscoveryProvider, DiscoveryResult
from app.schemas.discovery import DiscoveryCandidateSchema
from typing import List

class FakeDiscoveryProvider(DiscoveryProvider):
    def __init__(self, should_fail: bool = False, candidates: List[DiscoveryCandidateSchema] = None):
        self.should_fail = should_fail
        self.candidates = candidates or [
            DiscoveryCandidateSchema(
                source_identifier="fake_id_1",
                business_name="Fake Cafe 1",
                category="Cafe",
                address="123 Fake St",
                rating=4.5,
                review_count=100
            ),
            DiscoveryCandidateSchema(
                source_identifier="fake_id_2",
                business_name="Fake Cafe 2",
                category="Cafe",
                address="456 Fake St",
                rating=4.0,
                review_count=50
            )
        ]

    @property
    def provider_name(self) -> str:
        return "fake_discovery"

    async def discover(self, query: str = None, location: str = None, latitude: float = None, longitude: float = None, radius: float = None, category: str = None, max_results: int = 20) -> DiscoveryResult:
        if self.should_fail:
            raise DiscoveryError("Fake discovery provider failure")
        result = DiscoveryResult(center_latitude=latitude, center_longitude=longitude)
        for candidate in self.candidates:
            result.add(candidate, radius)
        result.more_available = len(result.candidates) > max_results
        del result.candidates[max_results:], result.ranks[max_results:]
        return result
        
    async def close(self):
        pass
