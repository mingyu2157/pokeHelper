"""도구 효과 해석 테스트.

도메인은 도구를 "이미 분류된 효과"로만 다룬다. JSON 로딩은 바깥 계층 몫이다 (ADR-007).
"""

import json
from pathlib import Path

import pytest

from app.domain.damage import Stage, nominal
from app.domain.exceptions import UnknownItemEffect, UnknownPokemonType
from app.domain.items import (
    ItemCatalog,
    ItemEffectKind,
    defensive_boosts,
    grants_immunity,
    offensive_boosts,
    stat_multiplier,
)
from app.domain.nature import StatKey
from app.domain.typechart import PokemonType

ITEMS_PATH = Path(__file__).resolve().parents[3] / "data" / "items.json"


def offensive_multiplier(effect, move_type, effectiveness):
    """걸린 배율의 표기값. 어느 도구가 걸리는지를 보는 테스트용이다."""
    return nominal(offensive_boosts(effect, move_type, effectiveness))


def defensive_multiplier(effect, move_type, effectiveness):
    return nominal(defensive_boosts(effect, move_type, effectiveness))


@pytest.fixture(scope="module")
def raw_data():
    with ITEMS_PATH.open(encoding="utf-8") as file:
        return json.load(file)


@pytest.fixture(scope="module")
def catalog(raw_data):
    return ItemCatalog.from_mapping(raw_data["items"])


class TestDataFile:
    def test_every_item_has_a_known_kind(self, raw_data):
        known = {kind.name for kind in ItemEffectKind}
        for item_id, entry in raw_data["items"].items():
            assert entry["kind"] in known, f"{item_id}: {entry['kind']}"

    def test_every_item_records_a_source(self, raw_data):
        allowed = {"champions-helper", "mainline-assumed", "user-confirmed", "verified"}
        for item_id, entry in raw_data["items"].items():
            assert entry.get("source") in allowed, f"{item_id}"

    def test_damage_items_have_multipliers(self, raw_data):
        needs_multiplier = {
            "DAMAGE_FLAT",
            "DAMAGE_TYPE",
            "DAMAGE_SUPER_EFFECTIVE",
            "DEFENSIVE_TYPE_RESIST",
            "SPEED",
            "STAT",
        }
        for item_id, entry in raw_data["items"].items():
            if entry["kind"] in needs_multiplier:
                assert isinstance(entry.get("multiplier"), (int, float)), item_id

    def test_type_scoped_items_name_a_type(self, raw_data):
        needs_type = {"DAMAGE_TYPE", "DEFENSIVE_TYPE_RESIST", "TYPE_IMMUNITY"}
        for item_id, entry in raw_data["items"].items():
            if entry["kind"] in needs_type:
                assert "move_type" in entry, item_id
                PokemonType(entry["move_type"])  # 알 수 없는 타입이면 예외

    def test_stat_items_name_a_stat(self, raw_data):
        for item_id, entry in raw_data["items"].items():
            if entry["kind"] == "STAT":
                assert entry.get("stat") in {"attack", "defense", "sp_attack", "sp_defense"}, (
                    item_id
                )

    def test_user_confirmed_items_record_when(self, raw_data):
        """user-confirmed 는 확인 날짜가 note 에 있어야 한다 (시드 _meta 규칙)."""
        for item_id, entry in raw_data["items"].items():
            if entry["source"] == "user-confirmed":
                assert "사용자 확인" in entry.get("note", ""), item_id

    @pytest.mark.parametrize(
        ("item_id", "stat"),
        [("choiceband", "attack"), ("choicespecs", "sp_attack"), ("assaultvest", "sp_defense")],
    )
    def test_confirmed_stat_items(self, raw_data, item_id, stat):
        """2026-12-10 사용자 확인 — 챔피언스도 본가와 같은 1.5배."""
        entry = raw_data["items"][item_id]
        assert (entry["kind"], entry["stat"], entry["multiplier"]) == ("STAT", stat, 1.5)
        assert entry["source"] == "user-confirmed"

    def test_life_orb_value_comes_from_champions_source(self, raw_data):
        """유일하게 챔피언스 자료로 확인된 수치다."""
        assert raw_data["items"]["lifeorb"]["source"] == "champions-helper"
        assert raw_data["items"]["lifeorb"]["multiplier"] == 1.3


