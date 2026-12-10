"""파티 빌더 위협 목록 API 통합 테스트 (ADR-029 B-1c).

`test_meta_api.py` 와 같은 방식이다 — 실제 Postgres 에 스냅샷을 `ingest()` 로 만들고,
API 가 테스트 세션을 쓰게 한 뒤 롤백한다. 커밋하지 않는다.

`db` 마커가 붙어 있다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.db.models import Regulation
from app.db.session import get_session
from app.ingestion.base import (
    Attribution,
    CollectionResult,
    OptionUsage,
    PokemonUsage,
    SpreadUsage,
)
from app.main import app
from app.schemas.meta import MAX_ENTRY_LIMIT
from app.services.builder import BASE_ASSUMPTIONS
from app.services.ingest import ingest

pytestmark = pytest.mark.db

PHYSICAL = {"hp": 2, "attack": 32, "defense": 0, "sp_attack": 0, "sp_defense": 0, "speed": 32}
SPECIAL = {"hp": 2, "attack": 0, "defense": 0, "sp_attack": 32, "sp_defense": 0, "speed": 32}


def _usage(
    showdown_id: str,
    rank: int,
    *,
    moves: tuple[tuple[str, float], ...],
    items: tuple[tuple[str, float], ...],
    abilities: tuple[tuple[str, float], ...],
    natures: tuple[tuple[str, float], ...] = (("adamant", 40.0), ("jolly", 35.0)),
    spreads: tuple[tuple[dict, float], ...] = ((PHYSICAL, 30.0), (SPECIAL, 5.0)),
) -> PokemonUsage:
    def opts(pairs: tuple[tuple[str, float], ...]) -> tuple[OptionUsage, ...]:
        return tuple(OptionUsage(key, i, rate) for i, (key, rate) in enumerate(pairs, start=1))

    return PokemonUsage(
        showdown_id=showdown_id,
        rank=rank,
        usage_rate=None,
        moves=opts(moves),
        items=opts(items),
        abilities=opts(abilities),
        natures=opts(natures),
        teammates=(),
        spreads=tuple(
            SpreadUsage(points, i, rate) for i, (points, rate) in enumerate(spreads, start=1)
        ),
        raw={},
    )


ENTRIES = (
    _usage(
        "salamence",
        1,
        moves=(("doubleedge", 80.0), ("earthquake", 70.0), ("dragondance", 60.0)),
        items=(("salamencite", 97.0), ("lifeorb", 2.0)),
        abilities=(("intimidate", 99.4),),
    ),
    _usage(
        "garchomp",
        2,
        moves=(("earthquake", 90.0), ("dragonclaw", 60.0), ("stealthrock", 40.0)),
        items=(("choicescarf", 30.0), ("lifeorb", 25.0), ("focussash", 20.0)),
        abilities=(("roughskin", 99.5),),
    ),
    _usage(
        "dragonite",
        3,
        moves=(("extremespeed", 80.0), ("earthquake", 50.0)),
        items=(("lifeorb", 60.0),),
        abilities=(("multiscale", 99.4),),
    ),
)


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    try:
        async with factory() as session:
            yield session
            await session.rollback()
    finally:
        await engine.dispose()


@pytest.fixture
async def client(session: AsyncSession) -> AsyncIterator[AsyncClient]:
    regulation = Regulation(
        code=f"BUILDER-TEST-{datetime.now(UTC).timestamp()}",
        name="빌더 API 테스트",
        started_at=date(2026, 1, 1),
        rules={},
    )
    session.add(regulation)
    await session.flush()
    report = await ingest(
        session,
        result=CollectionResult(
            source="championsbattledata",
            attribution=Attribution(
                text="Battle data provided by Pokémon Champions Battle Data",
                url="https://championsbattledata.com",
            ),
            format="Singles",
            season="Current",
            collected_at=datetime.now(UTC),
            entries=ENTRIES,
        ),
        regulation_id=regulation.id,
    )
    assert report.activated, report.unresolved

    async def override() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_session] = override
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            yield http
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
async def defaults(client: AsyncClient) -> dict:
    response = await client.get("/api/v1/builder/defaults/garchomp")
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
async def threats(client: AsyncClient, defaults: dict) -> dict:
    response = await client.post("/api/v1/builder/threats", json={"build": defaults["build"]})
    assert response.status_code == 200, response.text
    return response.json()


class TestDefaults:
    """기본값 = 메타 1위 조합 + 채용률 상위 공격 기술 (2026-12-10 사용자 결정)."""

    async def test_meta_top_combination(self, defaults: dict) -> None:
        build = defaults["build"]
        assert build["item"] == "choicescarf"
        assert build["ability"] == "roughskin"
        assert build["nature"] == "adamant"
        assert build["spread"] == PHYSICAL

    async def test_status_moves_are_not_defaults(self, defaults: dict) -> None:
        """스텔스록은 채용률이 높아도 공격 기술이 아니라 기본 기술에 들어가지 않는다."""
        assert defaults["build"]["moves"] == ["earthquake", "dragonclaw"]

    async def test_choices_have_korean_names(self, defaults: dict) -> None:
        assert all(choice["name_ko"] for choice in defaults["natures"])
        assert {c["option_id"] for c in defaults["abilities"]} == {"sandveil", "roughskin"}


class TestThreatList:
    async def test_every_opponent_is_evaluated(self, threats: dict) -> None:
        assert {o["pokemon_id"] for o in threats["opponents"]} == {
            "salamence",
            "garchomp",
            "dragonite",
        }

    async def test_base_row_comes_first(self, threats: dict) -> None:
        for opponent in threats["opponents"]:
            assert opponent["top"]["scenarios"][0]["kind"] == "base"

    async def test_mega_stone_sample_fights_as_mega(self, threats: dict) -> None:
        (salamence,) = [o for o in threats["opponents"] if o["pokemon_id"] == "salamence"]
        assert salamence["top"]["sample"]["form"]["option_id"] == "salamencemega"

    async def test_intimidate_has_an_entry_off_row(self, threats: dict) -> None:
        (salamence,) = [o for o in threats["opponents"] if o["pokemon_id"] == "salamence"]
        assert "entry_off" in [s["kind"] for s in salamence["top"]["scenarios"]]

    async def test_status_move_is_not_computed(self, threats: dict) -> None:
        """용의춤(변화 기술)은 계산 줄에 나오지 않는다."""
        (salamence,) = [o for o in threats["opponents"] if o["pokemon_id"] == "salamence"]
        moves = {a["move"]["option_id"] for a in salamence["top"]["scenarios"][0]["theirs"]}
        assert "dragondance" not in moves


class TestLicenseAndHonesty:
    """규칙을 테스트가 집행한다 — 출처 표기, 전제, 조합 확률 미표시."""

    async def test_both_sources_are_attributed(self, threats: dict) -> None:
        """메타 통계(championsbattledata)와 기술 수치(op.gg) 둘 다 (CLAUDE.md 8-2, ADR-009)."""
        urls = {a["url"] for a in threats["attributions"]}
        assert "https://championsbattledata.com" in urls
        assert "https://op.gg" in urls

    async def test_assumptions_are_stated(self, threats: dict) -> None:
        for sentence in BASE_ASSUMPTIONS:
            assert sentence in threats["assumptions"]

    async def test_no_combination_probability(self, threats: dict) -> None:
        """합성 샘플의 조합 확률은 존재하지 않는 숫자다 — 응답 어디에도 없다 (ADR-029)."""
        sample = threats["opponents"][0]["top"]["sample"]
        assert set(sample) == {"notation", "spread_rate", "nature", "item", "ability", "form"}


class TestDetail:
    async def test_all_samples_sorted(self, client: AsyncClient, defaults: dict) -> None:
        response = await client.post(
            "/api/v1/builder/threats/salamence", json={"build": defaults["build"]}
        )
        assert response.status_code == 200, response.text
        samples = response.json()["samples"]
        # 물리 배분 × (고집, 명랑) × 도구 2 × 특성 1 = 4.
        # 특수 배분은 고집(특공↓)·명랑(특공↓) 둘 다와 모순이라 빠진다.
        assert len(samples) == 4

    async def test_unknown_opponent_is_404(self, client: AsyncClient, defaults: dict) -> None:
        response = await client.post(
            "/api/v1/builder/threats/pikachu", json={"build": defaults["build"]}
        )
        assert response.status_code == 404


class TestInvalidBuilds:
    """부정 테스트 — 불가능한 샘플로 계산하지 않는다 (CLAUDE.md 5-0)."""

    @pytest.mark.parametrize(
        ("change", "expected"),
        [
            ({"ability": "intimidate"}, 422),  # 한카리아스는 위협을 가질 수 없다
            ({"pokemon_id": "garchompmega"}, 422),  # 메가 폼은 직접 고르지 않는다
            ({"moves": ["moonblast"]}, 422),  # 배울 수 없는 기술
            ({"spread": {**PHYSICAL, "defense": 32}}, 422),  # 총합 66 초과
            ({"nature": "notanature"}, 422),
        ],
    )
    async def test_rejected(
        self, client: AsyncClient, defaults: dict, change: dict, expected: int
    ) -> None:
        build = {**defaults["build"], **change}
        response = await client.post("/api/v1/builder/threats", json={"build": build})
        assert response.status_code == expected, response.text

    async def test_limit_is_capped(self, client: AsyncClient, defaults: dict) -> None:
        response = await client.post(
            "/api/v1/builder/threats",
            json={"build": defaults["build"], "limit": MAX_ENTRY_LIMIT + 1},
        )
        assert response.status_code == 422
