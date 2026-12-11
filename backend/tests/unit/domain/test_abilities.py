"""특성 효과 해석 테스트 (ADR-030).

도메인은 특성을 "이미 분류된 효과"로만 다룬다. 시드 JSON 은 테스트가 직접 읽어 넘긴다
(도메인은 파일을 읽지 않는다 — ADR-007).
"""

import json
from pathlib import Path

import pytest

from app.domain.abilities import (
    INCOMING,
    STANDING,
    AbilityCatalog,
    AbilityEffectKind,
    AbilityScene,
    BattlerView,
    Combatant,
    EffectLayer,
    EventAction,
    Terrain,
    battle_form,
    is_grounded,
    resolve_attack,
    resolve_first_turn,
    resolve_switch_in,
    speed_effects,
)
from app.domain.damage import STAB_MULTIPLIER, Weather
from app.domain.exceptions import MoveIsNotDamaging, UnknownAbility, UnknownAbilityEffect
from app.domain.models import MoveCategory
from app.domain.movedex import MoveDex
from app.domain.nature import StatKey
from app.domain.typechart import PokemonType as T

DATA = Path(__file__).resolve().parents[3] / "data"


@pytest.fixture(scope="module")
def raw():
    with (DATA / "abilities.json").open(encoding="utf-8") as file:
        return json.load(file)


@pytest.fixture(scope="module")
def catalog(raw):
    return AbilityCatalog.from_mapping(raw["abilities"], raw["terrains"])


@pytest.fixture(scope="module")
def moves():
    with (DATA / "moves.json").open(encoding="utf-8") as file:
        return MoveDex.from_mapping(json.load(file)["moves"])


def fighter(ability, speed=100, *, mega=None, defense=100, special_defense=100):
    return Combatant(
        ability=ability,
        speed=speed,
        defense=defense,
        special_defense=special_defense,
        mega_ability=mega,
    )


def view(ability, *types, grounded=True):
    return BattlerView(ability=ability, types=types or (T.NORMAL,), grounded=grounded)


NEUTRAL_ABILITY = "pressure"  # NONE — 계산과 무관한 특성을 "특성 없음" 대신 쓴다


# ---------------------------------------------------------------------------
# 시드 데이터
# ---------------------------------------------------------------------------


class TestDataFile:
    def test_catalog_parses_every_entry(self, raw, catalog):
        assert set(catalog.ids()) == set(raw["abilities"])

    @pytest.mark.parametrize(
        ("key", "multiplier"),
        [
            ("toxicboost", 2.0),
            ("transistor", 1.3),
            ("aerilate", 1.2),
            ("adaptability", 2.0),
            ("technician", 1.5),
            ("toughclaws", 1.3),
            ("fairyaura", 1.33),
            ("hugepower", 2.0),
            ("multiscale", 0.5),
            ("auraguard", 0.5),
            ("solarpower", 1.5),
            ("blaze", 1.5),
            ("torrent", 1.5),
            ("overgrow", 1.5),
            ("swiftswim", 2.0),
        ],
    )
    def test_user_confirmed_values_are_frozen(self, catalog, key, multiplier):
        """사용자가 챔피언스 값으로 확인한 배율을 고정한다 (ADR-030, 2026-12-10).

        본가 값(독폭주 1.5, 스카이스킨 1.3)으로 되돌아가면 조용히 틀린다.
        """
        effect = catalog.require(key)
        assert effect.multiplier == multiplier
        assert effect.source == "user-confirmed"

    def test_terrain_boost_is_user_confirmed(self, catalog):
        for terrain in (Terrain.GRASSY, Terrain.PSYCHIC, Terrain.ELECTRIC):
            spec = catalog.terrain(terrain)
            assert spec is not None
            assert spec.multiplier == 1.3

    def test_scene_groups_follow_adr_030(self, catalog):
        """ADR-030 의 두 묶음 표를 시드가 그대로 따른다."""
        on_entry = {
            "intimidate",
            "drought",
            "sandstream",
            "snowwarning",
            "grassysurge",
            "psychicsurge",
            "electricsurge",
            "megasol",
        }
        later = {"blaze", "torrent", "overgrow", "toxicboost", "speedboost", "supremeoverlord"}
        for key in on_entry:
            assert catalog.require(key).scene is AbilityScene.ON_ENTRY, key
        for key in later:
            assert catalog.require(key).scene is AbilityScene.LATER, key

    def test_mold_breaker_scope(self, catalog):
        """틀깨기가 무시하는 범위 — 파동의방호 포함 (2026-12-10 사용자 확인)."""
        breakable = {key for key in catalog.ids() if catalog.require(key).breakable}
        assert breakable == {
            "levitate",
            "flashfire",
            "sapsipper",
            "lightningrod",
            "multiscale",
            "auraguard",
            "sturdy",
            "disguise",
            "unaware",
            "shellarmor",
        }

    def test_disguise_chip_is_one_eighth(self, catalog):
        """탈이 벗겨질 때 최대 HP 의 1/8 이 깎인다 (2026-12-10 사용자 확인)."""
        effect = catalog.require("disguise")
        assert effect.chip_denominator == 8
        assert effect.source == "user-confirmed"

    def test_toxic_boost_is_marked_commonly_active(self, catalog):
        """쟝고 독폭주 — 기본은 끄고 켠 줄을 강조한다 (ADR-030, 2026-12-10 a안)."""
        effect = catalog.require("toxicboost")
        assert effect.scene is AbilityScene.LATER
        assert effect.commonly_active


