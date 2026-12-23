import httpx
import pytest

from app.services.media_downloader import MAX_BYTES, SimpleMediaDownloader

IMAGE = "https://lh3.googleusercontent.com/p/abc=w400"


def downloader(response):
    return SimpleMediaDownloader(httpx.MockTransport(lambda request: response))


@pytest.mark.asyncio
async def test_images_are_downloaded():
    response = httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"data")
    assert await downloader(response).download(IMAGE) == b"data"


@pytest.mark.asyncio
@pytest.mark.parametrize("url", [
    "http://lh3.googleusercontent.com/a", "https://169.254.169.254/latest", "file:///etc/passwd",
    "https://googleusercontent.com.evil.example/a", "https://evilgoogle.com/a", "https://google.com@evil.example/a",
])
async def test_other_addresses_are_never_requested(url):
    def fail(request):
        raise AssertionError("requested")

    with pytest.raises(ValueError, match="not on a Google"):
        await SimpleMediaDownloader(httpx.MockTransport(fail)).download(url)


@pytest.mark.asyncio
@pytest.mark.parametrize("response,reason", [
    (httpx.Response(302, headers={"location": "http://127.0.0.1/"}), "HTTP 302"),
    (httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html>"), "Not an image"),
    (httpx.Response(200, headers={"content-type": "image/png"}, content=b"x" * (MAX_BYTES + 1)), "larger than"),
])
async def test_unusable_answers_are_refused(response, reason):
    with pytest.raises(ValueError, match=reason):
        await downloader(response).download(IMAGE)