class TestOffensiveMultiplier:
    def test_unknown_item_is_neutral(self, catalog):
        assert offensive_multiplier(None, PokemonType.FIRE, 1.0) == 1.0

    def test_flat_item_applies_to_everything(self, catalog):
        orb = catalog.get("lifeorb")
        assert offensive_multiplier(orb, PokemonType.FIRE, 1.0) == 1.3
        assert offensive_multiplier(orb, PokemonType.WATER, 0.5) == 1.3

    def test_type_item_applies_only_to_matching_type(self, catalog):
        magnet = catalog.get("magnet")
        assert offensive_multiplier(magnet, PokemonType.ELECTRIC, 1.0) == 1.2
        assert offensive_multiplier(magnet, PokemonType.FIRE, 1.0) == 1.0

    @pytest.mark.parametrize(
        ("effectiveness", "expected"),
        [(4.0, 1.2), (2.0, 1.2), (1.0, 1.0), (0.5, 1.0), (0.0, 1.0)],
    )
    def test_expert_belt_needs_super_effective(self, catalog, effectiveness, expected):
        belt = catalog.get("expertbelt")
        assert offensive_multiplier(belt, PokemonType.FIRE, effectiveness) == expected

    def test_defensive_item_does_not_boost_offense(self, catalog):
        shuca = catalog.get("shucaberry")
        assert offensive_multiplier(shuca, PokemonType.GROUND, 2.0) == 1.0

    def test_non_damage_item_is_neutral(self, catalog):
        assert offensive_multiplier(catalog.get("leftovers"), PokemonType.FIRE, 2.0) == 1.0
        assert offensive_multiplier(catalog.get("choicescarf"), PokemonType.FIRE, 2.0) == 1.0


class TestStages:
    """결정 테이블 — 도구 종류 → 배율이 걸리는 단계와 4096 값 (ADR-034)."""

    @pytest.mark.parametrize(
        ("item_id", "stage", "value"),
        [
            ("lifeorb", Stage.FINAL, 5324),
            ("expertbelt", Stage.FINAL, 4915),
            ("magnet", Stage.POWER, 4915),
            ("charcoal", Stage.POWER, 4915),
            ("shucaberry", Stage.FINAL, 2048),
        ],
    )
    def test_table(self, catalog, item_id, stage, value):
        boost = catalog.get(item_id).boost
        assert (boost.stage, boost.value) == (stage, value)

    def test_life_orb_overrides_nearest_value(self, catalog):
        """경계값 분석 — 1.3 에 가장 가까운 값은 5325 지만 생명의구슬은 본가 값 5324 를 쓴다."""
        orb = catalog.get("lifeorb")
        assert orb.chain_4096 == 5324
        assert orb.boost.multiplier == 1.3

    def test_nearest_value_is_used_without_override(self, catalog):
        assert catalog.get("magnet").chain_4096 is None

    @pytest.mark.parametrize("raw", [0, -1, 1.5, True, "5324"])
    def test_invalid_chain_is_rejected(self, raw):
        """부정 테스트 — chain_4096 은 양의 정수만."""
        with pytest.raises(UnknownItemEffect):
            ItemCatalog.from_mapping(
                {"x": {"kind": "DAMAGE_FLAT", "multiplier": 1.3, "chain_4096": raw}}
            )


class TestDefensiveMultiplier:
    def test_unknown_item_is_neutral(self, catalog):
        assert defensive_multiplier(None, PokemonType.GROUND, 2.0) == 1.0

    def test_shuca_halves_super_effective_ground(self, catalog):
        shuca = catalog.get("shucaberry")
        assert defensive_multiplier(shuca, PokemonType.GROUND, 2.0) == 0.5
        assert defensive_multiplier(shuca, PokemonType.GROUND, 4.0) == 0.5

    def test_shuca_does_nothing_when_not_super_effective(self, catalog):
        shuca = catalog.get("shucaberry")
        assert defensive_multiplier(shuca, PokemonType.GROUND, 1.0) == 1.0

    def test_shuca_does_nothing_against_other_types(self, catalog):
        shuca = catalog.get("shucaberry")
        assert defensive_multiplier(shuca, PokemonType.FIRE, 2.0) == 1.0

    def test_offensive_item_does_not_reduce_damage(self, catalog):
        assert defensive_multiplier(catalog.get("lifeorb"), PokemonType.GROUND, 2.0) == 1.0


class TestImmunity:
    def test_air_balloon_blocks_ground(self, catalog):
        assert grants_immunity(catalog.get("airballoon"), PokemonType.GROUND) is True

    def test_air_balloon_does_not_block_other_types(self, catalog):
        assert grants_immunity(catalog.get("airballoon"), PokemonType.FIRE) is False

    def test_other_items_grant_no_immunity(self, catalog):
        assert grants_immunity(catalog.get("lifeorb"), PokemonType.GROUND) is False
        assert grants_immunity(None, PokemonType.GROUND) is False