class TestParsing:
    """부정 테스트 — 시드가 깨졌을 때 효과 없음으로 넘어가지 않고 실패한다."""

    def test_unknown_kind_raises(self):
        with pytest.raises(UnknownAbilityEffect):
            AbilityCatalog.from_mapping({"x": {"kind": "NOPE"}}, {})

    def test_unknown_weather_raises(self):
        with pytest.raises(UnknownAbilityEffect):
            AbilityCatalog.from_mapping({"x": {"kind": "ENTRY_WEATHER", "weather": "fog"}}, {})

    def test_unknown_layer_raises(self):
        """부정 테스트 — ADR-034 로 없어진 옛 이름 damage 는 power / final 중 하나로 적어야 한다."""
        with pytest.raises(UnknownAbilityEffect):
            AbilityCatalog.from_mapping({"x": {"kind": "STAT_BOOST", "layer": "damage"}}, {})

    def test_unknown_ability_id_is_not_treated_as_no_effect(self, catalog):
        with pytest.raises(UnknownAbility):
            catalog.require("notanability")


# ---------------------------------------------------------------------------
# 첫 턴 — 위협
# ---------------------------------------------------------------------------


class TestIntimidate:
    """결정 테이블 — (위협을 받는 쪽의 특성) × (결과 랭크)."""

    @pytest.mark.parametrize(
        ("target_ability", "target_attack", "source_attack"),
        [
            (NEUTRAL_ABILITY, -1, 0),
            ("innerfocus", 0, 0),
            ("clearbody", 0, 0),
            ("mirrorarmor", 0, -1),
            ("defiant", 1, 0),  # −1 뒤 +2 → 최종 +1 (2026-12-10 사용자 확인)
            ("contrary", 1, 0),
        ],
    )
    def test_reactions(self, catalog, target_ability, target_attack, source_attack):
        (turn,) = resolve_first_turn(
            catalog, fighter("intimidate", 120), fighter(target_ability, 80)
        )
        assert turn.stage(1, StatKey.ATTACK) == target_attack
        assert turn.stage(0, StatKey.ATTACK) == source_attack

    def test_defiant_shows_both_steps(self, catalog):
        """오기는 −1 과 +2 가 각각 근거로 남는다. 합친 +1 만 보이면 설명이 안 된다."""
        (turn,) = resolve_first_turn(catalog, fighter("intimidate", 120), fighter("defiant", 80))
        deltas = [e.delta for e in turn.events if e.action is EventAction.STAT_CHANGE]
        assert deltas == [-1, 2]

    def test_mega_that_regains_intimidate_lowers_twice(self, catalog):
        """메가곤율거니 — 등장할 때 한 번, 메가진화하면서 한 번 더 (2026-12-10 사용자 확인)."""
        (turn,) = resolve_first_turn(
            catalog,
            fighter("intimidate", 80, mega="intimidate"),
            fighter(NEUTRAL_ABILITY, 120),
        )
        assert turn.stage(1, StatKey.ATTACK) == -2

    def test_mega_that_loses_intimidate_lowers_once(self, catalog):
        """메가보만다 — 위협으로 나와서 스카이스킨이 된다. 공격 시점 특성은 메가 특성이다."""
        (turn,) = resolve_first_turn(
            catalog,
            fighter("intimidate", 120, mega="aerilate"),
            fighter(NEUTRAL_ABILITY, 80),
        )
        assert turn.stage(1, StatKey.ATTACK) == -1
        assert turn.abilities == ("aerilate", NEUTRAL_ABILITY)

    def test_defiant_against_double_intimidate(self, catalog):
        """메타모픽 관계 — 위협 두 번이면 오기도 두 번 발동해 최종 +2 다."""
        (turn,) = resolve_first_turn(
            catalog,
            fighter("intimidate", 80, mega="intimidate"),
            fighter("defiant", 120),
        )
        assert turn.stage(1, StatKey.ATTACK) == 2

    def test_entry_effects_off_row(self, catalog):
        """ADR-030 의 '끈 줄' — 등장 특성은 없지만 메가진화는 일어난다."""
        (turn,) = resolve_first_turn(
            catalog,
            fighter("intimidate", 120, mega="aerilate"),
            fighter(NEUTRAL_ABILITY, 80),
            entry_effects=False,
        )
        assert turn.stage(1, StatKey.ATTACK) == 0
        assert turn.abilities[0] == "aerilate"


