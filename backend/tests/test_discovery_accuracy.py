"""Location, paging, identity and failure behaviour of business discovery.

Google's HTTP API is replaced by canned responses; everything else is real."""
import json

import httpx
import pytest

from app.core.config import settings
from app.core.maps_urls import InvalidMapsUrlError, cid_from_url, is_maps_url, normalize_maps_url
from app.models.auth import Workspace
from app.models.competitor import ProjectCompetitor
from app.models.discovery import DiscoveryCandidate
from app.models.profile import BusinessProfile
from app.models.project import Project
from app.providers.discovery.base import DiscoveryError
from app.providers.discovery.factory import get_discovery_provider
from app.providers.discovery.google_places import GooglePlacesDiscoveryProvider
from app.core.config import settings
from app.providers.places import google as places_module
from app.schemas.discovery import DirectCompetitorCreate, DiscoveryRunCreate
from app.services.discovery_service import DiscoveryService

PUNE = (18.5204, 73.8567)


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch):
    monkeypatch.setattr(places_module, "RETRY_BASE_SECONDS", 0)


def make_place(n, lat=PUNE[0], lng=PUNE[1], **extra):
    return {
        "id": f"ChIJplace{n:05d}",
        "displayName": {"text": f"Cafe {n}"},
        "formattedAddress": f"{n} Main Road, Pune",
        "location": {"latitude": lat, "longitude": lng},
        "googleMapsUri": f"https://maps.google.com/?cid={1000 + n}&g_mp=abc",
        "rating": 4.1,
        "userRatingCount": 10 + n,
        **extra,
    }


class Google:
    """Answers Text Search calls and records them."""

    def __init__(self, *pages, center=PUNE):
        self.pages, self.center, self.searches, self.lookups = list(pages), center, [], []

    def __call__(self, request):
        body = json.loads(request.content)
        if request.headers["X-Goog-FieldMask"].startswith("places.location"):
            self.lookups.append(body)
            places = [{"location": dict(zip(("latitude", "longitude"), self.center))}] if self.center else []
            return httpx.Response(200, json={"places": places} if places else {})
        self.searches.append(body)
        page = self.pages[min(len(self.searches), len(self.pages)) - 1]
        return page if isinstance(page, httpx.Response) else httpx.Response(200, json=page)


async def search(db, google, project=None, **payload):
    project = project or Project(name="P")
    db.add(project)
    db.commit()
    async with httpx.AsyncClient(transport=httpx.MockTransport(google)) as client:
        service = DiscoveryService(db, GooglePlacesDiscoveryProvider("key", http_client=client))
        run = service.create_discovery_run(project.id, DiscoveryRunCreate(**{"query": "cafe", "location": "Pune", **payload}))
        await service.execute_discovery(run.id)
    db.refresh(run)
    return run, project, service


@pytest.mark.asyncio
async def test_results_outside_the_radius_are_left_out_and_counted(db):
    near, far = make_place(1), make_place(2, lat=PUNE[0] + 0.2)  # about 22 km north
    google = Google({"places": [far, near]})
    run, project, service = await search(db, google, radius=5)

    assert run.status == "SUCCESS"
    assert (run.latitude, run.longitude) == PUNE  # the place asked for, not the first result
    assert (run.total_candidates, run.outside_radius) == (1, 1)
    assert [c.business_name for c in service.get_candidates(project.id)] == ["Cafe 1"]
    box = google.searches[0]["locationRestriction"]["rectangle"]
    assert box["low"]["latitude"] < PUNE[0] < box["high"]["latitude"]


@pytest.mark.asyncio
async def test_an_unknown_location_fails_instead_of_searching_everywhere(db):
    google = Google({"places": [make_place(1)]}, center=None)
    run, _, _ = await search(db, google, location="Nowhereville")
    assert run.status == "FAILED"
    assert "could not find the location 'Nowhereville'" in run.error_message
    assert google.searches == []


@pytest.mark.asyncio
async def test_paging_follows_the_requested_limit(db):
    pages = [
        {"places": [make_place(i) for i in range(start, start + 20)], "nextPageToken": f"t{start}"}
        for start in (0, 20)
    ]
    google = Google(*pages, {"places": [make_place(i) for i in range(40, 45)]})
    run, _, _ = await search(db, google, max_results=60)
    assert run.total_candidates == 45 and not run.more_available
    assert [s.get("pageToken") for s in google.searches] == [None, "t0", "t20"]

    google = Google(*pages)
    run, _, _ = await search(db, google, max_results=20)
    assert run.total_candidates == 20 and run.more_available
    assert len(google.searches) == 1  # no extra billed request


