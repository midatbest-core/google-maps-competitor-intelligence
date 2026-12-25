import asyncio
from datetime import datetime, timezone
import logging
from app.core.config import settings
from app.core.database import SessionLocal
from app.models.scrape import COLLECTED_STATUSES, ScrapeRun, ScrapeRunCompetitor, ScrapeObservation
from app.models.post import Post
from arq.connections import RedisSettings
from app.services.ingestion_service import IngestionService
from app.core.storage import LocalStorageProvider

logger = logging.getLogger(__name__)

PER_BUSINESS_TIMEOUT: float = getattr(settings, "SCRAPER_PER_BUSINESS_TIMEOUT", 120.0)  # Sensible timeout per business
MAX_RETRIES_PER_BUSINESS: int = 1   # Controlled retries for transient failures
RETRY_DELAY_SECONDS: float = 2.0
ABANDONED_AFTER_SECONDS: int = 120  # Heartbeats arrive every 15 seconds while a worker is alive
BROWSER_BUSY_RETRY_SECONDS: int = 15
WORKER_ALIVE_KEY = "mapsintel:worker-alive"
ANALYSIS_RETRY_SECONDS: int = 60  # Grows with every attempt

# One browser per worker process: runs take turns, other jobs continue beside them.
_collecting = False

async def wait_for_migrations(timeout: float = 600, pause: float = 5) -> None:
    """The API migrates the database when it starts. A worker deployed with it may be faster."""
    from pathlib import Path
    from alembic.config import Config
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from app.core.database import engine

    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[2] / "alembic"))
    script = ScriptDirectory.from_config(config)
    newest = script.get_current_head()
    older = {revision.revision for revision in script.walk_revisions()} - {newest}

    def missing() -> bool:
        with engine.connect() as connection:
            current = MigrationContext.configure(connection).get_current_revision()
        # A revision this code does not know comes from a newer version, which only adds things.
        return current is None or current in older

    deadline = asyncio.get_running_loop().time() + timeout
    while await asyncio.to_thread(missing):
        if asyncio.get_running_loop().time() >= deadline:
            raise RuntimeError("The database was not migrated. Run: alembic upgrade head")
        logger.info("Waiting for the database migrations...")
        await asyncio.sleep(pause)


async def show_sign_of_life(redis) -> None:
    """Lets /health/worker tell whether a worker is alive."""
    while True:
        try:
            await redis.set(WORKER_ALIVE_KEY, "1", ex=90)
        except Exception as exc:
            logger.warning("Sign of life not sent: %s", exc)
        await asyncio.sleep(20)


async def startup(ctx):
    logger.info("Worker starting up...")
    await wait_for_migrations()
    from app.scraper.factory import get_post_source
    adapter = get_post_source()
    if adapter:
        ctx['scraper_adapter'] = adapter
    ctx['sign_of_life'] = asyncio.create_task(show_sign_of_life(ctx['redis']))

async def shutdown(ctx):
    logger.info("Worker shutting down...")
    if ctx.get('sign_of_life'):
        ctx['sign_of_life'].cancel()
    adapter = ctx.get('scraper_adapter')
    if adapter:
        await adapter.close()

async def scrape_job(ctx, run_id: str):
    import sys
    import asyncio
    try:
        current_loop = asyncio.get_running_loop()
    except RuntimeError:
        current_loop = None

    # On Windows, Playwright requires a ProactorEventLoop to spawn browser processes.
    # If the current loop is not a ProactorEventLoop (e.g. Uvicorn with SelectorEventLoop),
    # execute in a thread with a ProactorEventLoop.
    if sys.platform == "win32" and current_loop and not isinstance(current_loop, getattr(asyncio, "ProactorEventLoop", ())):
        import concurrent.futures
        def _proactor_runner():
            proactor = asyncio.ProactorEventLoop()
            asyncio.set_event_loop(proactor)
            try:
                return proactor.run_until_complete(_execute_scrape_job(ctx, run_id))
            finally:
                proactor.close()

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            return await current_loop.run_in_executor(executor, _proactor_runner)

    return await _execute_scrape_job(ctx, run_id)


