import pytest
from fastapi.testclient import TestClient

from app import create_app


@pytest.fixture
def env(tmp_path):
    app = create_app(tmp_path)
    keys = app.state.store.bootstrap()
    return TestClient(app), app.state.store, keys
