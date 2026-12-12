"""데미지 계산 테스트.

보정 체인은 ADR-034 의 본가식이다 (ADR-003 A안을 대체) — 단계마다 정수로 만든다.
A안과 갈리는 경계 케이스를 테스트로 고정해, 누군가 체인을 바꾸면 즉시 깨지게 한다.
스마트누오와의 16 roll 대조는 test_golden_damage.py 에 있다.
"""

import json
from pathlib import Path

import pytest

from app.domain.damage import (
    Boost,
    DamageResult,
    Modifiers,
    Stage,
    Weather,
    base_damage,
    calculate,
    chain,
    chain_value,
    modify,
    weather_defense_multiplier,
)
from app.domain.models import Attacker, Defender, MoveCategory, MoveSpec
from app.domain.typechart import PokemonType, TypeChart

TYPECHART_PATH = Path(__file__).resolve().parents[3] / "data" / "typechart.json"


@pytest.fixture(scope="module")
def chart():
    with TYPECHART_PATH.open(encoding="utf-8") as file:
        return TypeChart.from_mapping(json.load(file)["chart"])


def move(power=100, move_type=PokemonType.NORMAL, category=MoveCategory.PHYSICAL):
    return MoveSpec(power=power, move_type=move_type, category=category)


def attacker(attack=100, types=(PokemonType.NORMAL,), is_burned=False):
    return Attacker(
        attack_stat=attack, special_attack_stat=attack, types=types, is_burned=is_burned
    )


def defender(defense=100, hp=200, types=(PokemonType.NORMAL,)):
    return Defender(defense_stat=defense, special_defense_stat=defense, hp_stat=hp, types=types)


class TestBaseDamage:
    """기초 = floor(22 × 위력 × 공격 / 방어), floor(기초 / 50) + 2"""

    def test_formula(self):
        # floor(22 * 100 * 100 / 100) = 2200 -> floor(2200/50) + 2 = 44 + 2 = 46
        assert base_damage(power=100, attack=100, defense=100) == 46

    @pytest.mark.parametrize(
        ("power", "attack", "defense", "expected"),
        [
            (100, 100, 100, 46),
            (100, 200, 100, 90),  # floor(22*100*200/100)=4400 -> 88+2
            (60, 150, 120, 35),  # floor(22*60*150/120)=1650 -> 33+2
            (1, 1, 255, 2),  # 최소. +2 때문에 2 밑으로 내려가지 않는다
        ],
    )
    def test_cases(self, power, attack, defense, expected):
        assert base_damage(power=power, attack=attack, defense=defense) == expected

    def test_floor_is_applied_twice(self):
        """나누기마다 내림한다. 한 번에 계산하면 값이 어긋난다."""
        # 22*55*101/99 = 1246.06... -> floor 1246 -> floor(1246/50)=24 -> 26
        assert base_damage(power=55, attack=101, defense=99) == 26

    def test_zero_defense_is_rejected(self):
        with pytest.raises(ValueError):
            base_damage(power=100, attack=100, defense=0)

    def test_zero_attack_is_rejected(self):
        with pytest.raises(ValueError):
            base_damage(power=100, attack=0, defense=100)

    def test_negative_power_is_rejected(self):
        with pytest.raises(ValueError):
            base_damage(power=-1, attack=100, defense=100)