# ---------------------------------------------------------------------------
# 첫 턴 — 날씨·필드·다운로드
# ---------------------------------------------------------------------------


class TestWeather:
    """경계값 분석 — 스피드 차 1 의 양쪽과 동속."""

    def test_slower_side_weather_wins(self, catalog):
        (turn,) = resolve_first_turn(catalog, fighter("sandstream", 100), fighter("drought", 99))
        assert turn.weather is Weather.SUN

    def test_slower_side_weather_wins_reversed(self, catalog):
        (turn,) = resolve_first_turn(catalog, fighter("sandstream", 99), fighter("drought", 100))
        assert turn.weather is Weather.SAND

    def test_speed_tie_gives_both_weathers(self, catalog):
        """동속이면 두 날씨를 각각 줄로 보여준다 (2026-12-10 사용자 결정)."""
        turns = resolve_first_turn(catalog, fighter("sandstream", 100), fighter("drought", 100))
        assert {t.weather for t in turns} == {Weather.SAND, Weather.SUN}

    def test_speed_tie_without_conflict_is_one_row(self, catalog):
        turns = resolve_first_turn(catalog, fighter("sandstream", 100), fighter("pressure", 100))
        assert len(turns) == 1
        assert turns[0].weather is Weather.SAND

    def test_mega_weather_comes_after_entry_weather(self, catalog):
        """메가리자몽Y 의 가뭄은 메가진화 때 발동한다 — 느린 하마돈의 모래날림보다 뒤다."""
        (turn,) = resolve_first_turn(
            catalog,
            fighter("blaze", 120, mega="drought"),
            fighter("sandstream", 50),
        )
        assert turn.weather is Weather.SUN

    @pytest.mark.parametrize(
        ("charizard_speed", "tyranitar_speed", "expected"),
        [(120, 80, Weather.SAND), (80, 120, Weather.SUN)],
    )
    def test_both_mega_faster_evolves_first(
        self, catalog, charizard_speed, tyranitar_speed, expected
    ):
        """양쪽 다 메가진화하면 빠른 쪽이 먼저 한다 — 느린 쪽 날씨가 남는다.

        메가리자몽Y(가뭄)와 메가마기라스(모래날림). 둘 다 등장 특성에는 날씨가 없다.
        사용자 확인 (2026-12-10).
        """
        (turn,) = resolve_first_turn(
            catalog,
            fighter("blaze", charizard_speed, mega="drought"),
            fighter("pressure", tyranitar_speed, mega="sandstream"),
        )
        assert turn.weather is expected

    def test_terrain(self, catalog):
        (turn,) = resolve_first_turn(catalog, fighter("grassysurge", 85), fighter("pressure", 90))
        assert turn.terrain is Terrain.GRASSY