def mixed_pages(count, usable_per_page):
    """Pages of twenty of which only some lie inside the circle."""
    return [
        {
            "places": [
                make_place(page * 20 + i, lat=PUNE[0] + (0 if i % 20 < usable_per_page else 0.2))
                for i in range(20)
            ],
            "nextPageToken": f"t{page}",
        }
        for page in range(count)
    ]


@pytest.mark.asyncio
async def test_another_page_is_asked_for_only_while_too_few_businesses_fit(db):
    google = Google(*mixed_pages(3, 8))
    run, project, service = await search(db, google, radius=5, max_results=20)
    assert (run.total_candidates, run.outside_radius, run.more_available) == (20, 36, True)
    assert len(google.searches) == 3
    # The order Google gave still counts, so the first result stays the best match.
    assert service.get_candidates(project.id)[0].business_name == "Cafe 0"

    google = Google(*mixed_pages(3, 10))
    run, _, _ = await search(db, google, radius=5, max_results=20)
    assert (run.total_candidates, len(google.searches), run.more_available) == (20, 2, True)


@pytest.mark.asyncio
@pytest.mark.parametrize("cap, calls, found", [(3, 3, 6), (2, 2, 4), (1, 1, 2)])
async def test_paging_stops_at_the_configured_number_of_pages(db, monkeypatch, cap, calls, found):
    monkeypatch.setattr(settings, "GOOGLE_PLACES_MAX_SEARCH_PAGES", cap)
    google = Google(*mixed_pages(5, 2))
    run, _, _ = await search(db, google, radius=5, max_results=20)
    assert (len(google.searches), run.total_candidates, run.more_available) == (calls, found, True)


@pytest.mark.asyncio
async def test_a_twin_on_a_later_page_wins_and_unplaced_listings_stay(db):
    first = make_place(1, displayName={"text": "Blue Tokai"}, userRatingCount=3)
    unplaced = make_place(2)
    del unplaced["location"]
    twin = make_place(3, displayName={"text": "blue tokai"}, userRatingCount=900)
    google = Google({"places": [first, unplaced], "nextPageToken": "t"}, {"places": [twin]})
    run, project, service = await search(db, google, radius=5)
    assert (run.total_candidates, run.duplicates_skipped, run.more_available) == (2, 1, False)
    assert {c.source_identifier for c in service.get_candidates(project.id)} == {"ChIJplace00003", "ChIJplace00002"}


@pytest.mark.asyncio
async def test_closed_and_duplicate_listings(db):
    twin_a = make_place(1, displayName={"text": "Blue Tokai"}, userRatingCount=3)
    twin_b = make_place(2, displayName={"text": "blue  tokai"}, userRatingCount=900)
    branch = make_place(3, lat=PUNE[0] + 0.02, displayName={"text": "Blue Tokai"})
    closed = make_place(4, businessStatus="CLOSED_PERMANENTLY")
    run, project, service = await search(db, Google({"places": [twin_a, twin_b, branch, closed]}))

    assert (run.total_candidates, run.duplicates_skipped, run.closed_skipped) == (2, 1, 1)
    # The listing with real reviews wins, and the other branch stays separate.
    assert {c.source_identifier for c in service.get_candidates(project.id)} == {"ChIJplace00002", "ChIJplace00003"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response, message",
    [
        (httpx.Response(403, json={}), "rejected the API key"),
        (httpx.Response(429, json={}), "quota"),
        (httpx.Response(500, text="oops"), "temporarily unavailable"),
        (httpx.Response(200, text="<html>"), "invalid"),
        (httpx.Response(200, json={"places": "nope"}), "invalid"),
        (httpx.Response(200, json={"places": [{"id": "x"}, None]}), "could not be read"),
    ],
)
async def test_a_failed_search_is_never_an_empty_success(db, response, message):
    run, _, _ = await search(db, Google(response))
    assert run.status == "FAILED"
    assert message in run.error_message


@pytest.mark.asyncio
async def test_a_genuinely_empty_search_succeeds(db):
    run, _, _ = await search(db, Google({}))
    assert (run.status, run.total_candidates, run.error_message) == ("SUCCESS", 0, None)


@pytest.mark.asyncio
async def test_temporary_errors_are_retried(db):
    google = Google(httpx.Response(503), {"places": [make_place(1)]})
    run, _, _ = await search(db, google)
    assert (run.status, run.total_candidates) == ("SUCCESS", 1)


