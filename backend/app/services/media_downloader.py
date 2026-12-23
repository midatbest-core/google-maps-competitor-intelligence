import logging
from typing import Optional
from urllib.parse import urlsplit

import httpx

from app.services.ingestion_service import MediaDownloader

logger = logging.getLogger(__name__)

# Images of Google Maps posts come from these hosts. Addresses are read from a web page,
# so anything else, such as an internal address, is refused.
ALLOWED_HOSTS = ("googleusercontent.com", "ggpht.com", "gstatic.com", "google.com")
MAX_BYTES = 10 * 1024 * 1024


def is_allowed(url: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(host == h or host.endswith("." + h) for h in ALLOWED_HOSTS)


class SimpleMediaDownloader(MediaDownloader):
    def __init__(self, transport: Optional[httpx.AsyncBaseTransport] = None):
        self.transport = transport

    async def download(self, url: str) -> bytes:
        """Raises ValueError or httpx.HTTPError with the reason when there is no image."""
        if not is_allowed(url):
            raise ValueError("The image address is not on a Google image host")
        # Redirects are not followed, because they could lead anywhere.
        async with httpx.AsyncClient(timeout=10, transport=self.transport) as client:
            async with client.stream("GET", url) as response:
                if response.status_code != 200:
                    raise ValueError(f"HTTP {response.status_code}")
                kind = response.headers.get("content-type", "").split(";")[0]
                if not kind.startswith("image/") or kind == "image/svg+xml":
                    raise ValueError(f"Not an image: {kind or 'unknown type'}")
                content = b""
                async for chunk in response.aiter_bytes():
                    content += chunk
                    if len(content) > MAX_BYTES:
                        raise ValueError("The image is larger than 10 MB")
        return content
