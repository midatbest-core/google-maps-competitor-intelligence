from app.core.config import settings

from .base import DiscoveryError, DiscoveryProvider
from .fake import FakeDiscoveryProvider
from .google_places import GooglePlacesDiscoveryProvider


def get_discovery_provider() -> DiscoveryProvider:
    """Return the configured provider.

    Sample data is only ever used when it is asked for by name. A missing API key
    is an error, because inventing businesses would look like a working search.
    """
    name = (settings.DISCOVERY_PROVIDER or "google_places").lower()
    if name == "fake":
        if settings.APP_ENV.lower() == "production":
            raise DiscoveryError("DISCOVERY_PROVIDER=fake is not allowed in production")
        return FakeDiscoveryProvider()
    if name != "google_places":
        raise DiscoveryError(f"Unknown DISCOVERY_PROVIDER '{name}'")
    if not (settings.GOOGLE_PLACES_API_KEY or "").strip():
        raise DiscoveryError(
            "Business search is not set up yet: GOOGLE_PLACES_API_KEY is missing"
        )
    return GooglePlacesDiscoveryProvider()