class TestSwitchIn:
    """상태 전이 테스트 — 교체 턴과 다음 턴을 따로 본다 (B-3, 2026-12-10 사용자 확인).

    교체 턴: 필드에 있던 쪽의 날씨는 남고 위협은 걸리지 않는다. 들어오는 쪽의 등장 특성이
    먼저 발동하고, 메가진화는 하지 못한다. 다음 턴: 메가진화하고 메가 특성이 발동한다.
    """

    def test_standing_intimidate_does_not_reach_incoming(self, catalog):
        switch, after = resolve_switch_in(catalog, fighter(NEUTRAL_ABILITY), fighter("intimidate"))
        assert switch.stage(INCOMING, StatKey.ATTACK) == 0
        assert after.stage(INCOMING, StatKey.ATTACK) == 0

    def test_incoming_intimidate_lands_before_the_hit(self, catalog):
        switch, after = resolve_switch_in(catalog, fighter("intimidate"), fighter(NEUTRAL_ABILITY))
        assert switch.stage(STANDING, StatKey.ATTACK) == -1
        assert after.stage(STANDING, StatKey.ATTACK) == -1  # 다음 턴에도 남는다

    def test_standing_weather_remains(self, catalog):
        """메가리자몽Y 가 깔아 둔 쾌청은 남는다. 그 특성은 메가 폼의 것이다."""
        switch, _ = resolve_switch_in(
            catalog, fighter(NEUTRAL_ABILITY), fighter("blaze", mega="drought")
        )
        assert switch.weather is Weather.SUN
        assert switch.abilities[STANDING] == "drought"

    def test_incoming_weather_overrides(self, catalog):
        switch, _ = resolve_switch_in(
            catalog, fighter("sandstream"), fighter("blaze", mega="drought")
        )
        assert switch.weather is Weather.SAND

    def test_incoming_mega_waits_for_next_turn(self, catalog):
        """교체 턴은 기본 폼 특성, 다음 턴 시작에 메가 특성이 발동해 날씨를 바꾼다."""
        switch, after = resolve_switch_in(
            catalog, fighter("blaze", mega="drought"), fighter("sandstream")
        )
        assert (switch.abilities[INCOMING], switch.weather) == ("blaze", Weather.SAND)
        assert (after.abilities[INCOMING], after.weather) == ("drought", Weather.SUN)
        assert any(e.action is EventAction.MEGA_EVOLVE and e.side == INCOMING for e in after.events)
        assert not any(e.action is EventAction.MEGA_EVOLVE for e in switch.events)


class TestDownload:
    """경계값 분석 — 상대 방어와 특방이 같으면 특공이 오른다(방어 < 특방일 때만 공격)."""

    @pytest.mark.parametrize(
        ("defense", "special_defense", "raised"),
        [(99, 100, StatKey.ATTACK), (100, 100, StatKey.SP_ATTACK), (101, 100, StatKey.SP_ATTACK)],
    )
    def test_compares_target_defenses(self, catalog, defense, special_defense, raised):
        target = fighter(NEUTRAL_ABILITY, 50, defense=defense, special_defense=special_defense)
        (turn,) = resolve_first_turn(catalog, fighter("download", 100), target)
        assert turn.stage(0, raised) == 1


# ---------------------------------------------------------------------------
# 공격 하나
# ---------------------------------------------------------------------------


class TestStab:
    def test_adaptability(self, catalog, moves):
        effects = resolve_attack(
            catalog, view("adaptability", T.WATER), view(NEUTRAL_ABILITY), moves.get("surf")
        )
        assert effects.stab == 2.0

    def test_adaptability_without_type_match(self, catalog, moves):
        effects = resolve_attack(
            catalog, view("adaptability", T.WATER), view(NEUTRAL_ABILITY), moves.get("thunderbolt")
        )
        assert effects.stab == 1.0

    def test_protean_on_entry(self, catalog, moves):
        effects = resolve_attack(
            catalog, view("protean", T.WATER), view(NEUTRAL_ABILITY), moves.get("thunderbolt")
        )
        assert effects.stab == STAB_MULTIPLIER
        assert "protean" in effects.applied

    def test_protean_off_row(self, catalog, moves):
        effects = resolve_attack(
            catalog,
            view("protean", T.WATER),
            view(NEUTRAL_ABILITY),
            moves.get("thunderbolt"),
            entry_effects=False,
        )
        assert effects.stab == 1.0


