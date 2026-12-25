import abc

from app.models.profile import BusinessProfile
from app.scraper.schemas import ReviewScrapeResult


class ReviewSource(abc.ABC):
    """Fetches customer reviews for one business.

    Return status NO_DATA only when the source confirmed there are no reviews.
    Return ERROR, with a message for the user, for everything uncertain.
    """

    @property
    @abc.abstractmethod
    def source_name(self) -> str: ...

    @abc.abstractmethod
    async def collect(self, business: BusinessProfile) -> ReviewScrapeResult: ...

    async def close(self) -> None:
        return None
