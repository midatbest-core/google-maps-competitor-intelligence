"""Collect one business with the configured post source and print what came back.

Opens the live page, so check the terms of the source before running it.
Usage: python smoke_scrape.py <google_maps_url>
"""
import asyncio
import sys

from app.scraper.factory import get_post_source


async def main(url: str) -> int:
    source = get_post_source()
    if source is None:
        print("Post collection is switched off (POST_SOURCE=none).")
        return 1
    try:
        result = await source.scrape(url)
    finally:
        await source.close()
    print(f"Status: {result.status}  Reason: {result.reason_code}  Page: {result.page_title}")
    if result.error_message:
        print(f"Message: {result.error_message}")
    for number, post in enumerate(result.posts, 1):
        print(f"\n[{number}] {post.published_date} (precision: {post.published_precision})")
        print((post.text_content or "")[:200])
        print(f"Link: {post.source_url}  Button: {post.cta_text} {post.cta_url or ''}  Images: {len(post.media_urls)}")
    for failure in result.failures:
        print(f"Could not read a post: {failure.reason}")
    return 0 if result.status in {"SUCCESS", "NO_DATA"} else 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(asyncio.run(main(sys.argv[1])))
