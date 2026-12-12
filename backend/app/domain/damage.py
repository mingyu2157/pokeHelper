"""데미지 계산 (Lv.50 고정).

```
위력 = poke_round(위력 × 위력 단계 보정)                  # 테크니션·타입 강화 도구·필드
기초 = floor(floor(22 × 위력 × 공격실수치 / 방어실수치) / 50) + 2
기초 → 날씨 → 급소 → 난수 → 자속 → 상성 → 화상 → 최종 보정   # 단계마다 정수로 만든다
```

보정 체인은 ADR-034 의 **본가식**이다 (ADR-003 A안을 대체). 스마트누오 결과 3건의
16 roll 을 전부 재현하는 방식이다 (`tests/fixtures/golden_damage.json`).

- **단계마다 정수로 만든다.** 급소·난수·상성 반감은 내림, 날씨·자속·화상·최종 보정은
  `modify()` — 정확히 .5 면 내리는 반올림(poke_round)이다. 파이썬 `round()` 는 은행가
  반올림이라 쓰지 않는다.
- **배율은 4096 분의 n 으로 다룬다** (본가 표기). 같은 1.3 이라도 생명의구슬은 5324,
  단단한발톱·필드는 5325 다. 소수로는 이 차이를 표현할 수 없어서 `Boost.value` 가 정수다.
- **보정이 걸리는 단계가 셋이다.** 실수치(구애·천하장사, `stats.apply_stat_multiplier`),
  위력(`Stage.POWER`), 최종(`Stage.FINAL`). 같은 배율이라도 단계가 다르면 값이 다르다.

**보정 곱셈은 `Modifiers` 안에서만 일어난다** (실수치 단계 제외). 다른 곳에 곱셈이
흩어지면 체인을 바꿀 때 한 곳만 고치면 된다는 전제가 깨진다.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import Enum, auto
from fractions import Fraction
from typing import Final

from app.domain.models import Attacker, Defender, MoveCategory, MoveSpec
from app.domain.typechart import PokemonType, TypeChart, effectiveness

# Lv.50 고정이라 앞 계수가 22로 고정된다: floor(2 × 50 / 5) + 2
LEVEL_COEFFICIENT: Final[int] = 22
BASE_DIVISOR: Final[int] = 50
BASE_OFFSET: Final[int] = 2

STAB_MULTIPLIER: Final[float] = 1.5
CRIT_MULTIPLIER: Final[float] = 1.5
WEATHER_BOOST: Final[float] = 1.5
WEATHER_PENALTY: Final[float] = 0.5
# 화상은 물리 기술 데미지를 반감한다. 상성 다음, 최종 보정 앞에서 곱한다 (ADR-034).
BURN_MULTIPLIER: Final[float] = 0.5
# 모래바람의 바위타입 특방, 설경의 얼음타입 방어. 데미지 배율이 아니라 실수치 단계다 (ADR-007).
# 챔피언스에도 있다 (2026-12-10 사용자 확인).
WEATHER_DEFENSE_BOOST: Final[float] = 1.5
NEUTRAL: Final[float] = 1.0
# 내림 결과가 0이어도 1로 올린다 (본가와 동일, 2026-11-05 확인).
# 단 상성 0배(무효)는 예외로 0을 유지한다.
MINIMUM_DAMAGE: Final[int] = 1
MINIMUM_POWER: Final[int] = 1

# 본가 배율 표기: 4096 분의 n. 4096 이 1배다.
CHAIN_SCALE: Final[int] = 4096
CHAIN_HALF: Final[int] = CHAIN_SCALE // 2
NEUTRAL_CHAIN: Final[int] = CHAIN_SCALE

# 난수 0.85 ~ 1.00, 16단계. 평균값 하나로 줄이지 않는다.
ROLL_COUNT: Final[int] = 16
ROLL_MIN_PERCENT: Final[int] = 85
ROLL_SCALE: Final[int] = 100
DAMAGE_ROLLS: Final[tuple[int, ...]] = tuple(ROLL_MIN_PERCENT + step for step in range(ROLL_COUNT))


class Weather(Enum):
    """날씨.

    모래바람·설경은 **데미지 배율이 아니다.** 바위 특방·얼음 방어를 1.5배 올리는
    실수치 단계 효과다 (챔피언스에도 있음, 2026-12-10 사용자 확인).
    `calculate()` 는 1.0 을 쓰고, 배율은 `weather_defense_multiplier()` 로 받아
    호출자가 방어 측 실수치에 반영한다 — 기초 계산 전 단계다.
    """

    CLEAR = auto()
    SUN = auto()
    RAIN = auto()
    SAND = auto()
    SNOW = auto()


class Stage(Enum):
    """특성·도구 배율이 걸리는 단계 (ADR-034). 실수치 단계는 여기 없다 — `stats` 몫이다."""

    POWER = "power"  # 기술 위력에 곱한다: 테크니션, 자석류, 필드
    FINAL = "final"  # 마지막에 곱한다: 생명의구슬, 달인의띠, 반감 열매, 멀티스케일, 벽


def chain_value(multiplier: float) -> int:
    """소수 배율 → 4096 분의 n. 가장 가까운 정수다 (1.3 → 5325, 1.2 → 4915).

    생명의구슬(5324)처럼 이 규칙에서 벗어나는 값은 시드에 정수로 직접 적는다.
    """
    if multiplier < 0:
        raise ValueError(f"배율은 음수일 수 없다: {multiplier}")
    return math.floor(Fraction(repr(multiplier)) * CHAIN_SCALE + Fraction(1, 2))


def chain(values: Iterable[int]) -> int:
    """여러 배율을 하나로 합친다. 합칠 때마다 4096 단위로 반올림한다 (본가 chainModify)."""
    result = NEUTRAL_CHAIN
    for value in values:
        result = (result * value + CHAIN_HALF) // CHAIN_SCALE
    return result


def modify(value: int, chained: int) -> int:
    """`value × chained / 4096` 을 반올림한다. 정확히 .5 면 내린다 (poke_round)."""
    return (value * chained + CHAIN_HALF - 1) // CHAIN_SCALE


@dataclass(frozen=True)
class Boost:
    """특성·도구 배율 하나.

    `value` 는 계산에 쓰는 4096 분의 n, `multiplier` 는 화면·설명에 쓰는 표기값(1.3)이다.
    """

    stage: Stage
    value: int
    multiplier: float

    @classmethod
    def of(cls, stage: Stage, multiplier: float, value: int | None = None) -> Boost:
        return cls(
            stage=stage,
            value=chain_value(multiplier) if value is None else value,
            multiplier=multiplier,
        )


def nominal(boosts: Iterable[Boost]) -> float:
    """표기용 배율 곱. 계산에는 쓰지 않는다."""
    return math.prod(boost.multiplier for boost in boosts)


@dataclass(frozen=True)
class Modifiers:
    """기초 데미지 전후에 곱하는 배율.

    `stab` / `type_effectiveness` / `weather` / `crit` / `burn` 은 엔진이 계산한다.
    `screen` / `field` / `ability` / `item` 은 **호출자가 결정해 넘긴다** —
    어느 도구가 몇 배인지는 시드 데이터를 읽는 상위 계층이 안다.

    `field` 는 위력 단계, `screen` 은 최종 단계다. `ability` / `item` 은 배율마다 단계를 갖는다.
    """

    stab: float = NEUTRAL
    type_effectiveness: float = NEUTRAL
    weather: float = NEUTRAL
    crit: float = NEUTRAL
    screen: float = NEUTRAL
    field: float = NEUTRAL
    ability: tuple[Boost, ...] = ()
    item: tuple[Boost, ...] = ()
    burn: bool = False

    def _boosts(self, stage: Stage) -> list[int]:
        return [boost.value for boost in (*self.ability, *self.item) if boost.stage is stage]

    def power(self, power: int) -> int:
        """위력 단계. 필드 → 특성·도구 순으로 합쳐 한 번 반올림한다. 위력은 1 이상이다."""
        values = self._boosts(Stage.POWER)
        if self.field != NEUTRAL:
            values.insert(0, chain_value(self.field))
        if not values or power <= 0:
            return power
        return max(modify(power, chain(values)), MINIMUM_POWER)

    def apply(self, base: int) -> tuple[int, ...]:
        """기초 데미지 이후 단계. ★ 데미지 보정 곱셈이 일어나는 유일한 지점이다."""
        # 상성 0배(무효)는 0을 유지한다. 맞지 않는 것과 아주 조금 맞는 것은 다르다.
        if self.type_effectiveness == 0:
            return (0,) * ROLL_COUNT
        damage = base
        if self.weather != NEUTRAL:
            damage = modify(damage, chain_value(self.weather))
        if self.crit != NEUTRAL:
            damage = math.floor(damage * Fraction(repr(self.crit)))
        final_values = self._boosts(Stage.FINAL)
        if self.screen != NEUTRAL:
            final_values.insert(0, chain_value(self.screen))
        final = chain(final_values)
        # 배율 변환은 roll 마다 같은 값이다. 반복 밖에서 한 번만 한다 — 소수 → 분수 변환이
        # 분석 시간의 40% 를 차지했다 (2026-12-13, 파티 분석 504).
        stab = chain_value(self.stab) if self.stab != NEUTRAL else None
        effectiveness = Fraction(repr(self.type_effectiveness))
        burn = chain_value(BURN_MULTIPLIER) if self.burn else None
        rolls = []
        for roll in DAMAGE_ROLLS:
            value = damage * roll // ROLL_SCALE
            if stab is not None:
                value = modify(value, stab)
            # 상성 2배는 곱하고, 반감은 한 번 반감할 때마다 내린다
            # (floor(d/4) == floor(floor(d/2)/2)).
            value = value * effectiveness.numerator // effectiveness.denominator
            if burn is not None:
                value = modify(value, burn)
            if final != NEUTRAL_CHAIN:
                value = modify(value, final)
            rolls.append(max(value, MINIMUM_DAMAGE))
        return tuple(rolls)

    def as_dict(self) -> dict[str, float]:
        """1배인 보정도 전부 노출한다.

        "해당 없음"과 "계산을 빠뜨림"을 구분할 수 있어야 설명이 가능하다.
        """
        return {
            "stab": self.stab,
            "type_effectiveness": self.type_effectiveness,
            "weather": self.weather,
            "crit": self.crit,
            "burn": BURN_MULTIPLIER if self.burn else NEUTRAL,
            "screen": self.screen,
            "field": self.field,
            "ability": nominal(self.ability),
            "item": nominal(self.item),
        }


@dataclass(frozen=True)
class DamageResult:
    rolls: tuple[int, ...]
    min_percent: float
    max_percent: float
    ko_summary: str
    ohko_chance: float
    hits_to_ko_min: int
    hits_to_ko_max: int
    applied_modifiers: dict[str, float] = field(default_factory=dict)


def base_damage(*, power: int, attack: int, defense: int) -> int:
    """기초 데미지. 나누기마다 내림한다."""
    if power < 0:
        raise ValueError(f"기술 위력은 음수일 수 없다: {power}")
    if attack <= 0:
        raise ValueError(f"공격 실수치는 1 이상이어야 한다: {attack}")
    if defense <= 0:
        raise ValueError(f"방어 실수치는 1 이상이어야 한다: {defense}")

    raw = LEVEL_COEFFICIENT * power * attack // defense
    return raw // BASE_DIVISOR + BASE_OFFSET


def _weather_multiplier(weather: Weather, move_type: PokemonType) -> float:
    if weather is Weather.SUN:
        if move_type is PokemonType.FIRE:
            return WEATHER_BOOST
        if move_type is PokemonType.WATER:
            return WEATHER_PENALTY
    elif weather is Weather.RAIN:
        if move_type is PokemonType.WATER:
            return WEATHER_BOOST
        if move_type is PokemonType.FIRE:
            return WEATHER_PENALTY
    return NEUTRAL


def weather_defense_multiplier(
    weather: Weather,
    defender_types: tuple[PokemonType, ...],
    category: MoveCategory,
) -> float:
    """날씨가 방어 측 실수치에 곱하는 배율. **실수치 단계**라 호출자가 내림해서 반영한다.

    - 모래바람: 바위타입의 특방 (특수 기술을 받을 때)
    - 설경: 얼음타입의 방어 (물리 기술을 받을 때)
    """
    if (
        weather is Weather.SAND
        and PokemonType.ROCK in defender_types
        and category is MoveCategory.SPECIAL
    ):
        return WEATHER_DEFENSE_BOOST
    if (
        weather is Weather.SNOW
        and PokemonType.ICE in defender_types
        and category is MoveCategory.PHYSICAL
    ):
        return WEATHER_DEFENSE_BOOST
    return NEUTRAL


def _summarise(rolls: tuple[int, ...], hp: int) -> tuple[str, float, int, int]:
    """확정타 판정. 16 roll 중 HP 이상인 개수를 센다."""
    landing = sum(1 for roll in rolls if roll >= hp)
    ohko_chance = landing / ROLL_COUNT

    if rolls[-1] <= 0:
        return "효과 없음", 0.0, 0, 0

    hits_min = math.ceil(hp / rolls[-1])
    hits_max = math.ceil(hp / rolls[0]) if rolls[0] > 0 else 0

    if hits_min == hits_max:
        return f"확정 {hits_min}타", ohko_chance, hits_min, hits_max
    if hits_min == 1:
        percent = ohko_chance * 100
        return f"난수 1타 ({percent:.1f}%)", ohko_chance, hits_min, hits_max
    # n타(n≥2)의 정확한 확률은 roll 합의 분포가 필요하다. 아직 계산하지 않는다.
    return f"난수 {hits_min}타", ohko_chance, hits_min, hits_max


def calculate(
    chart: TypeChart,
    attacker: Attacker,
    defender: Defender,
    move: MoveSpec,
    *,
    weather: Weather = Weather.CLEAR,
    is_critical: bool = False,
    is_immune: bool = False,
    screen: float = NEUTRAL,
    field_multiplier: float = NEUTRAL,
    ability: tuple[Boost, ...] = (),
    item: tuple[Boost, ...] = (),
    stab: float | None = None,
) -> DamageResult:
    """16 roll 전부와 확정타 판정을 돌려준다.

    `screen` / `field_multiplier` / `ability` / `item` 은 호출자가 결정한 배율이다.
    도메인은 어느 도구·특성이 몇 배인지 모른다. `field_multiplier` 는 위력 단계,
    `screen` 은 최종 단계이고, `ability` / `item` 은 배율마다 단계를 갖는다 (ADR-034).

    `is_immune` 은 타입 상성 외의 무효 — 풍선, 부유 같은 도구·특성이다.
    **무효는 배율이 아니다.** 0배 보정으로 표현하면 최소 데미지 1 규칙에 걸려
    0 대신 1이 나간다. 그래서 별도 플래그로 받는다 (ADR-007).

    `stab` 을 주면 엔진이 타입으로 판정한 자속 대신 그 값을 쓴다 — 적응력(2.0),
    변환자재·리베로(모든 기술 자속)처럼 특성이 자속을 바꾸는 경우다 (ADR-030).
    `None` 이면 공격 측 타입에 기술 타입이 있는지로 1.5 / 1.0 을 정한다.
    """
    if defender.hp_stat <= 0:
        raise ValueError(f"방어 측 HP 실수치는 1 이상이어야 한다: {defender.hp_stat}")

    modifiers = Modifiers(
        weather=_weather_multiplier(weather, move.move_type),
        crit=CRIT_MULTIPLIER if is_critical else NEUTRAL,
        screen=screen,
        field=field_multiplier,
        ability=ability,
        item=item,
    )

    if is_immune:
        return DamageResult(
            rolls=(0,) * ROLL_COUNT,
            min_percent=0.0,
            max_percent=0.0,
            ko_summary="효과 없음",
            ohko_chance=0.0,
            hits_to_ko_min=0,
            hits_to_ko_max=0,
            applied_modifiers=modifiers.as_dict(),
        )

    if move.category is MoveCategory.STATUS:
        return DamageResult(
            rolls=(0,) * ROLL_COUNT,
            min_percent=0.0,
            max_percent=0.0,
            ko_summary="변화 기술",
            ohko_chance=0.0,
            hits_to_ko_min=0,
            hits_to_ko_max=0,
            applied_modifiers=modifiers.as_dict(),
        )

    attack = attacker.offensive_stat(move.category)

    modifiers = Modifiers(
        stab=stab
        if stab is not None
        else (STAB_MULTIPLIER if attacker.has_type(move.move_type) else NEUTRAL),
        type_effectiveness=effectiveness(chart, move.move_type, defender.types),
        weather=modifiers.weather,
        crit=modifiers.crit,
        screen=screen,
        field=field_multiplier,
        ability=ability,
        item=item,
        burn=attacker.is_burned and move.category is MoveCategory.PHYSICAL,
    )

    if move.power < 0:
        raise ValueError(f"기술 위력은 음수일 수 없다: {move.power}")
    base = base_damage(
        power=modifiers.power(move.power),
        attack=max(attack, 1),
        defense=defender.defensive_stat(move.category),
    )
    rolls = modifiers.apply(base)
    summary, ohko_chance, hits_min, hits_max = _summarise(rolls, defender.hp_stat)

    return DamageResult(
        rolls=rolls,
        min_percent=rolls[0] / defender.hp_stat * 100,
        max_percent=rolls[-1] / defender.hp_stat * 100,
        ko_summary=summary,
        ohko_chance=ohko_chance,
        hits_to_ko_min=hits_min,
        hits_to_ko_max=hits_max,
        applied_modifiers=modifiers.as_dict(),
    )
