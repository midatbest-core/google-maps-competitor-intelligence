from datetime import datetime, timezone
import logging
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, InvalidInputError, NotFoundError
from app.models.auth import Workspace
from app.models.outbox import OutboxMessage
from app.models.project import Project
from app.models.scrape import COLLECTED_STATUSES, ScrapeRun, ScrapeRunCompetitor
from app.repositories.project_repo import ProjectRepository
from app.repositories.scrape_repo import ScrapeRunRepository, ScrapeRunCompetitorRepository
from app.services.outbox_service import create_outbox_message

logger = logging.getLogger(__name__)

ACTIVE_STATUSES = ("QUEUED", "RUNNING", "RETRYING")
STALE_AFTER_SECONDS = 300        # A new run may replace one that has been silent this long
INTERRUPTED_AFTER_SECONDS = 120  # Workers report every 15 seconds, also while waiting their turn
MAX_RECOVERIES = 2               # A run that keeps killing its worker must not do so forever


def _silent_for(run: ScrapeRun, now: datetime) -> float:
    """Seconds since anything showed that this run is still being handled."""
    last = run.heartbeat_at or run.start_time or run.created_at
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return (now - last).total_seconds()


def close_dead_run(run: ScrapeRun, now: datetime) -> None:
    """End a run whose worker is gone, keeping what it did collect."""
    done = [c for c in run.competitor_runs if c.status in COLLECTED_STATUSES]
    visited = [c for c in run.competitor_runs if c.status in (*COLLECTED_STATUSES, "NOT_CHECKED")]
    if visited and len(visited) == len(run.competitor_runs):
        run.status = "PARTIAL_SUCCESS" if any(c.is_incomplete for c in visited) else "SUCCESS"
        run.competitors_failed = 0
    else:
        run.status = "PARTIAL_SUCCESS" if visited else "FAILED"
        run.error_logs = ["Marked as FAILED due to worker heartbeat expiration"]
        for c in run.competitor_runs:
            if c.status == "RUNNING":
                c.status = "FAILED"
                c.reason_code = "INTERRUPTED"
                c.error_message = "Worker process interrupted"
        run.competitors_failed = sum(c.status in ("FAILED", "ERROR") for c in run.competitor_runs)
    run.competitors_succeeded = len(done)
    run.end_time = now


def requeue(db: Session, run: ScrapeRun, job_id: str | None = None) -> None:
    """Put a run back in the queue. Does not commit."""
    for c in run.competitor_runs:
        if c.status == "RUNNING":
            c.status = "PENDING"
    run.status = "QUEUED"
    run.end_time = None
    run.heartbeat_at = datetime.now(timezone.utc)
    payload = {"run_id": run.id, "project_id": run.project_id}
    if job_id:
        payload["job_id"] = job_id
    create_outbox_message(db, "SCRAPE_RUN_DISPATCH", payload)


