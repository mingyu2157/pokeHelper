from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.main import app

client = TestClient(app)


@pytest.fixture
def built_from() -> Iterator[None]:
    """이미지 빌드 때 BUILD_COMMIT 이 들어온 설정으로 바꿔 끼운다."""
    app.dependency_overrides[get_settings] = lambda: Settings(build_commit="4e620d18b1ec")
    yield
    app.dependency_overrides.pop(get_settings, None)


def test_health_returns_ok():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "pokehelper-backend",
        "version": "0.1.0",
        "commit": "unknown",
    }


class TestBuildCommit:
    """동등 분할 — 커밋을 넣고 만든 이미지 / 넣지 않고 만든 이미지 두 부류를 하나씩 본다."""

    def test_reports_the_commit_the_image_was_built_from(self, built_from: None) -> None:
        assert client.get("/health").json()["commit"] == "4e620d18b1ec"

    def test_unknown_when_no_commit_was_given(self) -> None:
        # 로컬 dev·CI 이미지. 값이 없을 때 그럴듯한 SHA 를 지어내지 않는다.
        assert client.get("/health").json()["commit"] == "unknown"
