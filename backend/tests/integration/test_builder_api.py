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
from app.services.builder import BASE_ASSUMPTIONS, CANDIDATE_ASSUMPTIONS, PARTY_ASSUMPTIONS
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
    """기본값 = 메타 1위 조합 + 채용률 상위 기술, 변화 기술 포함 (2026-12-11 사용자 결정)."""

    async def test_meta_top_combination(self, defaults: dict) -> None:
        build = defaults["build"]
        assert build["item"] == "choicescarf"
        assert build["ability"] == "roughskin"
        assert build["nature"] == "adamant"
        assert build["spread"] == PHYSICAL

    async def test_status_moves_are_defaults_too(self, defaults: dict) -> None:
        """스텔스록도 채용률 순서대로 기본 기술에 들어간다 (2026-12-10 결정을 12-11 에 바꿨다)."""
        assert defaults["build"]["moves"] == ["earthquake", "dragonclaw", "stealthrock"]

    async def test_move_choices_say_whether_computed(self, defaults: dict) -> None:
        moves = {c["option_id"]: c for c in defaults["moves"]}
        assert moves["stealthrock"]["category"] == "status"
        assert moves["stealthrock"]["computed"] is False
        assert moves["earthquake"]["computed"] is True
        assert moves["earthquake"]["move_type"] == "ground"

    async def test_nature_choices_carry_modifiers(self, defaults: dict) -> None:
        natures = {c["option_id"]: c for c in defaults["natures"]}
        assert (natures["adamant"]["raised"], natures["adamant"]["lowered"]) == (
            "attack",
            "sp_attack",
        )
        assert (natures["hardy"]["raised"], natures["hardy"]["lowered"]) == (None, None)

    async def test_status_move_is_skipped_in_threats(self, threats: dict) -> None:
        """변화 기술은 내 기술 줄에 나오지 않고 전제에 '계산하지 않은 기술'로 적힌다."""
        mine = threats["opponents"][0]["top"]["scenarios"][0]["mine"]
        assert "stealthrock" not in {a["move"]["option_id"] for a in mine}
        assert any("계산하지 않은 기술" in sentence for sentence in threats["assumptions"])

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

    async def test_every_row_has_an_outcome(self, threats: dict) -> None:
        for opponent in threats["opponents"]:
            for scenario in opponent["top"]["scenarios"]:
                assert scenario["outcome"] in {"win", "lose", "contested"}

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
        """합성 샘플의 조합 확률은 존재하지 않는 숫자다 — 응답 어디에도 없다 (ADR-029).

        `points` 는 B-2 에서 더했다 — 샘플을 후보 목표로 되돌려 보내는 배분 값이다.
        """
        sample = threats["opponents"][0]["top"]["sample"]
        assert set(sample) == {
            "notation",
            "points",
            "spread_rate",
            "nature",
            "item",
            "ability",
            "form",
        }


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


# ---------------------------------------------------------------------------
# 내 샘플 후보 (ADR-029 B-2, ADR-032)
# ---------------------------------------------------------------------------


def _opponent(threats: dict, pokemon_id: str) -> dict:
    """위협 목록의 대표 샘플 한 줄을 목표의 상대로 바꾼다 — 화면이 하는 일과 같다."""
    (row,) = [o for o in threats["opponents"] if o["pokemon_id"] == pokemon_id]
    sample = row["top"]["sample"]
    return {
        "pokemon_id": pokemon_id,
        "ability": sample["ability"]["option_id"],
        "nature": sample["nature"]["option_id"],
        "item": sample["item"]["option_id"] if sample["item"] else None,
        "spread": sample["points"],
    }


