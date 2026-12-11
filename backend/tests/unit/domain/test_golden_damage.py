"""골든 데미지 케이스 (`tests/fixtures/golden_damage.json`).

보정 체인은 ADR-034 의 본가식이다. 이 케이스가 깨지면 기대값을 고치지 않는다 — 엔진을 고친다.

`move.move_id` 가 있는 케이스는 특성·필드를 시드(`abilities.json`, `moves.json`)에서 읽어
`resolve_attack()` 으로 푼다. 서비스가 쓰는 경로와 같아서, 배율 값뿐 아니라 발동 조건
(테크니션의 위력 60 이하, 필드의 땅 붙음)까지 함께 대조한다.
"""

import json
from pathlib import Path

import pytest

from app.domain.abilities import AbilityCatalog, BattlerView, Terrain, resolve_attack
from app.domain.damage import Weather, calculate
from app.domain.items import ItemCatalog
from app.domain.models import Attacker, Defender, MoveCategory, MoveSpec
from app.domain.movedex import MoveDex
from app.domain.stats import apply_stat_multiplier
from app.domain.typechart import PokemonType, TypeChart

DATA_DIR = Path(__file__).resolve().parents[3] / "data"
GOLDEN_PATH = Path(__file__).resolve().parents[2] / "fixtures" / "golden_damage.json"
CASES = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))["cases"]


@pytest.fixture(scope="module")
def chart():
    raw = json.loads((DATA_DIR / "typechart.json").read_text(encoding="utf-8"))
    return TypeChart.from_mapping(raw["chart"])


@pytest.fixture(scope="module")
def items():
    raw = json.loads((DATA_DIR / "items.json").read_text(encoding="utf-8"))
    return ItemCatalog.from_mapping(raw["items"])


@pytest.fixture(scope="module")
def abilities():
    raw = json.loads((DATA_DIR / "abilities.json").read_text(encoding="utf-8"))
    return AbilityCatalog.from_mapping(raw["abilities"], raw.get("terrains", {}))


@pytest.fixture(scope="module")
def moves():
    raw = json.loads((DATA_DIR / "moves.json").read_text(encoding="utf-8"))
    return MoveDex.from_mapping(raw["moves"])


@pytest.fixture(scope="module")
def seeds(chart, items, abilities, moves):
    return chart, items, abilities, moves


NO_ABILITY = "pressure"  # 시드의 kind NONE — 데미지에 아무 영향이 없는 특성


def _types(raw):
    return tuple(PokemonType(name) for name in raw)


def _seed_effects(abilities, moves, case, attacker_types, defender_types, weather):
    """특성·필드를 시드에서 푼다.

    시드 기술이 화면의 기술과 다르면 케이스가 무의미하므로 먼저 막는다.
    """
    move_raw = case["move"]
    entry = moves.get(move_raw["move_id"])
    assert (entry.power, entry.move_type.value, entry.category.name) == (
        move_raw["power"],
        move_raw["move_type"],
        move_raw["category"],
    ), "시드 기술 수치가 계산기 화면과 다르다"
    conditions = case.get("conditions", {})
    return resolve_attack(
        abilities,
        BattlerView(
            conditions.get("ability", NO_ABILITY),
            attacker_types,
            grounded=PokemonType.FLYING not in attacker_types,
        ),
        BattlerView(
            conditions.get("defender_ability", NO_ABILITY),
            defender_types,
            grounded=PokemonType.FLYING not in defender_types,
        ),
        entry,
        weather=weather,
        terrain=Terrain(conditions.get("terrain", "none")),
    )


def _run(seeds, case):
    chart, items, abilities, moves = seeds
    attacker_raw = case["attacker"]
    multiplier = attacker_raw.get("stat_multiplier", 1.0)
    special = attacker_raw["special_attack_stat"]
    physical = attacker_raw["attack_stat"]
    if multiplier != 1.0:
        special = apply_stat_multiplier(special, multiplier)
        physical = apply_stat_multiplier(physical, multiplier)
    attacker = Attacker(
        attack_stat=physical,
        special_attack_stat=special,
        types=_types(attacker_raw["types"]),
        is_burned=attacker_raw.get("is_burned", False),
    )
    defender_raw = case["defender"]
    defender = Defender(
        defense_stat=defender_raw["defense_stat"],
        special_defense_stat=defender_raw["special_defense_stat"],
        hp_stat=defender_raw["hp_stat"],
        types=_types(defender_raw["types"]),
    )
    move_raw = case["move"]
    move = MoveSpec(
        power=move_raw["power"],
        move_type=PokemonType(move_raw["move_type"]),
        category=MoveCategory[move_raw["category"]],
    )
    conditions = case.get("conditions", {})
    weather = Weather[conditions.get("weather", "CLEAR")]
    boosts = tuple(items.get(item_id).boost for item_id in conditions.get("item", []))
    field = conditions.get("field", 1.0)
    ability_boosts = ()
    stab = None
    if "move_id" in move_raw:
        effects = _seed_effects(abilities, moves, case, attacker.types, defender.types, weather)
        assert effects.attack_multiplier == 1.0, "실수치 단계 특성은 이 실행기가 아직 다루지 않는다"
        move, weather, field = effects.move, effects.weather, effects.field
        ability_boosts, stab = effects.boosts, effects.stab
    return calculate(
        chart,
        attacker,
        defender,
        move,
        weather=weather,
        is_critical=conditions.get("is_critical", False),
        screen=conditions.get("screen", 1.0),
        field_multiplier=field,
        ability=ability_boosts,
        item=boosts,
        stab=stab,
    )


class TestGoldenCases:
    """백투백 테스트 — 스마트누오(ADR-034 의 기준 계산기)와 16 roll 전부를 대조한다."""

    def test_fixture_is_not_empty(self):
        assert CASES, "골든 케이스가 0건이면 이 파일은 아무것도 지키지 않는다"

    @pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
    def test_all_sixteen_rolls(self, seeds, case):
        result = _run(seeds, case)
        assert list(result.rolls) == case["expected"]["rolls"]

    @pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
    def test_ko_summary(self, request, seeds, case):
        gap = case["expected"].get("ko_summary_gap")
        if gap:
            # 알려진 공백 — 계산기가 반영하는 효과를 엔진이 아직 모른다.
            # strict 라서 엔진이 고쳐지면 XPASS 로 실패해 이 표시를 지우게 된다.
            request.applymarker(pytest.mark.xfail(reason=gap, strict=True))
        result = _run(seeds, case)
        assert result.ko_summary == case["expected"]["ko_summary"]
