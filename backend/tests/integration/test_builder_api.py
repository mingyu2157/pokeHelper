"""파티 빌더 위협 목록 API 통합 테스트 (ADR-029 B-1c).

`test_meta_api.py` 와 같은 방식이다 — 실제 Postgres 에 스냅샷을 `ingest()` 로 만들고,
API 가 테스트 세션을 쓰게 한 뒤 롤백한다. 커밋하지 않는다.

`db` 마커가 붙어 있다.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core import seed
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
from app.services import builder as builder_service
from app.services.builder import (
    BASE_ASSUMPTIONS,
    CANDIDATE_ASSUMPTIONS,
    NO_META_ASSUMPTION,
    PARTY_ASSUMPTIONS,
)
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

    async def test_focus_sash_is_named_on_the_lines_it_holds(
        self, client: AsyncClient, defaults: dict
    ) -> None:
        """기합의띠를 들면 쓰러질 줄에 그 도구가 실린다 — 확정타가 % 보다 늦은 이유 (2026-12-12)."""
        build = {**defaults["build"], "item": "focussash"}
        response = await client.post("/api/v1/builder/threats", json={"build": build})
        assert response.status_code == 200, response.text
        lines = [
            attack
            for opponent in response.json()["opponents"]
            for scenario in opponent["top"]["scenarios"]
            if scenario["kind"] == "base"
            for attack in scenario["theirs"]
        ]
        held = [a for a in lines if a["held_by"] is not None]
        assert held, "이 메타에는 한카리아스를 한 방에 쓰러뜨리는 줄이 있어야 한다"
        for attack in lines:
            assert (attack["held_by"] is not None) == (attack["max_percent"] >= 100)
        assert {a["held_by"]["option_id"] for a in held} == {"focussash"}
        assert all(a["held_by"]["name_ko"] == "기합의띠" for a in held)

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

    async def test_alternatives_follow_in_cover_order(self, party: dict) -> None:
        """대표 샘플 다음에 나머지 샘플이 잘 받아주는 순으로 온다 (2026-12-12 사용자 결정)."""
        for mate in party["teammates"]:
            samples = [mate, *mate["alternatives"]]
            keys = [(-s["covered"], -s["switch_wins"], -s["face_wins"]) for s in samples]
            assert keys == sorted(keys)
            for alternative in mate["alternatives"]:
                assert alternative["build"]["pokemon_id"] == mate["pokemon_id"]
                assert [c["weakness"] for c in alternative["covers"]] == party["targets"]

    async def test_other_items_are_judged_too(
        self, client: AsyncClient, defaults: dict, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """도구별 대표 샘플 — 상위 샘플 밖의 도구도 판정에 들어온다.

        이 메타의 보만다 샘플은 4개뿐이라 기본값(상위 5개)으로는 생명의구슬이 이미 들어 있다.
        상위를 1개로 줄여야 "상위 밖 도구를 더하는" 동작만 따로 확인된다.
        """
        monkeypatch.setattr(builder_service, "TEAMMATE_SAMPLES", 1)
        response = await client.post("/api/v1/builder/party", json={"members": [defaults["build"]]})
        assert response.status_code == 200, response.text
        (salamence,) = [m for m in response.json()["teammates"] if m["pokemon_id"] == "salamence"]
        samples = [salamence, *salamence["alternatives"]]
        assert len(samples) == 2
        assert {s["sample"]["item"]["option_id"] for s in samples} == {"salamencite", "lifeorb"}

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


def _loop_running_here() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


class TestComputeOffEventLoop:
    """규칙을 테스트가 집행한다 — 수 초 걸리는 계산은 이벤트 루프 밖 스레드에서 돈다.

    루프에서 돌리면 그동안 워커가 헬스체크도 받지 못해, 요청이 겹칠 때 운영 ALB 가
    60초 뒤 504 를 냈다 (2026-12-13). 계산 함수가 불린 스레드에 실행 중인 루프가 없어야 한다.
    """

    async def test_party(
        self, client: AsyncClient, defaults: dict, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[bool] = []
        original = builder_service._party_out

        def spy(*args: object) -> object:
            seen.append(_loop_running_here())
            return original(*args)  # type: ignore[arg-type]

        monkeypatch.setattr(builder_service, "_party_out", spy)
        response = await client.post("/api/v1/builder/party", json={"members": [defaults["build"]]})
        assert response.status_code == 200, response.text
        assert seen == [False]

    async def test_threat_list(
        self, client: AsyncClient, defaults: dict, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[bool] = []
        original = builder_service._threat_list_out

        def spy(*args: object) -> object:
            seen.append(_loop_running_here())
            return original(*args)  # type: ignore[arg-type]

        monkeypatch.setattr(builder_service, "_threat_list_out", spy)
        response = await client.post("/api/v1/builder/threats", json={"build": defaults["build"]})
        assert response.status_code == 200, response.text
        assert seen == [False]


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


# ---------------------------------------------------------------------------
# 메타 순위에 없는 포켓몬 (2026-12-12 사용자 결정)
# ---------------------------------------------------------------------------

#: 테스트 스냅샷(ENTRIES)에 없고 마스터 시드에는 있는 포켓몬.
NO_META_ID = "pikachu"


@pytest.fixture
async def no_meta_defaults(client: AsyncClient) -> dict:
    response = await client.get(f"/api/v1/builder/defaults/{NO_META_ID}")
    assert response.status_code == 200, response.text
    return response.json()


def _with_move(defaults: dict, move: str) -> dict:
    return {**defaults["build"], "moves": [move]}


class TestNoMetaDefaults:
    """동등 분할 — 메타에 있는 포켓몬 / 없는 포켓몬 / 시드에 없는 id / 배틀 전용 폼."""

    async def test_neutral_empty_sample(self, no_meta_defaults: dict) -> None:
        """추측한 배분을 넣지 않는다 — 무보정·노력치 0·도구 없음·기술 비움."""
        build = no_meta_defaults["build"]
        assert no_meta_defaults["has_meta"] is False
        assert build["nature"] == "hardy"
        assert set(build["spread"].values()) == {0}
        assert build["item"] is None
        assert build["moves"] == []
        assert build["ability"] == "static"
        assert no_meta_defaults["name_ko"] == "피카츄"

    async def test_assumption_says_no_meta(self, no_meta_defaults: dict) -> None:
        assert NO_META_ASSUMPTION in no_meta_defaults["assumptions"]

    async def test_meta_pokemon_has_no_such_assumption(self, defaults: dict) -> None:
        assert defaults["has_meta"] is True
        assert defaults["assumptions"] == []

    async def test_unknown_id_is_422(self, client: AsyncClient) -> None:
        response = await client.get("/api/v1/builder/defaults/notapokemon")
        assert response.status_code == 422

    async def test_battle_only_form_is_422(self, client: AsyncClient) -> None:
        response = await client.get("/api/v1/builder/defaults/absolmega")
        assert response.status_code == 422

    async def test_empty_moves_cannot_be_computed(
        self, client: AsyncClient, no_meta_defaults: dict
    ) -> None:
        """기본값은 기술이 비어 있어도 되지만, 계산 요청은 1개 이상이어야 받는다."""
        response = await client.post(
            "/api/v1/builder/threats", json={"build": no_meta_defaults["build"]}
        )
        assert response.status_code == 422

    async def test_threats_after_choosing_a_move(
        self, client: AsyncClient, no_meta_defaults: dict
    ) -> None:
        response = await client.post(
            "/api/v1/builder/threats",
            json={"build": _with_move(no_meta_defaults, "thunderbolt")},
        )
        assert response.status_code == 200, response.text
        assert response.json()["opponents"]

    async def test_candidates_note_no_meta(
        self, client: AsyncClient, no_meta_defaults: dict, threats: dict
    ) -> None:
        response = await client.post(
            "/api/v1/builder/candidates",
            json={
                "build": _with_move(no_meta_defaults, "thunderbolt"),
                "goals": [{"kind": "outspeed", "opponent": _opponent(threats, "dragonite")}],
            },
        )
        assert response.status_code == 200, response.text
        assert NO_META_ASSUMPTION in response.json()["assumptions"]


class TestItemChoices:
    """직접 샘플을 짜려면 메타 밖 도구도 골라야 한다 — 채용률 순 다음 이름 순."""

    async def test_every_holdable_item_is_offered(self, no_meta_defaults: dict) -> None:
        offered = {choice["option_id"] for choice in no_meta_defaults["items"]}
        assert offered == set(seed.item_name_map().ids())
        assert all(choice["rate"] is None for choice in no_meta_defaults["items"])

    async def test_meta_items_first(self, defaults: dict) -> None:
        rates = [choice["rate"] for choice in defaults["items"]]
        assert defaults["items"][0]["option_id"] == "choicescarf"
        first_unrated = rates.index(None)
        assert all(rate is not None for rate in rates[:first_unrated])
        assert all(rate is None for rate in rates[first_unrated:])


class TestPokemonList:
    """마스터 시드만 쓴다 — 수집 통계를 싣지 않는다 (CLAUDE.md 8-2)."""

    async def test_lists_pokemon_outside_meta(self, client: AsyncClient) -> None:
        response = await client.get("/api/v1/builder/pokemon")
        assert response.status_code == 200, response.text
        listed = {p["pokemon_id"]: p for p in response.json()["pokemon"]}
        assert listed[NO_META_ID]["name_ko"] == "피카츄"
        assert set(listed) == set(seed.pokedex().selectable_ids())

    async def test_no_battle_only_forms(self, client: AsyncClient) -> None:
        response = await client.get("/api/v1/builder/pokemon")
        assert "absolmega" not in {p["pokemon_id"] for p in response.json()["pokemon"]}

    async def test_carries_no_usage_numbers(self, client: AsyncClient) -> None:
        response = await client.get("/api/v1/builder/pokemon")
        assert set(response.json()["pokemon"][0]) == {"pokemon_id", "name_ko"}