@pytest.fixture
async def candidates(client: AsyncClient, defaults: dict, threats: dict) -> dict:
    response = await client.post(
        "/api/v1/builder/candidates",
        json={
            "build": defaults["build"],
            "goals": [
                {
                    "kind": "survive",
                    "opponent": _opponent(threats, "salamence"),
                    "move": "doubleedge",
                },
                {"kind": "outspeed", "opponent": _opponent(threats, "dragonite")},
            ],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


class TestCandidates:
    async def test_every_candidate_meets_every_goal(self, candidates: dict) -> None:
        """돌려준 후보 전부에 대해 — 기본 줄 재판정이 모든 목표를 만족한다 (ADR-032)."""
        assert candidates["candidates"]
        labels = [goal["label"] for goal in candidates["goals"]]
        for candidate in candidates["candidates"]:
            assert [check["goal"] for check in candidate["checks"]] == labels
            assert all(check["satisfied"] for check in candidate["checks"])
            assert candidate["remaining_points"] == 66 - sum(candidate["spread"].values())

    async def test_goal_labels_name_the_sample(self, candidates: dict) -> None:
        """근거는 '어떤 포켓몬'이 아니라 구체적인 샘플을 말한다 (ADR-029 사용자 요구)."""
        survive, outspeed = (goal["label"] for goal in candidates["goals"])
        assert "메가보만다" in survive and "이판사판태클" in survive and "버팀" in survive
        assert "망나뇽" in outspeed and outspeed.endswith("추월")

    async def test_items_come_from_my_meta(self, candidates: dict) -> None:
        """후보 도구 = 내 포켓몬의 메타 상위 도구 + 지금 고른 도구 (2026-12-10 사용자 결정)."""
        used = {
            item["option_id"] if item else None
            for candidate in candidates["candidates"]
            for item in candidate["items"]
        }
        assert used <= {"choicescarf", "lifeorb", "focussash"}

    async def test_license_and_assumptions(self, candidates: dict) -> None:
        urls = {a["url"] for a in candidates["attributions"]}
        assert {"https://championsbattledata.com", "https://op.gg"} <= urls
        for sentence in CANDIDATE_ASSUMPTIONS:
            assert sentence in candidates["assumptions"]

    async def test_priority_spends_remaining_points(
        self, client: AsyncClient, defaults: dict, threats: dict
    ) -> None:
        response = await client.post(
            "/api/v1/builder/candidates",
            json={
                "build": defaults["build"],
                "goals": [{"kind": "outspeed", "opponent": _opponent(threats, "dragonite")}],
                "priority": "physical_offense",
            },
        )
        assert response.status_code == 200, response.text
        for candidate in response.json()["candidates"]:
            assert candidate["spread"]["attack"] == 32


class TestInvalidGoals:
    """부정 테스트 — 성립할 수 없는 목표는 계산하지 않는다."""

    @pytest.mark.parametrize(
        "goal",
        [
            # 추월 목표에 기술
            {"kind": "outspeed", "move": "earthquake"},
            # 버티기 목표에 기술 없음
            {"kind": "survive"},
            # 확정타 기술이 내 샘플에 없다
            {"kind": "knockout", "move": "outrage"},
            # 상대가 배울 수 없는 기술
            {"kind": "survive", "move": "moonblast"},
            # 변화 기술은 버틸 대상이 아니다
            {"kind": "survive", "move": "dragondance"},
            # 타수 상한
            {"kind": "survive", "move": "doubleedge", "hits": 5},
        ],
    )
    async def test_rejected(
        self, client: AsyncClient, defaults: dict, threats: dict, goal: dict
    ) -> None:
        payload = {
            "build": defaults["build"],
            "goals": [{"opponent": _opponent(threats, "salamence"), **goal}],
        }
        response = await client.post("/api/v1/builder/candidates", json=payload)
        assert response.status_code == 422, response.text

    async def test_needs_a_goal(self, client: AsyncClient, defaults: dict) -> None:
        response = await client.post(
            "/api/v1/builder/candidates", json={"build": defaults["build"], "goals": []}
        )
        assert response.status_code == 422


# ---------------------------------------------------------------------------
# 파티 약점과 동료 후보 (ADR-029 B-3, ADR-033)
# ---------------------------------------------------------------------------


@pytest.fixture
async def party(client: AsyncClient, defaults: dict) -> dict:
    response = await client.post("/api/v1/builder/party", json={"members": [defaults["build"]]})
    assert response.status_code == 200, response.text
    return response.json()


class TestParty:
    """메타 3종(메가보만다·한카리아스·망나뇽) 대 한카리아스 한 마리 파티."""

    async def test_weaknesses_in_meta_rank_order(self, party: dict) -> None:
        """한카리아스는 망나뇽은 이기지만 메가보만다·미러는 확실히 이기지 못한다."""
        assert party["opponents_checked"] == 3
        assert [w["pokemon_id"] for w in party["weaknesses"]] == ["salamence", "garchomp"]
        assert party["targets"] == ["salamence", "garchomp"]
        for weakness in party["weaknesses"]:
            assert [c["member"] for c in weakness["checks"]] == [0]
            assert weakness["face"] or weakness["wall"]

    async def test_party_member_is_not_a_teammate(self, party: dict) -> None:
        assert "garchomp" not in {m["pokemon_id"] for m in party["teammates"]}

    async def test_teammate_covers_are_per_target(self, party: dict) -> None:
        assert party["teammates"], "메가보만다가 미러 한카리아스를 대면으로 이긴다"
        for mate in party["teammates"]:
            assert [c["weakness"] for c in mate["covers"]] == party["targets"]
            wins = [c for c in mate["covers"] if "win" in (c["face"], c["switch_in"])]
            assert mate["covered"] == len(wins) > 0

    async def test_teammate_build_joins_the_party(
        self, client: AsyncClient, defaults: dict, party: dict
    ) -> None:
        """동료 샘플은 그대로 파티 요청에 넣을 수 있는 모양이다."""
        mate = party["teammates"][0]["build"]
        response = await client.post(
            "/api/v1/builder/party", json={"members": [defaults["build"], mate]}
        )
        assert response.status_code == 200, response.text
        for weakness in response.json()["weaknesses"]:
            assert [c["member"] for c in weakness["checks"]] == [0, 1]

    async def test_full_party_gets_no_teammates(self, client: AsyncClient, defaults: dict) -> None:
        """여섯 마리면 동료를 더 넣을 자리가 없다 (같은 포켓몬 중복은 여기서 검사하지 않는다)."""
        response = await client.post(
            "/api/v1/builder/party", json={"members": [defaults["build"]] * 6}
        )
        assert response.status_code == 200, response.text
        assert response.json()["teammates"] == []

    async def test_license_and_assumptions(self, party: dict) -> None:
        urls = {a["url"] for a in party["attributions"]}
        assert {"https://championsbattledata.com", "https://op.gg"} <= urls
        for sentence in PARTY_ASSUMPTIONS:
            assert sentence in party["assumptions"]

    async def test_no_combination_probability(self, party: dict) -> None:
        keys = {"notation", "points", "spread_rate", "nature", "item", "ability", "form"}
        for weakness in party["weaknesses"]:
            assert set(weakness["sample"]) == keys
        for mate in party["teammates"]:
            assert set(mate["sample"]) == keys


class TestInvalidParty:
    """부정 테스트 — 빈 파티, 일곱 마리, 불가능한 샘플은 계산하지 않는다."""

    async def test_empty(self, client: AsyncClient) -> None:
        response = await client.post("/api/v1/builder/party", json={"members": []})
        assert response.status_code == 422

    async def test_seven(self, client: AsyncClient, defaults: dict) -> None:
        response = await client.post(
            "/api/v1/builder/party", json={"members": [defaults["build"]] * 7}
        )
        assert response.status_code == 422

    async def test_impossible_member(self, client: AsyncClient, defaults: dict) -> None:
        member = {**defaults["build"], "spread": {"hp": 32, "attack": 32, "speed": 32}}
        response = await client.post(
            "/api/v1/builder/party", json={"members": [defaults["build"], member]}
        )
        assert response.status_code == 422
