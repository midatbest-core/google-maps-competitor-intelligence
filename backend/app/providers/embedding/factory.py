from typing import Optional

from app.core.config import settings

from .base import EmbeddingProvider
from .fake import FakeEmbeddingProvider
from .gemini import GeminiEmbeddingProvider


def get_embedding_provider() -> Optional[EmbeddingProvider]:
    """The configured provider, or None when embeddings are switched off.

    "auto" uses Gemini whenever Gemini does the analysis. The fake provider returns
    meaningless vectors, so it is only used when it is asked for by name.
    """
    if settings.APP_ENV == "test":
        return FakeEmbeddingProvider()

    name = settings.EMBEDDING_PROVIDER.lower()
    if name == "auto":
        name = "gemini" if settings.AI_PROVIDER == "gemini" else "none"
    if name == "none":
        return None
    if name == "gemini":
        return GeminiEmbeddingProvider(
            api_key=settings.GEMINI_API_KEY,
            model=settings.EMBEDDING_MODEL,
            timeout_seconds=settings.GEMINI_TIMEOUT_SECONDS,
        )
    if name == "fake":
        return FakeEmbeddingProvider()
    raise ValueError(f"Unknown embedding provider configured: {settings.EMBEDDING_PROVIDER}")
