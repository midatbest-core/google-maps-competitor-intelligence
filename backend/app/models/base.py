from datetime import datetime, timedelta, timezone
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy import DateTime
import threading
import uuid

_clock_lock = threading.Lock()
_last_timestamp = datetime.min.replace(tzinfo=timezone.utc)


def utcnow_monotonic() -> datetime:
    """Current UTC time, guaranteed to increase on every call in this process.

    Rows added in one batch can otherwise share a timestamp (the Windows clock only
    ticks every few milliseconds), which leaves created_at ordering to chance.
    """
    global _last_timestamp
    with _clock_lock:
        now = datetime.now(timezone.utc)
        if now <= _last_timestamp:
            now = _last_timestamp + timedelta(microseconds=1)
        _last_timestamp = now
        return now


def generate_uuid() -> str:
    return str(uuid.uuid4())

class Base(DeclarativeBase):
    pass

class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow_monotonic
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), 
        default=utcnow_monotonic,
        onupdate=lambda: datetime.now(timezone.utc)
    )