class TestModifierChainIsMainline:
    """ADR-034 본가식 고정. 보정을 한 번에 곱하는 방식(옛 A안)으로 돌아가면 깨져야 한다."""

    def test_boundary_case_from_adr(self):
        """CLAUDE.md 5-2 의 예시: 기초 100, 난수 0.85, 자속 1.5, 약점 2배.

        본가식: floor(100×0.85)=85 -> 85×1.5=127.5 -> 127 -> ×2 = 254
        A안:   floor(100 × 3.0 × 0.85) = 255
        """
        mods = Modifiers(stab=1.5, type_effectiveness=2.0)
        rolls = mods.apply(100)
        assert rolls[0] == 254, "최소 roll 이 255 면 한 번에 곱하는 A안으로 돌아간 것이다"

    def test_random_comes_before_stab(self):
        """난수가 자속보다 먼저다. 순서에 따라 값이 갈리는 기초 47 로 고정한다.

        난수 먼저: floor(47×0.85)=39 → 58.5 → 58 / 자속 먼저: 70.5 → 70 → floor(70×0.85)=59
        """
        assert Modifiers(stab=1.5).apply(47)[0] == 58

    def test_crit_floors_before_random(self):
        """급소는 난수 앞에서 내린다: 45 × 1.5 = 67.5 → 67 → floor(67×0.85)=56."""
        assert Modifiers(crit=1.5).apply(45)[0] == 56

    def test_weather_rounds_half_down(self):
        """날씨는 반올림하되 .5 는 내린다: 45 × 1.5 = 67.5 → 67, 45 × 0.5 = 22.5 → 22."""
        assert Modifiers(weather=1.5).apply(45)[-1] == 67
        assert Modifiers(weather=0.5).apply(45)[-1] == 22

    def test_resist_halves_with_floor(self):
        """반감은 내림이다: 85 → 42 (0.5), 85 → 21 (0.25 = 두 번 반감)."""
        assert Modifiers(type_effectiveness=0.5).apply(100)[0] == 42
        assert Modifiers(type_effectiveness=0.25).apply(100)[0] == 21

    def test_stab_resist_burn_floor_in_one_roll(self):
        """자속·반감·화상이 한 roll 안에서 차례로 내림된다.

        2026-12-13 배율 변환을 roll 반복 밖으로 뺐다. 바꾸기 전 코드에서도 통과하는 백투백 단정이다.

        최소: 85 → ×1.5=127.5→127 → ×0.25=31 → ×0.5=15.5→15
        최대: 100 → 150 → 37 → 18.5→18
        """
        rolls = Modifiers(stab=1.5, type_effectiveness=0.25, burn=True).apply(100)
        assert (rolls[0], rolls[-1]) == (15, 18)

    def test_power_stage_rounds_power(self):
        """위력 단계: 위력 60 × 1.5 = 90, 위력 50 × 1.3(5325) = 65.003 → 65."""
        technician = Boost.of(Stage.POWER, 1.5)
        assert Modifiers(ability=(technician,)).power(60) == 90
        assert Modifiers(field=1.3).power(50) == 65

    def test_power_stage_is_not_final_stage(self):
        """차등 단정 — 같은 1.5 라도 위력에 걸리면 기초 계산을 거쳐 값이 달라진다."""
        power_side = Modifiers(ability=(Boost.of(Stage.POWER, 1.5),))
        final_side = Modifiers(ability=(Boost.of(Stage.FINAL, 1.5),))
        assert power_side.power(55) == 82  # 82.5 → 82
        assert final_side.power(55) == 55


class TestChainArithmetic:
    """본가 4096 표기 산술 (ADR-034). 경계값 분석 — .5 경계와 근사값."""

    @pytest.mark.parametrize(
        ("multiplier", "expected"),
        [(1.0, 4096), (1.5, 6144), (0.5, 2048), (1.2, 4915), (1.3, 5325), (1.33, 5448), (0.0, 0)],
    )
    def test_chain_value(self, multiplier, expected):
        assert chain_value(multiplier) == expected

    def test_negative_multiplier_is_rejected(self):
        with pytest.raises(ValueError):
            chain_value(-0.5)

    @pytest.mark.parametrize(
        ("value", "chained", "expected"),
        [(101, 6144, 151), (103, 6144, 154), (156, 5324, 203), (100, 4096, 100)],
    )
    def test_modify_rounds_half_down(self, value, chained, expected):
        """101×1.5=151.5 → 151 (정확히 .5 는 내림), 103×1.5=154.5 → 154, 156×1.2998=202.77 → 203."""
        assert modify(value, chained) == expected

    def test_chain_combines_with_rounding(self):
        """1.5 와 2.0 은 정확히 3.0(12288), 빈 체인은 1배다."""
        assert chain([6144, 8192]) == 12288
        assert chain([]) == 4096

    def test_sixteen_rolls(self):
        rolls = Modifiers().apply(100)
        assert len(rolls) == 16
        assert rolls[0] == 85  # floor(100 * 0.85)
        assert rolls[-1] == 100  # floor(100 * 1.00)

    def test_rolls_are_non_decreasing(self):
        rolls = Modifiers(stab=1.5, type_effectiveness=2.0).apply(123)
        assert list(rolls) == sorted(rolls)

    def test_zero_multiplier_zeroes_every_roll(self):
        rolls = Modifiers(type_effectiveness=0.0).apply(100)
        assert set(rolls) == {0}


