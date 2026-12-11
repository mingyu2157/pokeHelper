"""골든 데미지 케이스 (`tests/fixtures/golden_damage.json`).

보정 체인은 ADR-034 의 본가식이다. 이 케이스가 깨지면 기대값을 고치지 않는다 — 엔진을 고친다.
"""

import json
from pathlib import Path

import pytest

from app.domain.damage import Weather, calculate
from app.domain.items import ItemCatalog
from app.domain.models import Attacker, Defender, MoveCategory, MoveSpec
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


def _types(raw):
    return tuple(PokemonType(name) for name in raw)


def _run(chart, items, case):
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
    boosts = tuple(items.get(item_id).boost for item_id in conditions.get("item", []))
    return calculate(
        chart,
        attacker,
        defender,
        move,
        weather=Weather[conditions.get("weather", "CLEAR")],
        is_critical=conditions.get("is_critical", False),
        screen=conditions.get("screen", 1.0),
        field_multiplier=conditions.get("field", 1.0),
        item=boosts,
    )


class TestGoldenCases:
    """백투백 테스트 — 스마트누오(ADR-034 의 기준 계산기)와 16 roll 전부를 대조한다."""

    def test_fixture_is_not_empty(self):
        assert CASES, "골든 케이스가 0건이면 이 파일은 아무것도 지키지 않는다"

    @pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
    def test_all_sixteen_rolls(self, chart, items, case):
        result = _run(chart, items, case)
        assert list(result.rolls) == case["expected"]["rolls"]

    @pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
    def test_ko_summary(self, chart, items, case):
        result = _run(chart, items, case)
        assert result.ko_summary == case["expected"]["ko_summary"]