@pytest.mark.asyncio
async def test_searching_again_refreshes_details_and_keeps_decisions(db):
    run1, project, service = await search(db, Google({"places": [make_place(1), make_place(2)]}))
    rejected = next(c for c in service.get_candidates(project.id) if c.business_name == "Cafe 2")
    service.reject_candidate(project.id, rejected.id)

    run2, _, service = await search(db, Google({"places": [make_place(2, rating=4.9), make_place(3)]}), project=project)
    assert (run2.total_candidates, run2.duplicates_skipped) == (1, 1)
    latest = {c.business_name: c for c in service.get_candidates(project.id, run_id=run2.id)}
    assert set(latest) == {"Cafe 2", "Cafe 3"}
    assert (latest["Cafe 2"].status, latest["Cafe 2"].rating) == ("REJECTED", 4.9)


@pytest.mark.asyncio
async def test_a_run_delivered_twice_searches_once(db):
    google = Google({"places": [make_place(1)]})
    run, project, _ = await search(db, google)
    async with httpx.AsyncClient(transport=httpx.MockTransport(google)) as client:
        await DiscoveryService(db, GooglePlacesDiscoveryProvider("key", http_client=client)).execute_discovery(run.id)
    assert len(google.searches) == 1


@pytest.mark.asyncio
async def test_selecting_keeps_details_and_matches_by_identity_not_name(db):
    stranger = BusinessProfile(business_name="Cafe 1", canonical_source_id="ChIJotherBranch", address="Mumbai")
    db.add(stranger)
    db.commit()
    _, project, service = await search(db, Google({"places": [make_place(1)]}))
    candidate = service.get_candidates(project.id)[0]
    business = service.select_candidate(project.id, candidate.id).business

    assert business.id != stranger.id
    assert (business.rating, business.review_count, business.address) == (4.1, 11, "1 Main Road, Pune")
    assert business.google_maps_url == "https://maps.google.com/?cid=1001"
    assert business.details_fetched_at is not None

    # Adding the same place by link finds the same record.
    again = service.add_direct_competitor(
        project.id, DirectCompetitorCreate(business_name="whatever", source_url="https://www.google.com/maps?cid=1001")
    )
    assert again.business_id == business.id
    assert again.business.business_name == "Cafe 1"

    service.unselect_candidate(project.id, candidate.id)
    assert db.query(ProjectCompetitor).filter_by(project_id=project.id).count() == 0


@pytest.mark.asyncio
async def test_own_business_is_not_offered_as_a_competitor(db):
    own = BusinessProfile(business_name="Cafe 1", canonical_source_id="ChIJplace00001")
    project = Project(name="Mine", own_business=own)
    _, project, service = await search(db, Google({"places": [make_place(1)]}), project=project)
    candidate = service.get_candidates(project.id)[0]
    assert candidate.status == "OWN_BUSINESS"
    with pytest.raises(ValueError, match="your own business"):
        service.select_candidate(project.id, candidate.id)


def test_missing_key_is_an_error_not_sample_data(monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_PLACES_API_KEY", None)
    with pytest.raises(DiscoveryError, match="GOOGLE_PLACES_API_KEY"):
        get_discovery_provider()


def test_a_workspace_can_no_longer_be_passed_as_the_provider(db):
    with pytest.raises(TypeError):
        DiscoveryService(db, Workspace(name="W"))


@pytest.mark.parametrize(
    "url", ["https://evil.test/maps", "javascript:alert(1)", "http://localhost/maps", "https://user@maps.google.com/", "https://maps.google.com:8080/", "https://google.evil/maps", ""]
)
def test_only_google_maps_links_are_accepted(url):
    assert not is_maps_url(url)
    with pytest.raises(InvalidMapsUrlError):
        normalize_maps_url(url)


def test_links_to_one_place_normalise_together():
    for url in ("https://maps.google.com/?cid=7", "http://www.google.co.in/maps?cid=7&hl=hi", "maps.google.com/?cid=7&g_mp=x"):
        assert normalize_maps_url(url) == "https://maps.google.com/?cid=7"
    assert cid_from_url("https://www.google.com/maps/place/X/data=!4m2!3m1!1s0x0:0xff") == "255"
    # Two different searches must not collapse into one business.
    assert normalize_maps_url("https://www.google.com/maps/search/?api=1&query=a") != normalize_maps_url(
        "https://www.google.com/maps/search/?api=1&query=b"
    )