async def _heartbeat_worker(run_id: str, stop_event: asyncio.Event, interval_seconds: int = 15):
    """
    Periodically updates ScrapeRun.heartbeat_at in a dedicated database session.
    Runs continuously in the background while the scrape job executes.
    """
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
            break
        except asyncio.TimeoutError:
            pass

        hb_db = None
        try:
            hb_db = SessionLocal()
            now = datetime.now(timezone.utc)
            hb_db.query(ScrapeRun).filter(ScrapeRun.id == run_id).update(
                {"heartbeat_at": now},
                synchronize_session=False
            )
            hb_db.commit()
            logger.debug(f"[Heartbeat] Refreshed heartbeat for run {run_id} at {now}")
        except Exception as e:
            logger.warning(f"[Heartbeat] Error updating heartbeat for run {run_id}: {e}")
            if hb_db:
                try:
                    hb_db.rollback()
                except Exception:
                    pass
        finally:
            if hb_db:
                try:
                    hb_db.close()
                except Exception:
                    pass


async def _collect_posts(adapter, target_url: str):
    """Ask the source for posts, retrying once when the failure looks temporary."""
    from app.scraper.schemas import CollectionReason, ScrapeResult, TRANSIENT_REASONS

    result = None
    for attempt in range(MAX_RETRIES_PER_BUSINESS + 1):
        if attempt:
            await asyncio.sleep(RETRY_DELAY_SECONDS)
        try:
            result = await asyncio.wait_for(adapter.scrape(target_url), timeout=PER_BUSINESS_TIMEOUT)
        except asyncio.TimeoutError:
            logger.warning(f"Timeout ({PER_BUSINESS_TIMEOUT}s) on attempt {attempt+1} for {target_url}")
            result = ScrapeResult(
                status="ERROR",
                reason_code=CollectionReason.TIMEOUT,
                error_message=f"Timeout: Exceeded {int(PER_BUSINESS_TIMEOUT)}s processing business",
            )
        except Exception as scrape_err:
            logger.warning(f"Error on attempt {attempt+1} for {target_url}: {scrape_err}")
            result = ScrapeResult(
                status="ERROR", reason_code=CollectionReason.NETWORK, error_message=str(scrape_err)
            )
        if result.reason_code not in TRANSIENT_REASONS:
            break
    return result


async def _save_posts(db, ctx, run, c, result) -> None:
    """Store what was collected and record exactly how it went."""
    # No downloader: the interface shows Google's own image addresses and nothing reads the files.
    service = IngestionService(db, LocalStorageProvider(base_dir=settings.LOCAL_STORAGE_DIR))
    project_id, competitor_run_id, business_id = run.project_id, c.id, c.business_id
    outcomes = {"NEW_POST": 0, "UPDATED_POST": 0, "EXISTING_POST": 0, "FAILED": 0}
    to_analyze = []
    for post_data in result.posts:
        res = await service.ingest_post(
            project_id=project_id,
            business_id=business_id,
            competitor_run_id=competitor_run_id,
            post_data=post_data,
        )
        outcomes[res.status] = outcomes.get(res.status, 0) + 1
        if res.status != "FAILED":
            to_analyze.append(res.post_id)

    unreadable = len(result.failures)
    c.posts_discovered = len(result.posts) + unreadable
    c.new_posts = outcomes["NEW_POST"]
    c.duplicates_skipped = outcomes["UPDATED_POST"] + outcomes["EXISTING_POST"]
    c.posts_failed = unreadable + outcomes["FAILED"]
    c.status = result.status
    c.reason_code = result.reason_code
    c.error_message = result.error_message
    if outcomes["FAILED"]:
        saved = len(result.posts) - outcomes["FAILED"]
        c.status = "SUCCESS" if saved else "ERROR"
        if not saved:
            c.reason_code = "INTERNAL"
        elif c.reason_code != "LIMITED_VIEW":  # that this was a glimpse matters more
            c.reason_code = "PARTIAL"
        c.error_message = f"{c.posts_failed} of {c.posts_discovered} posts could not be saved."
    db.commit()

    for post_id in dict.fromkeys(to_analyze):
        try:
            if ctx and 'redis' in ctx:
                await ctx['redis'].enqueue_job('intelligence_job', post_id)
            else:
                await intelligence_job(ctx, post_id)
        except Exception as e:
            logger.error(f"Failed to start analysis for post {post_id}: {e}")


