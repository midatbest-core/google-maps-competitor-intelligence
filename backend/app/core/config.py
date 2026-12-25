from typing import Union
from urllib.parse import urlsplit

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    APP_ENV: str = "development"
    LOG_LEVEL: str = "INFO"
    DATABASE_URL: str
    REDIS_URL: str
    CORS_ORIGINS: list[str] = [
        "https://google-maps-competitor-intelligence.onrender.com",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
    ]

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: Union[str, list[str]]) -> list[str]:
        if isinstance(v, str):
            if v.startswith("[") and v.endswith("]"):
                import json
                try:
                    parsed = json.loads(v)
                    if isinstance(parsed, list):
                        return parsed
                except Exception:
                    pass
            return [i.strip() for i in v.split(",") if i.strip()]
        return v
    
    # Storage
    LOCAL_STORAGE_DIR: str = "./data"

    # Data sources. Each can be swapped without touching the rest of the app.
    DISCOVERY_PROVIDER: str = "google_places"  # google_places, or fake for local demos
    POST_SOURCE: str = "google_maps_browser"  # google_maps_browser or none
    # google_places uses the billed Place Details "reviews" field (at most 5 per business).
    REVIEW_SOURCE: str = "none"  # google_places or none

    # Scraper config
    SCRAPER_MAX_POSTS: int = 50  # per business and run
    SCRAPER_MAX_RETRIES: int = 3
    SCRAPER_DELAY_MIN: int = 2
    SCRAPER_DELAY_MAX: int = 5
    SCRAPER_TIMEOUT: int = 30
    SCRAPER_PER_BUSINESS_TIMEOUT: float = 120.0
    SCRAPER_JOB_TIMEOUT: int = 7200
    SCRAPER_MAX_CONCURRENT: int = 1
    SCRAPER_COOLDOWN: int = 60
    SCRAPER_HEADLESS: bool = True
    SCRAPER_PROFILE_DIR: str = "./.scraper_profiles"

    # Demo Authentication
    ENABLE_DEMO_LOGIN: bool = False
    DEMO_ADMIN_EMAIL: str = "demo.admin@mapsintel.demo"
    DEMO_ADMIN_PASSWORD: str | None = None
    DEMO_ADMIN_NAME: str = "Demo Admin"

    # AI Config
    AI_PROVIDER: str = "gemini"  # gemini, or fake for tests and local demos
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-3.5-flash-lite"
    GEMINI_TIMEOUT_SECONDS: float = 30.0
    GOOGLE_PLACES_API_KEY: str | None = None
    GOOGLE_PLACES_TIMEOUT_SECONDS: float = 20.0
    GOOGLE_PLACES_MAX_SEARCH_PAGES: int = 3
    # auto: Gemini when AI_PROVIDER is gemini, otherwise none. Also gemini, none or fake.
    EMBEDDING_PROVIDER: str = "auto"
    EMBEDDING_MODEL: str = "gemini-embedding-2"

    # Generation Config
    CONTENT_SIMILARITY_THRESHOLD: float = 0.90
    GENERATION_MAX_TOPICS: int = 10
    GENERATION_MAX_KEYWORDS: int = 20
    GENERATION_MAX_COMPETITOR_EXAMPLES: int = 5
    GENERATION_MAX_PROJECT_EXAMPLES: int = 5
    GENERATION_MAX_GAPS: int = 10
    GENERATION_MAX_GENERATED_HISTORY: int = 5
    GENERATION_QUEUED_MAX_WAIT_SECONDS: int = 5400  # 90 minutes default for dispatched queued jobs
    GENERATION_UNDISPATCHED_TIMEOUT_SECONDS: int = 300  # 5 minutes for undispatched jobs
    GENERATION_RUNNING_TIMEOUT_SECONDS: int = 300  # 5 minutes for running jobs

    @model_validator(mode="after")
    def validate_demo_configuration(self):
        if self.ENABLE_DEMO_LOGIN:
            pw = self.DEMO_ADMIN_PASSWORD
            if not pw or not pw.strip():
                raise ValueError(
                    "DEMO_ADMIN_PASSWORD must be provided via environment variable when ENABLE_DEMO_LOGIN is True"
                )
            if (
                len(pw) < 12
                or not any(c.isupper() for c in pw)
                or not any(c.islower() for c in pw)
                or not any(c.isdigit() or not c.isalnum() for c in pw)
            ):
                raise ValueError(
                    "DEMO_ADMIN_PASSWORD must be at least 12 characters and contain uppercase, lowercase, and a digit or special character"
                )
        return self

    @model_validator(mode="after")
    def validate_production_configuration(self):
        if self.APP_ENV.lower() != "production":
            return self

        database_scheme = urlsplit(self.DATABASE_URL).scheme
        if database_scheme not in {"postgresql", "postgresql+psycopg"}:
            raise ValueError("Production DATABASE_URL must use PostgreSQL")

        if urlsplit(self.REDIS_URL).scheme not in {"redis", "rediss"}:
            raise ValueError("Production REDIS_URL must use redis:// or rediss://")

        if self.AI_PROVIDER == "gemini" and not self.GEMINI_API_KEY.strip():
            raise ValueError("GEMINI_API_KEY is required when AI_PROVIDER=gemini")
        if not (self.GOOGLE_PLACES_API_KEY or "").strip():
            raise ValueError("GOOGLE_PLACES_API_KEY is required in production")

        if not self.CORS_ORIGINS or any(
            "localhost" in origin or "127.0.0.1" in origin
            for origin in self.CORS_ORIGINS
        ):
            raise ValueError(
                "Production CORS_ORIGINS must contain deployed HTTPS origins"
            )
        if any(not origin.startswith("https://") for origin in self.CORS_ORIGINS):
            raise ValueError("Production CORS_ORIGINS must use HTTPS")
        return self

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

settings = Settings()
