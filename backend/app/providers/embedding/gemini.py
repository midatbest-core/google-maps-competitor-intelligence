"""Real text embeddings from the Gemini API, using the same key as the analysis."""
import math
from typing import List

import httpx

from app.providers.ai.gemini import (
    GEMINI_API_BASE_URL,
    GeminiAPIError,
    GeminiConfigurationError,
    GeminiResponseError,
    raise_for_gemini_status,
)

from .base import EmbeddingProvider

# The model accepts about 8,000 tokens; posts and drafts are far shorter.
MAX_CHARACTERS = 20_000


class GeminiEmbeddingProvider(EmbeddingProvider):
    def __init__(
        self,
        api_key: str | None,
        model: str = "gemini-embedding-2",
        dimension: int = 768,
        timeout_seconds: float = 30.0,
        http_client: httpx.AsyncClient | None = None,
    ):
        self.api_key = (api_key or "").strip()
        self._model_name = model.removeprefix("models/").strip()
        self._dimension = dimension
        self.timeout_seconds = timeout_seconds
        self._http_client = http_client

    @property
    def provider_name(self) -> str:
        return "gemini"

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def dimension(self) -> int:
        return self._dimension

    async def generate_embedding(self, text: str) -> List[float]:
        if not self.api_key:
            raise GeminiConfigurationError("GEMINI_API_KEY is not configured")
        if not text.strip():
            raise ValueError("There is no text to embed")

        payload = {
            "model": f"models/{self.model_name}",
            "content": {"parts": [{"text": text[:MAX_CHARACTERS]}]},
            "output_dimensionality": self.dimension,
        }
        client = self._http_client or httpx.AsyncClient(timeout=self.timeout_seconds)
        try:
            response = await client.post(
                f"{GEMINI_API_BASE_URL}/models/{self.model_name}:embedContent",
                headers={"x-goog-api-key": self.api_key},
                json=payload,
            )
        except httpx.TimeoutException as exc:
            raise GeminiAPIError("Gemini embedding request timed out") from exc
        except httpx.RequestError as exc:
            raise GeminiAPIError("Could not connect to the Gemini API") from exc
        finally:
            if self._http_client is None:
                await client.aclose()

        raise_for_gemini_status(response, self.model_name)
        return self._read_vector(response)

    def _read_vector(self, response: httpx.Response) -> List[float]:
        try:
            body = response.json()
            found = body["embedding"] if "embedding" in body else body["embeddings"][0]
            vector = [float(value) for value in found["values"]]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise GeminiResponseError("Gemini returned no usable embedding") from exc
        # A vector of another size would only fail later, inside the database.
        if len(vector) != self.dimension:
            raise GeminiResponseError(
                f"Gemini returned {len(vector)} embedding dimensions instead of {self.dimension}"
            )
        length = math.sqrt(sum(value * value for value in vector))
        if not length:
            raise GeminiResponseError("Gemini returned an empty embedding")
        return [value / length for value in vector]