class TestMinimumDamageIsOne:
    """데미지가 0으로 떨어지면 1로 올린다 (본가와 동일, 2026-11-05 개발자 확인).

    단 **무효(타입 상성 0배)일 때는 0을 유지한다.** 맞지 않는 것과
    아주 조금 맞는 것은 다르다.
    """

    def test_floor_to_zero_becomes_one(self):
        # 기초 2 x 0.25(2타입 저항) x 0.85 = 0.425 -> floor 0 -> 1 로 올림
        rolls = Modifiers(type_effectiveness=0.25).apply(2)
        assert rolls[0] == 1
        assert min(rolls) >= 1

    def test_immunity_stays_zero(self):
        rolls = Modifiers(type_effectiveness=0.0).apply(100)
        assert set(rolls) == {0}

    def test_zero_from_non_type_modifier_still_becomes_one(self):
        """상성이 아닌 보정이 0이어도, 무효가 아니므로 1로 올린다."""
        rolls = Modifiers(screen=0.0).apply(100)
        assert set(rolls) == {1}

    def test_normal_damage_is_unaffected(self):
        rolls = Modifiers().apply(100)
        assert rolls[0] == 85

    def test_minimum_one_through_calculate(self, chart):
        """약한 공격이 2타입 저항을 맞아도 0이 아니라 1 이상."""
        result = calculate(
            chart,
            attacker(attack=1, types=(PokemonType.GRASS,)),
            defender(defense=255, hp=200, types=(PokemonType.FIRE, PokemonType.FLYING)),
            move(power=1, move_type=PokemonType.GRASS),
        )
        assert min(result.rolls) >= 1

    def test_immune_through_calculate_is_zero(self, chart):
        result = calculate(
            chart,
            attacker(),
            defender(types=(PokemonType.GHOST,)),
            move(move_type=PokemonType.NORMAL),
        )
        assert result.rolls == (0,) * 16


class TestExplicitImmunity:
    """타입 외의 무효 — 풍선·부유 같은 도구·특성 (ADR-007).

    item=0.0 으로 표현하면 최소 데미지 1 규칙에 걸려 1이 나간다.
    풍선을 든 상대에게 지진이 1 데미지를 넣으면 안 된다.
    """

    def test_immune_flag_zeroes_damage(self, chart):
        result = calculate(
            chart,
            attacker(types=(PokemonType.GROUND,)),
            defender(types=(PokemonType.ELECTRIC,)),
            move(move_type=PokemonType.GROUND),
            is_immune=True,
        )
        assert result.rolls == (0,) * 16
        assert result.ko_summary == "효과 없음"
        assert result.ohko_chance == 0.0

    def test_zero_item_multiplier_would_not_be_enough(self, chart):
        """왜 별도 플래그가 필요한지 — 0배 도구 보정은 1을 돌려준다."""
        result = calculate(
            chart,
            attacker(types=(PokemonType.GROUND,)),
            defender(types=(PokemonType.ELECTRIC,)),
            move(move_type=PokemonType.GROUND),
            item=(Boost(Stage.FINAL, 0, 0.0),),
        )
        assert set(result.rolls) == {1}

    def test_modifiers_are_still_reported_when_immune(self, chart):
        result = calculate(chart, attacker(), defender(), move(), is_immune=True)
        assert len(result.applied_modifiers) == 9

    def test_not_immune_by_default(self, chart):
        result = calculate(chart, attacker(), defender(), move())
        assert result.rolls[0] > 0


