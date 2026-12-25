from .base import AIProvider
from .gemini import GeminiConfigurationError, GeminiProvider
from .fake import FakeAIProvider
from app.core.config import settings

def get_ai_provider() -> AIProvider:
    """Factory to get the AI provider based on settings."""
    if settings.APP_ENV == "test":
        return FakeAIProvider()
        
    if settings.AI_PROVIDER == "gemini":
        return GeminiProvider(
            api_key=settings.GEMINI_API_KEY,
            model=settings.GEMINI_MODEL,
            timeout_seconds=settings.GEMINI_TIMEOUT_SECONDS,
        )
    elif settings.AI_PROVIDER == "fake":
        if settings.APP_ENV.lower() == "production":
            raise GeminiConfigurationError("AI_PROVIDER=fake is not allowed in production")
        return FakeAIProvider()
    else:
        raise ValueError(f"Unknown AI provider configured: {settings.AI_PROVIDER}")