class TestAttackerAbilities:
    def test_aerilate_converts_normal_moves(self, catalog, moves):
        """스카이스킨 — 노말 기술이 비행 기술이 되고, 비행타입이면 자속까지 붙는다."""
        effects = resolve_attack(
            catalog,
            view("aerilate", T.DRAGON, T.FLYING),
            view(NEUTRAL_ABILITY),
            moves.get("doubleedge"),
        )
        assert effects.move.move_type is T.FLYING
        assert effects.ability == 1.2
        assert effects.stab == STAB_MULTIPLIER

    def test_aerilate_leaves_other_types(self, catalog, moves):
        effects = resolve_attack(
            catalog, view("aerilate", T.DRAGON), view(NEUTRAL_ABILITY), moves.get("earthquake")
        )
        assert effects.move.move_type is T.GROUND
        assert effects.ability == 1.0

    @pytest.mark.parametrize(("power", "expected"), [(60, 1.5), (61, 1.0)])
    def test_technician_boundary(self, catalog, moves, power, expected):
        """경계값 분석 — 위력 60 이하만."""
        effects = resolve_attack(
            catalog,
            view("technician", T.BUG),
            view(NEUTRAL_ABILITY),
            moves.get("bulletpunch"),
            power=power,
        )
        assert effects.ability == expected

    @pytest.mark.parametrize(("move", "expected"), [("closecombat", 1.3), ("earthquake", 1.0)])
    def test_tough_claws_contact_only(self, catalog, moves, move, expected):
        effects = resolve_attack(
            catalog, view("toughclaws", T.STEEL), view(NEUTRAL_ABILITY), moves.get(move)
        )
        assert effects.ability == expected

    def test_transistor_is_stat_layer(self, catalog, moves):
        """트랜지스터는 실수치 단계 — 데미지 배율 칸이 아니라 공격 실수치 배율로 나온다."""
        effects = resolve_attack(
            catalog, view("transistor", T.ELECTRIC), view(NEUTRAL_ABILITY), moves.get("thunderbolt")
        )
        assert catalog.require("transistor").layer is EffectLayer.STAT
        assert effects.attack_multiplier == 1.3
        assert effects.ability == 1.0

    @pytest.mark.parametrize(("move", "expected"), [("closecombat", 2.0), ("thunderbolt", 1.0)])
    def test_huge_power_attack_only(self, catalog, moves, move, expected):
        effects = resolve_attack(
            catalog, view("hugepower", T.STEEL), view(NEUTRAL_ABILITY), moves.get(move)
        )
        assert effects.attack_multiplier == expected

    def test_fairy_aura_from_either_side(self, catalog, moves):
        """페어리오라는 필드 전체 — 상대가 가진 오라도 내 페어리 기술에 걸린다."""
        mine = resolve_attack(
            catalog, view("fairyaura", T.FAIRY), view(NEUTRAL_ABILITY), moves.get("moonblast")
        )
        theirs = resolve_attack(
            catalog, view(NEUTRAL_ABILITY, T.FAIRY), view("fairyaura"), moves.get("moonblast")
        )
        assert mine.ability == theirs.ability == 1.33

    def test_solar_power_needs_sun(self, catalog, moves):
        sunny = resolve_attack(
            catalog,
            view("solarpower", T.FIRE),
            view(NEUTRAL_ABILITY),
            moves.get("flamethrower"),
            weather=Weather.SUN,
        )
        clear = resolve_attack(
            catalog, view("solarpower", T.FIRE), view(NEUTRAL_ABILITY), moves.get("flamethrower")
        )
        assert (sunny.attack_multiplier, clear.attack_multiplier) == (1.5, 1.0)

    def test_mega_sol_uses_sun_for_its_own_moves(self, catalog, moves):
        effects = resolve_attack(
            catalog,
            view("megasol", T.GRASS),
            view(NEUTRAL_ABILITY),
            moves.get("energyball"),
            weather=Weather.RAIN,
        )
        assert effects.weather is Weather.SUN


class TestLaterAbilities:
    """상태 전이 — LATER 묶음은 기본 꺼짐, active_later 로 켠 줄을 만든다 (ADR-030)."""

    def test_toxic_boost_off_by_default(self, catalog, moves):
        effects = resolve_attack(
            catalog, view("toxicboost", T.NORMAL), view(NEUTRAL_ABILITY), moves.get("facade")
        )
        assert effects.ability == 1.0

    def test_toxic_boost_on(self, catalog, moves):
        effects = resolve_attack(
            catalog,
            view("toxicboost", T.NORMAL),
            view(NEUTRAL_ABILITY),
            moves.get("facade"),
            active_later=frozenset({"toxicboost"}),
        )
        assert effects.ability == 2.0

    def test_toxic_boost_physical_only(self, catalog, moves):
        effects = resolve_attack(
            catalog,
            view("toxicboost", T.NORMAL),
            view(NEUTRAL_ABILITY),
            moves.get("hypervoice"),
            active_later=frozenset({"toxicboost"}),
        )
        assert effects.ability == 1.0

    def test_blaze_on(self, catalog, moves):
        off = resolve_attack(
            catalog, view("blaze", T.FIRE), view(NEUTRAL_ABILITY), moves.get("flamethrower")
        )
        on = resolve_attack(
            catalog,
            view("blaze", T.FIRE),
            view(NEUTRAL_ABILITY),
            moves.get("flamethrower"),
            active_later=frozenset({"blaze"}),
        )
        assert (off.attack_multiplier, on.attack_multiplier) == (1.0, 1.5)