class TestAppliedModifiersExposesEverything:
    """①번 결정 B안 — 1배인 보정도 전부 노출한다.

    "해당 없음"과 "계산을 빠뜨림"을 구분할 수 있어야 한다.
    """

    def test_all_slots_present_even_when_neutral(self, chart):
        result = calculate(
            chart,
            attacker(),
            defender(),
            move(),
        )
        assert set(result.applied_modifiers) == {
            "stab",
            "type_effectiveness",
            "weather",
            "crit",
            "burn",
            "screen",
            "field",
            "ability",
            "item",
        }

    def test_neutral_values_are_one(self, chart):
        result = calculate(chart, attacker(), defender(), move())
        assert result.applied_modifiers["weather"] == 1.0
        assert result.applied_modifiers["crit"] == 1.0
        assert result.applied_modifiers["item"] == 1.0

    def test_caller_supplied_values_are_reported(self, chart):
        result = calculate(
            chart,
            attacker(),
            defender(),
            move(),
            screen=0.5,
            item=(Boost.of(Stage.FINAL, 1.3, 5324),),
        )
        assert result.applied_modifiers["screen"] == 0.5
        # 계산은 5324/4096 이지만 설명에는 표기값 1.3 을 싣는다.
        assert result.applied_modifiers["item"] == 1.3


class TestStab:
    def test_stab_applies_when_types_match(self, chart):
        with_stab = calculate(
            chart, attacker(types=(PokemonType.FIRE,)), defender(), move(move_type=PokemonType.FIRE)
        )
        assert with_stab.applied_modifiers["stab"] == 1.5

    def test_no_stab_when_types_differ(self, chart):
        result = calculate(
            chart,
            attacker(types=(PokemonType.WATER,)),
            defender(),
            move(move_type=PokemonType.FIRE),
        )
        assert result.applied_modifiers["stab"] == 1.0

    def test_stab_on_second_type(self, chart):
        result = calculate(
            chart,
            attacker(types=(PokemonType.WATER, PokemonType.FIRE)),
            defender(),
            move(move_type=PokemonType.FIRE),
        )
        assert result.applied_modifiers["stab"] == 1.5


class TestStabOverride:
    """특성이 자속을 바꾸는 경우 (ADR-030). 기초 46 — 최소·최대 roll 을 둘 다 고정한다."""

    def test_adaptability_two(self, chart):
        result = calculate(
            chart,
            attacker(types=(PokemonType.FIRE,)),
            defender(hp=500),
            move(move_type=PokemonType.FIRE),
            stab=2.0,
        )
        assert result.applied_modifiers["stab"] == 2.0
        assert (result.rolls[0], result.rolls[-1]) == (78, 92)

    def test_default_is_type_based(self, chart):
        result = calculate(
            chart,
            attacker(types=(PokemonType.FIRE,)),
            defender(hp=500),
            move(move_type=PokemonType.FIRE),
        )
        assert (result.rolls[0], result.rolls[-1]) == (58, 69)

    def test_override_grants_stab_without_type_match(self, chart):
        """메타모픽 관계 — 변환자재로 받은 자속은 타입이 맞아서 받은 자속과 결과가 같다."""
        granted = calculate(
            chart,
            attacker(types=(PokemonType.WATER,)),
            defender(hp=500),
            move(move_type=PokemonType.FIRE),
            stab=1.5,
        )
        natural = calculate(
            chart,
            attacker(types=(PokemonType.FIRE,)),
            defender(hp=500),
            move(move_type=PokemonType.FIRE),
        )
        assert granted.rolls == natural.rolls


class TestWeatherDefenseMultiplier:
    """결정 테이블 — 모래바람 바위 특방 / 설경 얼음 방어 (챔피언스에도 있음, 2026-12-10)."""

    @pytest.mark.parametrize(
        ("weather", "types", "category", "expected"),
        [
            (Weather.SAND, (PokemonType.ROCK,), MoveCategory.SPECIAL, 1.5),
            (Weather.SAND, (PokemonType.ROCK,), MoveCategory.PHYSICAL, 1.0),
            (Weather.SAND, (PokemonType.GROUND,), MoveCategory.SPECIAL, 1.0),
            (Weather.SNOW, (PokemonType.ICE,), MoveCategory.PHYSICAL, 1.5),
            (Weather.SNOW, (PokemonType.ICE,), MoveCategory.SPECIAL, 1.0),
            (Weather.SUN, (PokemonType.ROCK,), MoveCategory.SPECIAL, 1.0),
        ],
    )
    def test_table(self, weather, types, category, expected):
        assert weather_defense_multiplier(weather, types, category) == expected


