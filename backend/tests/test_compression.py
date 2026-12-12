"""응답 압축 — 큰 응답은 gzip, 작은 응답은 그대로."""

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


class TestGzip:
    """경계값 분석 — 압축 하한(1KB) 위와 아래를 하나씩 본다."""

    def test_large_response_is_gzipped_when_the_client_accepts_it(self) -> None:
        # OpenAPI 문서는 수십 KB 다. 파티 분석 응답과 같은 경로(미들웨어)를 탄다.
        response = client.get("/openapi.json", headers={"Accept-Encoding": "gzip"})
        assert response.status_code == 200
        assert response.headers["content-encoding"] == "gzip"
        assert response.json()["info"]["title"] == "pokeHelper API"

    def test_small_response_is_not_compressed(self) -> None:
        response = client.get("/health", headers={"Accept-Encoding": "gzip"})
        assert "content-encoding" not in response.headers

    def test_not_compressed_without_accept_encoding(self) -> None:
        response = client.get("/openapi.json", headers={"Accept-Encoding": "identity"})
        assert "content-encoding" not in response.headers