class TestDefenderAbilities:
    def test_levitate_immunity(self, catalog, moves):
        effects = resolve_attack(
            catalog, view(NEUTRAL_ABILITY, T.GROUND), view("levitate"), moves.get("earthquake")
        )
        assert effects.is_immune

    def test_mold_breaker_ignores_levitate(self, catalog, moves):
        effects = resolve_attack(
            catalog, view("moldbreaker", T.WATER), view("levitate"), moves.get("earthquake")
        )
        assert not effects.is_immune
        assert "moldbreaker" in effects.applied

    @pytest.mark.parametrize(("first_hit", "expected"), [(True, 0.5), (False, 1.0)])
    def test_multiscale_first_hit_only(self, catalog, moves, first_hit, expected):
        effects = resolve_attack(
            catalog,
            view(NEUTRAL_ABILITY, T.ICE),
            view("multiscale", T.DRAGON, T.FLYING),
            moves.get("iciclecrash"),
            first_hit=first_hit,
        )
        assert effects.ability == expected

    @pytest.mark.parametrize(("move", "expected"), [("closecombat", 0.5), ("thunderbolt", 1.0)])
    def test_aura_guard_contact_only(self, catalog, moves, move, expected):
        effects = resolve_attack(
            catalog, view(NEUTRAL_ABILITY), view("auraguard", T.FIGHTING), moves.get(move)
        )
        assert effects.ability == expected

    def test_mold_breaker_ignores_aura_guard(self, catalog, moves):
        """2026-12-10 사용자 확인 — 파동의방호도 틀깨기에 무시된다."""
        effects = resolve_attack(
            catalog, view("moldbreaker"), view("auraguard", T.FIGHTING), moves.get("closecombat")
        )
        assert effects.ability == 1.0

    def test_sturdy_and_disguise_are_flags_not_multipliers(self, catalog, moves):
        sturdy = resolve_attack(
            catalog, view(NEUTRAL_ABILITY), view("sturdy"), moves.get("closecombat")
        )
        disguise = resolve_attack(
            catalog, view(NEUTRAL_ABILITY), view("disguise"), moves.get("closecombat")
        )
        assert sturdy.ko_guard and sturdy.ability == 1.0
        assert disguise.first_hit_block and disguise.ability == 1.0

    def test_unaware_both_directions(self, catalog, moves):
        defending = resolve_attack(
            catalog, view(NEUTRAL_ABILITY), view("unaware"), moves.get("closecombat")
        )
        attacking = resolve_attack(
            catalog, view("unaware"), view(NEUTRAL_ABILITY), moves.get("closecombat")
        )
        assert defending.ignore_attacker_ranks and not defending.ignore_defender_ranks
        assert attacking.ignore_defender_ranks and not attacking.ignore_attacker_ranks

    def test_shell_armor_blocks_crit(self, catalog, moves):
        effects = resolve_attack(
            catalog, view(NEUTRAL_ABILITY), view("shellarmor"), moves.get("closecombat")
        )
        assert effects.critical_blocked

    def test_unmodeled_abilities_are_reported(self, catalog, moves):
        """UNMODELED 는 조용히 1배가 되지 않고, 호출자가 가정에 실을 수 있게 드러난다."""
        effects = resolve_attack(
            catalog, view("reckless"), view("stamina"), moves.get("doubleedge")
        )
        assert set(effects.unmodeled) == {"reckless", "stamina"}