class TestTypeEffectiveness:
    def test_super_effective(self, chart):
        result = calculate(
            chart,
            attacker(),
            defender(types=(PokemonType.FIRE,)),
            move(move_type=PokemonType.WATER),
        )
        assert result.applied_modifiers["type_effectiveness"] == 2.0

    def test_quad_effective(self, chart):
        result = calculate(
            chart,
            attacker(),
            defender(types=(PokemonType.FIRE, PokemonType.FLYING)),
            move(move_type=PokemonType.ROCK),
        )
        assert result.applied_modifiers["type_effectiveness"] == 4.0

    def test_immunity_produces_zero_damage(self, chart):
        result = calculate(
            chart,
            attacker(),
            defender(types=(PokemonType.GHOST,)),
            move(move_type=PokemonType.NORMAL),
        )
        assert result.rolls == (0,) * 16
        assert result.ohko_chance == 0.0
        assert result.ko_summary == "효과 없음"


class TestWeather:
    @pytest.mark.parametrize(
        ("weather", "move_type", "expected"),
        [
            (Weather.SUN, PokemonType.FIRE, 1.5),
            (Weather.SUN, PokemonType.WATER, 0.5),
            (Weather.RAIN, PokemonType.WATER, 1.5),
            (Weather.RAIN, PokemonType.FIRE, 0.5),
            (Weather.SUN, PokemonType.GRASS, 1.0),
            (Weather.CLEAR, PokemonType.FIRE, 1.0),
            # 모래바람·설경은 데미지 배율이 아니라 스탯 단계에 작용한다 (미구현)
            (Weather.SAND, PokemonType.ROCK, 1.0),
            (Weather.SNOW, PokemonType.ICE, 1.0),
        ],
    )
    def test_weather_multiplier(self, chart, weather, move_type, expected):
        result = calculate(
            chart, attacker(), defender(), move(move_type=move_type), weather=weather
        )
        assert result.applied_modifiers["weather"] == expected


class TestCrit:
    def test_crit_is_one_point_five(self, chart):
        result = calculate(chart, attacker(), defender(), move(), is_critical=True)
        assert result.applied_modifiers["crit"] == 1.5

    def test_crit_increases_damage(self, chart):
        normal = calculate(chart, attacker(), defender(), move())
        crit = calculate(chart, attacker(), defender(), move(), is_critical=True)
        assert crit.rolls[0] > normal.rolls[0]


class TestBurnIsDamageStage:
    """화상은 상성 다음에 데미지를 반감한다 (ADR-034 본가식, 옛 실수치 반감을 대체).

    차등 단정 — 공격 실수치를 반으로 하는 방식과 값이 다르다.
    공격 100 / 방어 100 / 위력 100 / 자속: 기초 46 → 최저 39 → 58 → 화상 29, 최고 69 → 34.
    공격 50 으로 계산하면 기초 24 → 30~36 이 나온다.
    """

    def test_burn_halves_physical_damage(self, chart):
        burned = calculate(chart, attacker(attack=100, is_burned=True), defender(), move())
        assert (burned.rolls[0], burned.rolls[-1]) == (29, 34)

    def test_burn_is_not_half_attack(self, chart):
        burned = calculate(chart, attacker(attack=100, is_burned=True), defender(), move())
        half_attack = calculate(chart, attacker(attack=50), defender(), move())
        assert (half_attack.rolls[0], half_attack.rolls[-1]) == (30, 36)
        assert burned.rolls != half_attack.rolls

    def test_burn_does_not_affect_special_moves(self, chart):
        special = move(category=MoveCategory.SPECIAL)
        healthy = calculate(chart, attacker(attack=100), defender(), special)
        burned = calculate(chart, attacker(attack=100, is_burned=True), defender(), special)
        assert burned.rolls == healthy.rolls

    def test_burn_is_reported(self, chart):
        """데미지 배율이 됐으므로 보정 목록에 싣는다. 특수 기술이면 1배다."""
        result = calculate(chart, attacker(is_burned=True), defender(), move())
        assert result.applied_modifiers["burn"] == 0.5
        special = calculate(
            chart, attacker(is_burned=True), defender(), move(category=MoveCategory.SPECIAL)
        )
        assert special.applied_modifiers["burn"] == 1.0


