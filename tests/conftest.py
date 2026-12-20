import pytest
from fastapi.testclient import TestClient

from coordinator.config import Settings
from coordinator.main import create_app

WORKER = {"Authorization": "Bearer test-worker"}
DASH = {"Authorization": "Bearer test-dashboard"}


@pytest.fixture
def runs_root(tmp_path):
    return tmp_path / "runs"


@pytest.fixture
def app(tmp_path, runs_root):
    settings = Settings(worker_auth_token="test-worker",
                        dashboard_auth_token="test-dashboard")
    return create_app(settings, db_path=tmp_path / "state.db", runs_root=runs_root)


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client
