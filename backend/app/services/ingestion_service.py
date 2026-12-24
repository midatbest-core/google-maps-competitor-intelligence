from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from typing import Optional, List, Dict, Tuple
import logging
from pydantic import BaseModel
from datetime import datetime, timezone
import hashlib

from app.models.post import Post, PostMedia
from app.models.scrape import ScrapeRunCompetitor, ScrapeObservation
from app.repositories.post_repo import visible_posts
from app.scraper.google_maps.dates import is_more_precise
from app.scraper.schemas import NormalizedPost
from app.core.storage import StorageProvider

logger = logging.getLogger(__name__)

def ends_cut(text: str) -> bool:
    return text.endswith(("…", "..."))

class IngestionResult(BaseModel):
    post_id: str
    status: str  # NEW_POST, EXISTING_POST, UPDATED_POST, FAILED
    observation_created: bool
    media_saved: int = 0
    media_failed: int = 0

class MediaDownloader:
    """Interface for downloading media."""
    async def download(self, url: str) -> Optional[bytes]:
        raise NotImplementedError

class IngestionService:
    def __init__(self, db: Session, storage_provider: StorageProvider, media_downloader: MediaDownloader = None):
        self.db = db
        self.storage = storage_provider
        self.media_downloader = media_downloader

    def _find_canonical_post(self, business_id: str, post_data: NormalizedPost) -> Optional[Post]:
        # Only among collected posts: a private copy must not swallow the shared post.
        # Priority 1: source_id
        if post_data.source_id:
            post = self.db.query(Post).filter(
                Post.business_id == business_id,
                visible_posts(None),
                Post.source_identifier == post_data.source_id
            ).first()
            if post:
                return post

        # Priority 2: source_url
        if post_data.source_url:
            post = self.db.query(Post).filter(
                Post.business_id == business_id,
                visible_posts(None),
                Post.source_url == post_data.source_url
            ).first()
            if post:
                return post

        # Priority 3: fingerprint
        if post_data.fingerprint:
            post = self.db.query(Post).filter(
                Post.business_id == business_id,
                visible_posts(None),
                Post.fingerprint == post_data.fingerprint
            ).first()
            if post:
                return post

        # Priority 4: Normalized text content matching for the same business
        if post_data.text_content and len(post_data.text_content.strip()) > 15:
            norm_incoming = " ".join(post_data.text_content.lower().split())
            existing_posts = self.db.query(Post).filter(
                Post.business_id == business_id,
                visible_posts(None),
                Post.text_content.isnot(None)
            ).all()
            for ep in existing_posts:
                if ep.text_content:
                    norm_existing = " ".join(ep.text_content.lower().split())
                    if norm_existing == norm_incoming:
                        return ep
                    # A preview cut short by Google is the start of the full post. Two
                    # complete posts that merely open the same way stay separate.
                    if post_data.source_id and ep.source_identifier:
                        continue
                    if self._is_preview_of(norm_incoming, norm_existing, post_data.text_truncated):
                        return ep
                    if self._is_preview_of(norm_existing, norm_incoming, ends_cut(norm_existing)):
                        return ep

        return None

    @staticmethod
    def _is_preview_of(short: str, full: str, is_cut: bool) -> bool:
        stem = short.rstrip(".… ")
        return is_cut and len(stem) >= 40 and len(full) > len(stem) and full.startswith(stem)

    def _update_mutable_fields(self, post: Post, post_data: NormalizedPost) -> bool:
        updated = False
        keeps_fuller_text = post_data.text_truncated and len(post.text_content or "") >= len(post_data.text_content or "")
        if post_data.text_content and post.text_content != post_data.text_content and not keeps_fuller_text:
            post.text_content = post_data.text_content
            # Analysis of the old wording no longer describes this post.
            post.ai_analyses.clear()
            post.embeddings.clear()
            updated = True
            
        # "3 weeks ago" is measured from today, so it drifts on every run. Keep the first
        # date seen unless the new one is more exact.
        if post_data.published_date and (
            post.published_date is None
            or is_more_precise(post_data.published_precision, post.published_precision)
        ):
            post.published_date = post_data.published_date
            post.published_precision = post_data.published_precision
            updated = True
            
        if post_data.cta_url and post.cta_link != post_data.cta_url:
            post.cta_link = post_data.cta_url
            updated = True
            
        # Do not update immutable identity fields (source_id, source_url)
        # Fingerprint might change if content changes, but let's keep it stable 
        # unless it's necessary to update. We'll update fingerprint if content changed.
        if updated and post_data.fingerprint:
            post.fingerprint = post_data.fingerprint

        return updated

    def _link_media(self, post: Post, urls: List[str]) -> None:
        """Keep where the images are. Nothing is requested.

        Google may hand out another address for the same image on the next visit, so an
        unknown address first replaces one that is no longer offered.
        """
        known = self.db.query(PostMedia).filter(PostMedia.post_id == post.id).order_by(PostMedia.created_at, PostMedia.id).all()
        replaceable = [m for m in known if m.media_url not in urls]
        for url in urls:
            if len(url) > 1024 or any(m.media_url == url for m in known):
                continue
            if replaceable:
                replaceable.pop(0).media_url = url
            else:
                self.db.add(PostMedia(post_id=post.id, media_url=url, download_status="LINKED"))
        self.db.commit()

    async def ingest_post(
        self, 
        project_id: str, 
        business_id: str, 
        competitor_run_id: str, 
        post_data: NormalizedPost
    ) -> IngestionResult:
        try:
            return await self._ingest_post_impl(project_id, business_id, competitor_run_id, post_data)
        except IntegrityError:
            # If concurrent ingestion creates a duplicate, rollback and retry once
            self.db.rollback()
            try:
                return await self._ingest_post_impl(project_id, business_id, competitor_run_id, post_data)
            except Exception as e:
                self.db.rollback()
                logger.error(f"Ingestion failed for post {post_data.source_id or post_data.fingerprint}: {e}")
                return IngestionResult(post_id="", status="FAILED", observation_created=False)
        except Exception as e:
            self.db.rollback()
            logger.error(f"Ingestion failed for post {post_data.source_id or post_data.fingerprint}: {e}")
            return IngestionResult(post_id="", status="FAILED", observation_created=False)

    async def _ingest_post_impl(
        self, 
        project_id: str, 
        business_id: str, 
        competitor_run_id: str, 
        post_data: NormalizedPost
    ) -> IngestionResult:
        
        status = "NEW_POST"
        
        # 1. Identity Resolution
        post = self._find_canonical_post(business_id, post_data)
        
        if post:
            # 2. Update existing post
            updated = self._update_mutable_fields(post, post_data)
            status = "UPDATED_POST" if updated else "EXISTING_POST"
        else:
            # 3. Create new canonical Post
            post = Post(
                business_id=business_id,
                source_identifier=post_data.source_id,
                source_url=post_data.source_url,
                fingerprint=post_data.fingerprint,
                text_content=post_data.text_content,
                published_date=post_data.published_date,
                published_precision=post_data.published_precision,
                cta_link=post_data.cta_url
            )
            self.db.add(post)
            self.db.flush() # get post.id

        # 4. Scrape Observation uniqueness
        obs_created = False
        existing_obs = self.db.query(ScrapeObservation).filter(
            ScrapeObservation.scrape_run_competitor_id == competitor_run_id,
            ScrapeObservation.post_id == post.id
        ).first()

        if not existing_obs:
            is_new = (status == "NEW_POST")
            obs = ScrapeObservation(
                scrape_run_competitor_id=competitor_run_id,
                post_id=post.id,
                is_new=is_new
            )
            self.db.add(obs)
            obs_created = True
            
        # Commit DB transaction so we have a persistent Post before dealing with media
        self.db.commit()

        # 5. Media processing (Idempotent)
        media_saved = 0
        media_failed = 0
        
        if post_data.media_urls and not self.media_downloader:
            self._link_media(post, post_data.media_urls)
        elif post_data.media_urls:
            for idx, url in enumerate(post_data.media_urls):
                # Simple deterministic key for media id: hash of URL
                media_id = hashlib.sha256(url.encode()).hexdigest()
                storage_key = f"media/projects/{project_id}/businesses/{business_id}/posts/{post.id}/{media_id}"
                
                # Check if this media is already linked to the post
                existing_media = self.db.query(PostMedia).filter(
                    PostMedia.post_id == post.id,
                    PostMedia.media_url == url
                ).first()
                
                if existing_media and existing_media.download_status == "SUCCESS":
                    continue # Already saved
                
                if not existing_media:
                    existing_media = PostMedia(
                        post_id=post.id,
                        media_url=url,
                        download_status="PENDING",
                        storage_key=storage_key
                    )
                    self.db.add(existing_media)
                    self.db.commit()

                # Try to download and store
                try:
                    content = await self.media_downloader.download(url)
                    if content:
                        self.storage.save(content, storage_key)
                        existing_media.download_status = "SUCCESS"
                        existing_media.file_size = len(content)
                        media_saved += 1
                    else:
                        existing_media.download_status = "FAILED"
                        existing_media.error_message = "Empty content"
                        media_failed += 1
                except Exception as e:
                    logger.error(f"Failed to download media {url}: {e}")
                    existing_media.download_status = "FAILED"
                    existing_media.error_message = str(e)
                    media_failed += 1
                    
                self.db.commit()

        return IngestionResult(
            post_id=post.id,
            status=status,
            observation_created=obs_created,
            media_saved=media_saved,
            media_failed=media_failed
        )