class TestStatMultiplier:
    """동등 분할 — (도구 종류 × 스탯) 칸마다 대표값 하나. 실수치 도구는 자기 스탯에만 곱한다."""

    @pytest.mark.parametrize(
        ("item_id", "stat", "expected"),
        [
            ("choiceband", StatKey.ATTACK, 1.5),
            ("choiceband", StatKey.SP_ATTACK, 1.0),
            ("choiceband", StatKey.DEFENSE, 1.0),
            ("choicespecs", StatKey.SP_ATTACK, 1.5),
            ("choicespecs", StatKey.ATTACK, 1.0),
            ("assaultvest", StatKey.SP_DEFENSE, 1.5),
            ("assaultvest", StatKey.DEFENSE, 1.0),
            # 스피드 도구는 speed.py 소관이다. 실수치 도구로 섞이지 않는다.
            ("choicescarf", StatKey.SPEED, 1.0),
            ("lifeorb", StatKey.ATTACK, 1.0),
        ],
    )
    def test_multiplier(self, catalog, item_id, stat, expected):
        assert stat_multiplier(catalog.get(item_id), stat) == expected

    def test_no_item_is_neutral(self):
        assert stat_multiplier(None, StatKey.ATTACK) == 1.0

    def test_stat_items_are_not_damage_multipliers(self, catalog):
        """구애머리띠를 데미지 배율로도 곱하면 1.5배가 두 번 걸린다."""
        band = catalog.get("choiceband")
        assert offensive_multiplier(band, PokemonType.NORMAL, 1.0) == 1.0
        assert defensive_multiplier(catalog.get("assaultvest"), PokemonType.FIRE, 2.0) == 1.0

    def test_stat_is_parsed(self, catalog):
        assert catalog.get("assaultvest").stat is StatKey.SP_DEFENSE

    @pytest.mark.parametrize("raw", ["hp", "mystery"])
    def test_bad_stat_is_rejected(self, raw):
        """HP 에 곱하는 도구는 없다. 오타를 조용히 무시하면 그 도구가 계산에서 빠진다."""
        with pytest.raises(UnknownItemEffect):
            ItemCatalog.from_mapping(
                {"x": {"name_en": "X", "kind": "STAT", "stat": raw, "multiplier": 1.5}}
            )


class TestCatalog:
    def test_missing_item_returns_none(self, catalog):
        assert catalog.get("nonexistent") is None

    def test_unknown_kind_is_rejected(self):
        with pytest.raises(UnknownItemEffect):
            ItemCatalog.from_mapping({"x": {"name_en": "X", "kind": "MYSTERY"}})

    def test_unknown_type_is_rejected(self):
        with pytest.raises(UnknownPokemonType):
            ItemCatalog.from_mapping(
                {"x": {"name_en": "X", "kind": "DAMAGE_TYPE", "move_type": "mystery"}}
            )

    def test_catalog_covers_the_seeded_items(self, catalog, raw_data):
        for item_id in raw_data["items"]:
            assert catalog.get(item_id) is not None


class TestUnmodeled:
    """동등 분할 — 상성 클래스(4배·2배·등배·반감)마다 대표값 하나로, UNMODELED 도구가
    세 판정(공격 배율·방어 배율·무효) 어디에서도 효과를 내지 않는지 본다.

    배율이 NONE 과 같다는 것까지가 도메인의 약속이다. "반영되지 않았다"는 표시는
    서비스 계층 몫이다 (services/ev_tune.py).
    """

    @pytest.fixture
    def unmodeled(self):
        catalog = ItemCatalog.from_mapping(
            {"garchompite": {"name_en": "Garchompite", "kind": "UNMODELED", "source": "unmodeled"}}
        )
        return catalog.get("garchompite")

    def test_kind_is_parsed(self, unmodeled):
        assert unmodeled.kind is ItemEffectKind.UNMODELED

    def test_is_not_the_same_claim_as_none(self):
        """배율이 같아도 다른 값이다. 하나로 합치면 '무관하다'와 '모른다'가 구분되지 않는다."""
        assert ItemEffectKind.UNMODELED is not ItemEffectKind.NONE

    @pytest.mark.parametrize("effectiveness", [4.0, 2.0, 1.0, 0.5])
    def test_offense_is_neutral(self, unmodeled, effectiveness):
        assert offensive_multiplier(unmodeled, PokemonType.DRAGON, effectiveness) == 1.0

    @pytest.mark.parametrize("effectiveness", [4.0, 2.0, 1.0])
    def test_defense_is_neutral(self, unmodeled, effectiveness):
        assert defensive_multiplier(unmodeled, PokemonType.ICE, effectiveness) == 1.0

    def test_grants_no_immunity(self, unmodeled):
        assert grants_immunity(unmodeled, PokemonType.GROUND) is False