class TestPhysicalSpecialSplit:
    def test_special_move_uses_special_stats(self, chart):
        atk = Attacker(attack_stat=50, special_attack_stat=150, types=(PokemonType.NORMAL,))
        dfn = Defender(
            defense_stat=200, special_defense_stat=100, hp_stat=200, types=(PokemonType.NORMAL,)
        )
        physical = calculate(chart, atk, dfn, move(category=MoveCategory.PHYSICAL))
        special = calculate(chart, atk, dfn, move(category=MoveCategory.SPECIAL))
        assert special.rolls[0] > physical.rolls[0]

    def test_status_move_deals_no_damage(self, chart):
        result = calculate(chart, attacker(), defender(), move(category=MoveCategory.STATUS))
        assert result.rolls == (0,) * 16
        assert result.ko_summary == "변화 기술"


class TestKoJudgement:
    """16 roll 중 상대 HP 이상인 개수로 판정한다."""

    def test_guaranteed_ohko(self, chart):
        result = calculate(chart, attacker(attack=255), defender(defense=50, hp=40), move())
        assert result.ohko_chance == 1.0
        assert result.hits_to_ko_min == 1
        assert result.hits_to_ko_max == 1
        assert result.ko_summary == "확정 1타"

    def test_chance_ohko_reports_probability(self, chart):
        result = calculate(chart, attacker(), defender(), move())
        rolls = result.rolls
        hp = next(
            h for h in range(rolls[0] + 1, rolls[-1] + 1) if 0 < sum(r >= h for r in rolls) < 16
        )
        result = calculate(chart, attacker(), defender(hp=hp), move())
        count = sum(r >= hp for r in result.rolls)
        assert result.ohko_chance == pytest.approx(count / 16)
        assert "난수 1타" in result.ko_summary
        assert result.hits_to_ko_min == 1
        assert result.hits_to_ko_max == 2

    def test_guaranteed_two_hit(self, chart):
        result = calculate(chart, attacker(attack=100), defender(defense=100, hp=80), move())
        assert result.ohko_chance == 0.0
        assert result.hits_to_ko_min == 2
        assert result.hits_to_ko_max == 2
        assert result.ko_summary == "확정 2타"

    def test_ohko_chance_is_zero_when_no_roll_reaches_hp(self, chart):
        result = calculate(chart, attacker(), defender(hp=9999), move())
        assert result.ohko_chance == 0.0


class TestPercentages:
    def test_percent_uses_defender_hp(self, chart):
        result = calculate(chart, attacker(), defender(hp=200), move())
        assert result.min_percent == pytest.approx(result.rolls[0] / 200 * 100)
        assert result.max_percent == pytest.approx(result.rolls[-1] / 200 * 100)

    def test_min_is_not_greater_than_max(self, chart):
        result = calculate(chart, attacker(), defender(), move())
        assert result.min_percent <= result.max_percent


class TestResultIsImmutable:
    def test_frozen(self, chart):
        result = calculate(chart, attacker(), defender(), move())
        assert isinstance(result, DamageResult)
        with pytest.raises(AttributeError):
            result.ohko_chance = 1.0

    def test_rolls_is_a_tuple(self, chart):
        result = calculate(chart, attacker(), defender(), move())
        assert isinstance(result.rolls, tuple)


class TestInputValidation:
    def test_negative_power_is_rejected(self, chart):
        with pytest.raises(ValueError):
            calculate(chart, attacker(), defender(), move(power=-1))

    def test_zero_hp_defender_is_rejected(self, chart):
        with pytest.raises(ValueError):
            calculate(chart, attacker(), defender(hp=0), move())