class TestWeatherDefense:
    """결정 테이블 — (날씨) × (방어 측 타입) × (기술 분류). 챔피언스에도 있다 (2026-12-10)."""

    @pytest.mark.parametrize(
        ("weather", "types", "move", "expected"),
        [
            (Weather.SAND, (T.ROCK,), "surf", 1.5),
            (Weather.SAND, (T.ROCK,), "closecombat", 1.0),
            (Weather.SAND, (T.STEEL,), "surf", 1.0),
            (Weather.SNOW, (T.ICE,), "closecombat", 1.5),
            (Weather.SNOW, (T.ICE,), "surf", 1.0),
            (Weather.CLEAR, (T.ROCK,), "surf", 1.0),
        ],
    )
    def test_defense_multiplier(self, catalog, moves, weather, types, move, expected):
        effects = resolve_attack(
            catalog,
            view(NEUTRAL_ABILITY),
            view(NEUTRAL_ABILITY, *types),
            moves.get(move),
            weather=weather,
        )
        assert effects.defense_multiplier == expected


class TestTerrain:
    def test_grounded_attacker_gets_boost(self, catalog, moves):
        effects = resolve_attack(
            catalog,
            view(NEUTRAL_ABILITY, T.GRASS),
            view(NEUTRAL_ABILITY),
            moves.get("energyball"),
            terrain=Terrain.GRASSY,
        )
        assert effects.field == 1.3

    def test_airborne_attacker_gets_no_boost(self, catalog, moves):
        effects = resolve_attack(
            catalog,
            view(NEUTRAL_ABILITY, T.GRASS, grounded=False),
            view(NEUTRAL_ABILITY),
            moves.get("energyball"),
            terrain=Terrain.GRASSY,
        )
        assert effects.field == 1.0

    def test_grassy_halves_earthquake_on_grounded_target(self, catalog, moves):
        effects = resolve_attack(
            catalog,
            view(NEUTRAL_ABILITY, T.GROUND),
            view(NEUTRAL_ABILITY),
            moves.get("earthquake"),
            terrain=Terrain.GRASSY,
        )
        assert effects.field == 0.5


class TestGrounded:
    """동등 분할 — 비행타입 / 부유 / 풍선 / 그 외."""

    @pytest.mark.parametrize(
        ("ability", "types", "balloon", "expected"),
        [
            (NEUTRAL_ABILITY, (T.FLYING,), False, False),
            ("levitate", (T.PSYCHIC,), False, False),
            (NEUTRAL_ABILITY, (T.STEEL,), True, False),
            (NEUTRAL_ABILITY, (T.STEEL,), False, True),
        ],
    )
    def test_is_grounded(self, catalog, ability, types, balloon, expected):
        assert is_grounded(catalog, ability, types, floating_item=balloon) is expected


class TestSpeed:
    def test_swift_swim_in_rain(self, catalog):
        assert speed_effects(catalog, "swiftswim", weather=Weather.RAIN).multiplier == 2.0
        assert speed_effects(catalog, "swiftswim").multiplier == 1.0

    def test_unburden_is_later(self, catalog):
        assert speed_effects(catalog, "unburden").multiplier == 1.0
        on = speed_effects(catalog, "unburden", active_later=frozenset({"unburden"}))
        assert on.multiplier == 2.0

    def test_speed_boost_is_a_rank(self, catalog):
        assert speed_effects(catalog, "speedboost").rank_delta == 0
        on = speed_effects(catalog, "speedboost", active_later=frozenset({"speedboost"}))
        assert (on.multiplier, on.rank_delta) == (1.0, 1)


class TestStanceChange:
    """킬가르도 — 공격은 블레이드폼, 맞을 때는 실드폼이 기본 (2026-12-10)."""

    def test_forms(self, catalog):
        assert battle_form(catalog, "stancechange", attacking=True) == "aegislashblade"
        assert battle_form(catalog, "stancechange", attacking=False) == "aegislash"

    def test_other_abilities_have_no_form(self, catalog):
        assert battle_form(catalog, "intimidate", attacking=True) is None


def test_status_move_category_is_rejected(catalog, moves):
    """변화 기술은 공격이 아니다 — MoveEntry 의 규칙을 그대로 따른다."""
    status = next(moves.get(i) for i in moves.ids() if moves.get(i).category is MoveCategory.STATUS)
    with pytest.raises(MoveIsNotDamaging):
        resolve_attack(catalog, view(NEUTRAL_ABILITY), view(NEUTRAL_ABILITY), status)


def test_every_kind_is_used_or_reserved(catalog):
    """시드가 쓰지 않는 효과 종류가 생기면 죽은 코드다 — 분류와 시드가 함께 움직인다."""
    used = {catalog.require(key).kind for key in catalog.ids()}
    assert used == set(AbilityEffectKind)
