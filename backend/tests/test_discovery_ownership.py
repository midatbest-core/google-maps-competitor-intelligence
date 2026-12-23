"""Another customer's project must look exactly like a project that does not exist."""
import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_current_user, get_current_workspace
from app.core.database import get_db
from app.main import app
from app.models.auth import User, Workspace
from app.models.competitor import ProjectCompetitor
from app.models.discovery import DiscoveryCandidate, DiscoveryRun
from app.models.project import Project


@pytest.fixture
def victim(db):
    mine, theirs = Workspace(name="Mine"), Workspace(name="Theirs")
    db.add_all([mine, theirs])
    db.flush()
    project = Project(name="Private", workspace_id=theirs.id)
    db.add(project)
    db.flush()
    run = DiscoveryRun(project_id=project.id, query="cafe", status="FAILED")
    db.add(run)
    db.flush()
    candidate = DiscoveryCandidate(discovery_run_id=run.id, business_name="Cafe", source_identifier="ChIJsecret")
    db.add(candidate)
    db.commit()
    saved = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: User(id="u", email="u@x.test", hashed_password="x")
    app.dependency_overrides[get_current_workspace] = lambda: mine
    yield project, run, candidate
    app.dependency_overrides.clear()
    app.dependency_overrides.update(saved)


def test_no_discovery_endpoint_reaches_another_workspace(db, victim):
    project, run, candidate = victim
    client = TestClient(app)
    base = f"/projects/{project.id}"
    ids = {"candidate_ids": [candidate.id]}
    calls = [
        ("POST", "/discovery", {"query": "cafe"}),
        ("GET", "/discovery-runs", None),
        ("GET", f"/discovery-runs/{run.id}", None),
        ("POST", f"/discovery-runs/{run.id}/resume", None),
        ("GET", "/discovery-candidates", None),
        ("POST", "/discovery-candidates/bulk-select", ids),
        ("POST", "/discovery-candidates/bulk-reject", ids),
        ("POST", "/discovery-candidates/bulk-delete", ids),
        ("POST", f"/discovery-candidates/{candidate.id}/select", None),
        ("POST", f"/discovery-candidates/{candidate.id}/reject", None),
        ("POST", f"/discovery-candidates/{candidate.id}/unselect", None),
        ("DELETE", f"/discovery-candidates/{candidate.id}", None),
        ("POST", "/competitors/direct", {"business_name": "Intruder"}),
    ]
    for method, path, body in calls:
        response = client.request(method, base + path, json=body)
        assert response.status_code == 404, (method, path, response.status_code)

    db.expire_all()
    assert db.query(DiscoveryCandidate).filter_by(id=candidate.id, status="NEW").count() == 1
    assert db.query(DiscoveryRun).filter_by(project_id=project.id).count() == 1
    assert db.query(ProjectCompetitor).filter_by(project_id=project.id).count() == 0