class ScrapeService:
    def __init__(self, db: Session, workspace: Workspace = None):
        self.db = db
        self.workspace = workspace
        self.scrape_run_repo = ScrapeRunRepository(db)
        self.run_comp_repo = ScrapeRunCompetitorRepository(db)
        self.project_repo = ProjectRepository(db)

    def _verify_project(self, project_id: str):
        if not self.workspace:
            return
        project = self.project_repo.get(project_id)
        if not project or project.workspace_id != self.workspace.id:
            raise NotFoundError("Project not found")

    def _verify_run(self, run: ScrapeRun):
        if not run:
            return
        self._verify_project(run.project_id)

    def create_scrape_run(self, project_id: str) -> ScrapeRun:
        self._verify_project(project_id)
        try:
            run = self._create_scrape_run(project_id)
            self.db.commit()
        except Exception:
            # Release the project lock at once instead of when the request is torn down.
            self.db.rollback()
            raise
        self.db.refresh(run)
        return run

    def _create_scrape_run(self, project_id: str) -> ScrapeRun:
        # Holding the project row makes concurrent starts wait for each other (PostgreSQL).
        self.db.query(Project).filter(Project.id == project_id).with_for_update().first()
        self._release_or_reject_active_run(project_id)

        competitors = self.project_repo.get_competitors(project_id)
        if not competitors:
            raise InvalidInputError("Add at least one competitor before collecting updates")

        last_number = self.db.scalar(
            select(func.max(ScrapeRun.run_number)).where(ScrapeRun.project_id == project_id)
        )
        if last_number is None:
            last_number = self.db.scalar(
                select(func.count(ScrapeRun.id)).where(ScrapeRun.project_id == project_id)
            ) or 0
        run = ScrapeRun(
            project_id=project_id,
            status="QUEUED",
            run_number=last_number + 1,
            competitors_attempted=len(competitors),
        )
        self.db.add(run)
        self.db.flush()
        self.db.add_all(
            ScrapeRunCompetitor(scrape_run_id=run.id, business_id=c.business_id, status="PENDING")
            for c in competitors
        )
        # Saved together with the run, so a run can never exist without being dispatched.
        create_outbox_message(self.db, "SCRAPE_RUN_DISPATCH", {"run_id": run.id, "project_id": project_id})
        return run

    def _release_or_reject_active_run(self, project_id: str, ignore_run_id: str | None = None) -> None:
        """Close runs nobody is working on any more; refuse if one is really active."""
        now = datetime.now(timezone.utc)
        active_runs = self.db.query(ScrapeRun).filter(
            ScrapeRun.project_id == project_id,
            ScrapeRun.id != (ignore_run_id or ""),
            ScrapeRun.status.in_(ACTIVE_STATUSES),
        ).all()
        for run in active_runs:
            if _silent_for(run, now) <= STALE_AFTER_SECONDS:
                raise ConflictError(f"Project already has an active run ({run.status})")
            if run.status == "QUEUED":
                run.status = "FAILED"
                run.error_logs = ["Marked as FAILED due to being stuck in QUEUED"]
                run.end_time = now
            else:
                close_dead_run(run, now)

    def get_run(self, run_id: str) -> ScrapeRun | None:
        run = self.scrape_run_repo.get(run_id)
        self._verify_run(run)
        return run

    def get_runs_for_project(self, project_id: str) -> list[ScrapeRun]:
        self._verify_project(project_id)
        runs = self.scrape_run_repo.get_runs_for_project(project_id)
        # Ensure legacy or unassigned runs receive sequential run_number
        unassigned = [r for r in runs if r.run_number is None]
        if unassigned:
            sorted_runs = sorted(runs, key=lambda r: r.created_at if r.created_at else datetime.min)
            assigned_nums = {r.run_number for r in runs if r.run_number is not None}
            curr = 1
            for r in sorted_runs:
                if r.run_number is None:
                    while curr in assigned_nums:
                        curr += 1
                    r.run_number = curr
                    assigned_nums.add(curr)
            self.db.commit()
        return runs

    def delete_run(self, project_id: str, run_id: str) -> None:
        self._verify_project(project_id)
        run = self.scrape_run_repo.get(run_id)
        if not run or run.project_id != project_id:
            raise NotFoundError("Run not found")
        if run.status in ("RUNNING", "RETRYING"):
            raise ConflictError("Cannot delete an active run. Cancel it first.")
        self.db.delete(run)
        self.db.commit()

    def _lock_run(self, run_id: str) -> ScrapeRun | None:
        run = self.db.query(ScrapeRun).filter(ScrapeRun.id == run_id).populate_existing().with_for_update().first()
        self._verify_run(run)
        return run

    def resume_run(self, run_id: str) -> ScrapeRun | None:
        try:
            run = self._lock_run(run_id)
            if run is None:
                return None
            if run.status == "QUEUED":
                self.db.rollback()  # Already waiting, so there is nothing to change.
                return run
            if run.status in ACTIVE_STATUSES:
                raise ConflictError(f"Run is already active ({run.status}) and cannot be resumed")
            unfinished = [c for c in run.competitor_runs if c.status not in COLLECTED_STATUSES]
            if run.status == "SUCCESS" or (run.competitor_runs and not unfinished):
                raise ConflictError("Every business in this run was already collected. Start a new run instead.")
            self._release_or_reject_active_run(run.project_id, ignore_run_id=run.id)
            requeue(self.db, run)
            run.recoveries = 0
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        self.db.refresh(run)
        return run

    def mark_dispatch_failed(self, run: ScrapeRun, reason: str) -> None:
        """The queue is unreachable: end the run now instead of leaving it waiting forever."""
        self.db.rollback()
        run.status = "FAILED"
        run.error_logs = [f"Queue service unavailable: {reason}"]
        run.end_time = datetime.now(timezone.utc)
        messages = self.db.query(OutboxMessage).filter(
            OutboxMessage.status.in_(["PENDING", "CLAIMED"]),
            OutboxMessage.event_type == "SCRAPE_RUN_DISPATCH",
        )
        for message in messages:
            if (message.payload or {}).get("run_id") == run.id:
                message.status = "FAILED"
                message.error_message = f"API enqueue failed: {reason}"
        self.db.commit()

    def cancel_run(self, run_id: str) -> ScrapeRun:
        """Stop a run. A business being collected right now is finished first."""
        try:
            run = self._lock_run(run_id)
            if run is None:
                raise NotFoundError("Scrape run not found")
            if run.status not in (*ACTIVE_STATUSES, "PAUSED_MANUAL_INTERVENTION"):
                raise ConflictError(f"Run has already ended ({run.status})")
            run.status = "CANCELLED"
            run.end_time = datetime.now(timezone.utc)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        self.db.refresh(run)
        return run

    @staticmethod
    def recover_interrupted_runs(db: Session) -> int:
        """Queue again the runs whose worker died or whose job was lost."""
        now = datetime.now(timezone.utc)
        runs = db.query(ScrapeRun).filter(
            ScrapeRun.status.in_(ACTIVE_STATUSES)
        ).with_for_update(skip_locked=True).all()
        recovered = 0
        for run in runs:
            if _silent_for(run, now) <= INTERRUPTED_AFTER_SECONDS:
                continue
            if run.status == "QUEUED":
                waiting = db.scalars(
                    select(OutboxMessage.payload).where(OutboxMessage.status.in_(("PENDING", "CLAIMED")))
                )
                if any((payload or {}).get("run_id") == run.id for payload in waiting):
                    continue
            elif run.recoveries >= MAX_RECOVERIES:
                close_dead_run(run, now)
                continue
            else:
                run.recoveries += 1
            # The old job may still hold its ID in the queue, so this one needs its own.
            requeue(db, run, job_id=f"scrape_{run.id}_{uuid4().hex[:8]}")
            recovered += 1
        db.commit()
        return recovered

    def get_schedule(self, project_id: str):
        self._verify_project(project_id)
        from app.repositories.scrape_repo import ScrapeScheduleRepository
        repo = ScrapeScheduleRepository(self.db)
        return repo.get_by_project(project_id)

    def update_schedule(self, project_id: str, schedule_in) -> dict:
        self._verify_project(project_id)
        from app.repositories.scrape_repo import ScrapeScheduleRepository
        repo = ScrapeScheduleRepository(self.db)

        # Validation
        import re
        if not re.match(r"^([01][0-9]|2[0-3]):[0-5][0-9]$", schedule_in.time_of_day):
            raise InvalidInputError("Invalid time_of_day format, must be HH:MM")

        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            ZoneInfo(schedule_in.timezone)
        except ZoneInfoNotFoundError:
            raise InvalidInputError(f"Invalid timezone: {schedule_in.timezone}")

        if schedule_in.frequency != "DAILY":
            raise InvalidInputError("Unsupported frequency, only DAILY is supported")

        schedule = repo.get_by_project(project_id)
        data = schedule_in.model_dump()

        if data["enabled"]:
            data["next_run_at"] = self.calculate_next_run(data["time_of_day"], data["timezone"])
        else:
            data["next_run_at"] = None

        if schedule:
            return repo.update(schedule, data)
        else:
            data["project_id"] = project_id
            return repo.create(data)

    def calculate_next_run(self, time_of_day: str, tz_name: str, now: datetime = None) -> datetime:
        from zoneinfo import ZoneInfo
        from datetime import timedelta
        tz = ZoneInfo(tz_name)
        now = now or datetime.now(timezone.utc)
        now_local = now.astimezone(tz)

        hour, minute = map(int, time_of_day.split(':'))
        next_run_local = now_local.replace(hour=hour, minute=minute, second=0, microsecond=0)

        if next_run_local <= now_local:
            next_run_local += timedelta(days=1)

        return next_run_local.astimezone(timezone.utc)