async def _collect_reviews(db, review_source, c) -> None:
    from app.services.review_collector import ReviewCollectorService

    summary = await ReviewCollectorService(db, source=review_source).collect_reviews_for_business(c.business)
    c.review_status = summary.status
    c.review_error = summary.error_message
    c.reviews_discovered = summary.reviews_discovered
    c.new_reviews = summary.new_reviews
    db.commit()


def _claim_run(db, run_id: str, now: datetime) -> bool:
    """Take ownership of a run. False when another worker is already on it."""
    from datetime import timedelta
    from sqlalchemy import or_, update

    claimed = db.execute(
        update(ScrapeRun)
        .where(
            ScrapeRun.id == run_id,
            or_(
                ScrapeRun.status.in_(("QUEUED", "RETRYING")),
                (ScrapeRun.status == "RUNNING") & or_(
                    ScrapeRun.heartbeat_at.is_(None),
                    ScrapeRun.heartbeat_at < now - timedelta(seconds=ABANDONED_AFTER_SECONDS),
                ),
            ),
        )
        .values(status="RUNNING", start_time=now, end_time=None, heartbeat_at=now, error_logs=None)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    return claimed.rowcount == 1


def _finish_run(db, run, competitor_runs) -> None:
    done = [c for c in competitor_runs if c.status in COLLECTED_STATUSES]
    failed = [c for c in competitor_runs if c.status in ("FAILED", "ERROR")]
    run.competitors_succeeded = len(done)
    run.competitors_failed = len(failed)
    if any(c.status in ("VERIFICATION_REQUIRED", "PENDING") for c in competitor_runs):
        status = "PAUSED_MANUAL_INTERVENTION"
    elif failed and len(failed) == len(competitor_runs):
        status = "FAILED"
    elif any(c.is_incomplete for c in competitor_runs):
        status = "PARTIAL_SUCCESS"
    else:
        status = "SUCCESS"
    db.flush()
    # Only a run that is still ours gets a result, so a cancellation is never overwritten.
    db.query(ScrapeRun).filter_by(id=run.id, status="RUNNING").update(
        {"status": status, "end_time": datetime.now(timezone.utc)}, synchronize_session=False
    )
    db.commit()
    db.refresh(run)


async def _execute_scrape_job(ctx, run_id: str):
    global _collecting
    logger.info(f"Starting scrape job for run {run_id}")
    ctx = ctx or {}
    db = SessionLocal()
    adapter = ctx.get('scraper_adapter')
    owns_adapter = adapter is None
    review_source = None
    heartbeat_stop = None
    heartbeat_task = None
    claimed = False
    holds_browser = False
    try:
        run = db.query(ScrapeRun).filter(ScrapeRun.id == run_id).first()
        if not run:
            logger.error(f"Run {run_id} not found")
            return

        competitor_runs = db.query(ScrapeRunCompetitor).filter(
            ScrapeRunCompetitor.scrape_run_id == run_id
        ).order_by(ScrapeRunCompetitor.created_at.asc(), ScrapeRunCompetitor.id.asc()).all()
        has_incomplete = any(c.status not in COLLECTED_STATUSES for c in competitor_runs)

        # GUARD: Completed runs must never be restarted by duplicate or expired ARQ jobs
        if run.status == "SUCCESS" or (run.status in ("FAILED", "PARTIAL_SUCCESS", "PAUSED_MANUAL_INTERVENTION") and not has_incomplete):
            logger.info(f"Run {run_id} is already in terminal state ({run.status}), ignoring duplicate ARQ execution.")
            return

        if _collecting and run.status == "QUEUED":
            from arq import Retry
            # Shows that the run is waiting its turn and has not been lost.
            run.heartbeat_at = datetime.now(timezone.utc)
            db.commit()
            raise Retry(defer=BROWSER_BUSY_RETRY_SECONDS)

        if not _claim_run(db, run_id, datetime.now(timezone.utc)):
            logger.info(f"Run {run_id} is being processed by another worker, ignoring duplicate job.")
            return
        claimed = True
        _collecting = holds_browser = True
        db.refresh(run)

        heartbeat_stop = asyncio.Event()
        heartbeat_task = asyncio.create_task(_heartbeat_worker(run_id, heartbeat_stop, interval_seconds=15))

        if owns_adapter:
            from app.scraper.factory import get_post_source
            adapter = get_post_source()
        from app.providers.reviews.factory import get_review_source
        review_source = ctx.get('review_source') or get_review_source()
        if adapter is None and review_source is None:
            raise RuntimeError("Collection is turned off: POST_SOURCE and REVIEW_SOURCE are both 'none'")

        total = len(competitor_runs)
        for idx, c in enumerate(competitor_runs, 1):
            if c.status in COLLECTED_STATUSES:
                continue
            logger.info(f"Processing competitor {idx} of {total}: {c.business.business_name}")
            c.status = "RUNNING"
            c.started_at = run.heartbeat_at = datetime.now(timezone.utc)
            c.completed_at = c.error_message = c.reason_code = None
            db.commit()
            try:
                if adapter is None:
                    # Not NO_DATA: nobody looked, so nothing is known about posts.
                    c.status = "SUCCESS"
                    c.reason_code = "POSTS_OFF"
                elif not c.business.google_maps_url:
                    c.status = "FAILED"
                    c.reason_code = "INVALID_LINK"
                    c.error_message = "No Google Maps URL provided for business"
                else:
                    result = await _collect_posts(adapter, c.business.google_maps_url)
                    await _save_posts(db, ctx, run, c, result)
                if review_source is not None and c.status != "VERIFICATION_REQUIRED":
                    await _collect_reviews(db, review_source, c)
            except Exception as comp_err:
                logger.exception(f"Error persisting competitor run: {comp_err}")
                db.rollback()
                c.status = "ERROR"
                c.reason_code = "INTERNAL"
                c.error_message = f"Error persisting results: {comp_err}"
            c.completed_at = run.heartbeat_at = datetime.now(timezone.utc)
            db.commit()

            db.refresh(run, ["status"])
            if run.status != "RUNNING":
                logger.info(f"Run {run_id} was stopped ({run.status}) after competitor {idx} of {total}")
                break

            if c.status == "VERIFICATION_REQUIRED":
                # Google objected. Asking again for the next business would only make it worse,
                # so the rest stay PENDING until someone resumes the run.
                logger.warning(f"Run {run_id} paused at competitor {idx} of {total}: {c.reason_code}")
                run.error_logs = [c.error_message]
                break

        _finish_run(db, run, competitor_runs)
        logger.info(f"Finished scrape job for run {run_id} with status {run.status}")
    except asyncio.CancelledError:
        # The worker is shutting down. Hand the run back so the retried job can claim it.
        if claimed:
            db.rollback()
            db.query(ScrapeRunCompetitor).filter_by(scrape_run_id=run_id, status="RUNNING").update({"status": "PENDING"})
            db.query(ScrapeRun).filter_by(id=run_id, status="RUNNING").update(
                {"status": "QUEUED", "heartbeat_at": datetime.now(timezone.utc)}
            )
            db.commit()
        raise
    except Exception as e:
        from arq import Retry
        if isinstance(e, Retry):
            raise
        logger.exception(f"Error in worker job for run {run_id}: {e}")
        db.rollback()
        # Persist FAILED status to avoid stale QUEUED runs
        try:
            failed_run = db.query(ScrapeRun).filter(ScrapeRun.id == run_id).first()
            if failed_run and failed_run.status in ("QUEUED", "RUNNING", "RETRYING"):
                failed_run.status = "FAILED"
                failed_run.error_logs = [str(e)]
                failed_run.end_time = datetime.now(timezone.utc)
                db.commit()
        except Exception as inner_e:
            logger.error(f"Failed to persist FAILED status for run {run_id}: {inner_e}")
    finally:
        if holds_browser:
            _collecting = False
        if heartbeat_stop is not None:
            heartbeat_stop.set()
        if heartbeat_task is not None:
            try:
                await asyncio.wait_for(heartbeat_task, timeout=2.0)
            except Exception:
                pass
        for resource in (adapter if owns_adapter else None, review_source):
            if resource is not None and hasattr(resource, "close"):
                try:
                    await resource.close()
                except Exception as close_err:
                    logger.warning(f"Error closing collection source: {close_err}")
        db.close()


async def intelligence_job(ctx, post_id: str):
    logger.info(f"Starting intelligence job for post {post_id}")
    db = SessionLocal()
    try:
        from app.services.analysis_service import AnalysisService
        from app.providers.ai.factory import get_ai_provider
        from app.providers.embedding.factory import get_embedding_provider

        service = AnalysisService(db, get_ai_provider(), get_embedding_provider())

        # We don't fail scraping if this fails, they are decoupled.
        analysis = await service.analyze_post(post_id, raise_errors=True)
        if analysis:
            await service.embed_post(post_id, raise_errors=True)

        logger.info(f"Finished intelligence job for post {post_id}")
    except Exception as e:
        logger.exception(f"Error in intelligence job for post {post_id}")
        db.rollback()
        # A busy AI service is worth waiting for. Posts that still fail stay marked as not
        # analysed, and can be sent again from the analytics page.
        from arq import Retry
        from app.providers.ai.gemini import GeminiAPIError
        attempt = (ctx or {}).get("job_try")
        if attempt and attempt < 4 and isinstance(e, GeminiAPIError):
            raise Retry(defer=ANALYSIS_RETRY_SECONDS * attempt) from e
    finally:
        db.close()


async def discovery_job(ctx, run_id: str):
    import sys
    import asyncio
    try:
        current_loop = asyncio.get_running_loop()
    except RuntimeError:
        current_loop = None

    if sys.platform == "win32" and current_loop and not isinstance(current_loop, getattr(asyncio, "ProactorEventLoop", ())):
        import concurrent.futures
        def _proactor_runner():
            proactor = asyncio.ProactorEventLoop()
            asyncio.set_event_loop(proactor)
            try:
                return proactor.run_until_complete(_execute_discovery_job(ctx, run_id))
            finally:
                proactor.close()

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            return await current_loop.run_in_executor(executor, _proactor_runner)

    return await _execute_discovery_job(ctx, run_id)


async def _execute_discovery_job(ctx, run_id: str):
    logger.info(f"Starting discovery job for run {run_id}")
    db = SessionLocal()
    try:
        from app.services.discovery_service import DiscoveryService
        from app.providers.discovery.factory import get_discovery_provider

        provider = get_discovery_provider()
        try:
            await DiscoveryService(db, provider).execute_discovery(run_id)
        finally:
            await provider.close()

    except Exception as e:
        logger.exception(f"Error in discovery job for run {run_id}")
        db.rollback()
        from app.models.discovery import DiscoveryRun
        from app.providers.discovery.base import DiscoveryError
        run = db.get(DiscoveryRun, run_id)
        if run and run.status in ("QUEUED", "RUNNING"):
            run.status = "FAILED"
            run.error_message = str(e) if isinstance(e, DiscoveryError) else "The search could not start. Try again."
            run.completed_at = datetime.now(timezone.utc)
            db.commit()
    finally:
        db.close()


async def generate_content_job(ctx, content_id: str):
    logger.info(f"Starting generation job for content {content_id}")
    db = SessionLocal()
    try:
        from app.services.generation_service import GenerationService
        from app.providers.ai.factory import get_ai_provider
        from app.providers.embedding.factory import get_embedding_provider
        from app.models.analysis import GeneratedContent

        gc = db.query(GeneratedContent).filter_by(id=content_id).first()
        if not gc:
            logger.warning(f"Content {content_id} not found in database")
            return
        if gc.status == "SUCCESS":
            logger.info(f"Content {content_id} already SUCCESS, skipping execution")
            return

        try:
            ai_provider = get_ai_provider()
            emb_provider = get_embedding_provider()
        except Exception as prov_err:
            logger.error(f"Failed to initialize AI/Embedding provider for content {content_id}: {prov_err}")
            if gc and gc.status in ("QUEUED", "RUNNING"):
                gc.status = "FAILED"
                gc.error_message = f"AI Provider configuration error: {prov_err}"
                db.commit()
            return

        service = GenerationService(db, ai_provider, emb_provider)
        await service.execute_generation(content_id)

    except (Exception, asyncio.CancelledError) as e:
        logger.exception(f"Error in generation job for content {content_id}")
        try:
            db.rollback()
            from app.models.analysis import GeneratedContent
            gc = db.query(GeneratedContent).filter_by(id=content_id).first()
            if gc and gc.status != "SUCCESS":
                gc.status = "FAILED"
                gc.error_message = f"Worker generation failure: {str(e) or type(e).__name__}"
                db.commit()
        except Exception as recovery_err:
            logger.error(f"Failed to record failure status for content {content_id}: {recovery_err}")
        if isinstance(e, asyncio.CancelledError):
            raise
    finally:
        db.close()

async def scheduler_tick(ctx):
    logger.info("Running scheduler tick")
    db = SessionLocal()
    try:
        from app.services.scrape_service import ScrapeService, close_dead_run
        from sqlalchemy import select
        from app.models.scrape import ScrapeSchedule, ScrapeRun

        now = datetime.now(timezone.utc)

        schedules = db.scalars(
            select(ScrapeSchedule)
            .where(ScrapeSchedule.enabled == True)
            .where(ScrapeSchedule.next_run_at <= now)
        ).all()

        service = ScrapeService(db)

        for schedule in schedules:
            new_next_run_at = service.calculate_next_run(schedule.time_of_day, schedule.timezone, now=now)

            # Atomic claim
            from sqlalchemy import update
            stmt = (
                update(ScrapeSchedule)
                .where(ScrapeSchedule.id == schedule.id)
                .where(ScrapeSchedule.next_run_at == schedule.next_run_at)
                .values(
                    last_run_at=now,
                    next_run_at=new_next_run_at
                )
            )
            result = db.execute(stmt)

            if result.rowcount == 0:
                logger.info(f"Schedule for project {schedule.project_id} already claimed by another worker")
                db.rollback() # Release any locks
                continue

            db.commit() # Commit the claim immediately so other workers see it

            # Check for active run and reconcile if heartbeat has expired (>300s / 5 mins)
            active_run = db.scalar(
                select(ScrapeRun)
                .where(ScrapeRun.project_id == schedule.project_id)
                .where(ScrapeRun.status.in_(["QUEUED", "RUNNING", "RETRYING", "PAUSED_MANUAL_INTERVENTION"]))
                .limit(1)
            )

            if active_run:
                # Use dedicated heartbeat_at, falling back to start_time or created_at for legacy runs
                last_alive = active_run.heartbeat_at or active_run.start_time or active_run.created_at
                if last_alive:
                    last_alive = last_alive.replace(tzinfo=timezone.utc) if last_alive.tzinfo is None else last_alive
                    if (now - last_alive).total_seconds() > 300:
                        close_dead_run(active_run, now)
                        db.commit()
                        active_run = None

            if not active_run:
                logger.info(f"scheduled_scrape_started: Project {schedule.project_id}")
                try:
                    # Exclusively dispatches via transactional outbox
                    service.create_scrape_run(schedule.project_id)
                except Exception as e:
                    logger.error(f"scheduled_scrape_failed: Project {schedule.project_id}: {e}")
            else:
                logger.info(f"scheduled_scrape_skipped_active_run: Project {schedule.project_id}")

        try:
            recovered = ScrapeService.recover_interrupted_runs(db)
            if recovered:
                logger.warning(f"[SchedulerTick] Queued {recovered} interrupted scrape runs again")
        except Exception as re:
            db.rollback()
            logger.error(f"[SchedulerTick] Error recovering interrupted runs: {re}")

        # Dispatch pending/retrying transactional outbox messages exclusively
        try:
            from app.services.outbox_service import OutboxDispatcher, cleanup_dispatched_outbox_messages
            redis_pool = ctx.get('redis') if ctx else None
            dispatcher = OutboxDispatcher(pool=redis_pool)
            dispatched = await dispatcher.dispatch_pending(db, limit=50)
            if dispatched > 0:
                logger.info(f"[SchedulerTick] Dispatched {dispatched} pending outbox messages")
            
            # Retention cleanup for dispatched outbox messages older than 30 days
            cleanup_dispatched_outbox_messages(db, older_than_days=30)
        except Exception as oe:
            logger.error(f"[SchedulerTick] Error processing outbox messages: {oe}")

        try:
            from app.services.discovery_service import DiscoveryService
            DiscoveryService.fail_stale_runs(db)
        except Exception as de:
            db.rollback()
            logger.error(f"[SchedulerTick] Error closing stale discovery runs: {de}")

        # Reconcile stale generation jobs safely (using separate execution vs queue wait checks)
        try:
            from app.services.generation_service import GenerationService
            reconciled_gens = GenerationService.reconcile_stale_generations(db)
            if reconciled_gens > 0:
                logger.info(f"[SchedulerTick] Reconciled {reconciled_gens} stale generation jobs to FAILED")
        except Exception as ge:
            logger.error(f"[SchedulerTick] Error reconciling stale generation jobs: {ge}")

    except Exception as e:
        logger.exception("Error in scheduler_tick")
    finally:
        db.close()

async def combined_intelligence_job(ctx, project_id: str):
    logger.info(f"Starting combined intelligence job for project {project_id}")
    db = SessionLocal()
    try:
        from app.services.combined_intelligence_service import CombinedIntelligenceService
        from app.providers.ai.factory import get_ai_provider

        ai_provider = get_ai_provider()
        service = CombinedIntelligenceService(db, ai_provider)
        report = await service.generate_report(project_id)
        logger.info(f"Finished combined intelligence job for project {project_id}, status: {getattr(report, 'status', 'SUCCESS')}")
        return report
    except Exception as e:
        logger.exception(f"Error in combined intelligence job for project {project_id}: {e}")
        db.rollback()
    finally:
        db.close()

def get_redis_settings():
    from app.core.arq import redis_settings_from_url
    return redis_settings_from_url(settings.REDIS_URL)

class WorkerSettings:
    from arq.worker import func
    # No stored result: ARQ refuses a job ID whose result it still holds, which would make a
    # resumed run wait an hour. Waiting for the browser counts as a try, hence the high limit.
    functions = [
        func(scrape_job, keep_result=0, max_tries=1000),
        intelligence_job, discovery_job, generate_content_job, combined_intelligence_job,
    ]
    from arq.cron import cron
    cron_jobs = [cron(scheduler_tick, minute=set(range(60)))]
    redis_settings = get_redis_settings()
    on_startup = startup
    on_shutdown = shutdown
    job_timeout = getattr(settings, "SCRAPER_JOB_TIMEOUT", 7200)  # 2 hours default job timeout (allows multi-competitor runs with 120s timeouts)
    max_jobs = 5        # Browser work still runs one at a time, see _collecting
