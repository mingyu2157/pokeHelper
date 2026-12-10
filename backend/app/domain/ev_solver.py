"""노력치 미세조정 솔버 (CLAUDE.md 5-4).

사용자가 "이 상대를 추월하고 싶다 / 이 기술을 버티고 싶다"를 제약으로 주면
그걸 만족하는 최소 배분을 찾는다.

**이 서비스의 차별화 지점이다.** 경쟁 제품은 정형 배분(AS풀보정 등)을 제시하는 데서
끝나지만, 여기서는 목표를 역산하고 **왜 그 포인트인지**를 함께 돌려준다.
사용자가 배워야 하는 건 숫자가 아니라 근거다 (규칙 6).

판정은 포인트가 아니라 **최종 실수치**로 한다 — 포인트와 실수치는 선형이 아니다
(CLAUDE.md 5-1 귀결 2).

해가 없으면 근사치를 정답인 척 내놓지 않는다. 무엇이 충돌하는지 알리고,
포기할 수 있는 조합을 근거와 함께 제시한다 (규칙 5).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import Enum, auto
from itertools import combinations
from typing import Final

from app.domain.constants import (
    MAX_POINTS_PER_STAT,
    MAX_RANK_STAGE,
    MAX_TOTAL_POINTS,
    MIN_POINTS_PER_STAT,
    MIN_RANK_STAGE,
)
from app.domain.damage import Weather, calculate
from app.domain.effort import EffortSpread
from app.domain.exceptions import (
    InvalidNatureSpread,
    InvalidRankStage,
    UnknownItemEffect,
)
from app.domain.indices import bulk_index
from app.domain.items import (
    ItemCatalog,
    ItemEffect,
    ItemEffectKind,
    defensive_multiplier,
    grants_immunity,
    offensive_multiplier,
    stat_multiplier,
)
from app.domain.models import Attacker, BaseStats, Defender, MoveSpec
from app.domain.nature import NatureModifier, StatKey
from app.domain.stats import (
    apply_rank_stage,
    apply_stat_multiplier,
    calc_hp,
    calc_stat,
    points_to_next_magic_number,
)
from app.domain.typechart import PokemonType, TypeChart, effectiveness

_POINT_RANGE: Final[range] = range(MIN_POINTS_PER_STAT, MAX_POINTS_PER_STAT + 1)
NEUTRAL_MULTIPLIER: Final[float] = 1.0

_STAT_FIELDS: Final[Mapping[StatKey, str]] = {
    StatKey.HP: "hp",
    StatKey.ATTACK: "attack",
    StatKey.DEFENSE: "defense",
    StatKey.SP_ATTACK: "sp_attack",
    StatKey.SP_DEFENSE: "sp_defense",
    StatKey.SPEED: "speed",
}


# ---------------------------------------------------------------- 입력


@dataclass(frozen=True)
class BuildTarget:
    """조정할 우리 포켓몬. 성격은 스탯별 보정으로 받는다."""

    base_stats: BaseStats
    natures: Mapping[StatKey, NatureModifier] = field(default_factory=dict)
    types: tuple[PokemonType, ...] = ()
    item_id: str | None = None
    rank_stages: Mapping[StatKey, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """성격 보정 조합이 실제로 존재할 수 있는지 검증한다.

        - 상승·하락은 각각 한 스탯뿐이다
        - **항상 쌍이다** — 하나를 올리면 반드시 하나를 내린다 (무보정이면 둘 다 없다)
        - HP 는 보정을 받지 않는다

        두 스탯이 동시에 1.1배인 포켓몬은 존재하지 않는다. 막지 않으면
        불가능한 배분으로 계산한 수치가 사용자에게 나간다 (5-0 의 정신).
        """
        if StatKey.HP in self.natures:
            raise InvalidNatureSpread("HP 는 성격 보정을 받지 않는다 (CLAUDE.md 5-1).")
        rising = [s for s, m in self.natures.items() if m is NatureModifier.UP]
        falling = [s for s, m in self.natures.items() if m is NatureModifier.DOWN]
        if len(rising) > 1:
            raise InvalidNatureSpread(
                f"상승보정은 한 스탯에만 걸린다. 받은 스탯: {[s.name for s in rising]}"
            )
        if len(falling) > 1:
            raise InvalidNatureSpread(
                f"하락보정은 한 스탯에만 걸린다. 받은 스탯: {[s.name for s in falling]}"
            )
        if StatKey.HP in self.rank_stages:
            raise InvalidRankStage("HP 에는 랭크가 없다.")
        for stat, stage in self.rank_stages.items():
            if not MIN_RANK_STAGE <= stage <= MAX_RANK_STAGE:
                raise InvalidRankStage(
                    f"{stat.name}: 랭크 단계는 {MIN_RANK_STAGE} ~ {MAX_RANK_STAGE} "
                    f"범위다. 받은 값: {stage}"
                )
        if len(rising) != len(falling):
            raise InvalidNatureSpread(
                "성격 보정은 항상 쌍이다 — 하나를 올리면 반드시 하나를 내린다 "
                "(무보정 성격이면 둘 다 없다). "
                f"상승 {[s.name for s in rising]} / 하락 {[s.name for s in falling]}"
            )

    def modifier(self, stat: StatKey) -> NatureModifier:
        return self.natures.get(stat, NatureModifier.NEUTRAL)

    def actual(self, stat: StatKey, points: int) -> int:
        """랭크까지 반영한 실수치. 랭크는 스탯 단계 보정이다 (ADR-007)."""
        base = self.base_stats.of(stat)
        if stat is StatKey.HP:
            return calc_hp(base, points)
        raw = calc_stat(base, points, self.modifier(stat))
        stage = self.rank_stages.get(stat, 0)
        return apply_rank_stage(raw, stage) if stage else raw


@dataclass(frozen=True)
class BattleContext:
    """대면 상황. 제약 전체에 공통으로 걸린다.

    벽·필드는 배율로 받는다. 챔피언스의 정확한 수치가 확인된 건 벽(0.5)뿐이고
    필드는 자료가 없어서, 도메인이 값을 정하지 않는다 (ADR-007).
    """

    weather: Weather = Weather.CLEAR
    is_critical: bool = False
    screen: float = 1.0
    field_multiplier: float = 1.0


class AllocationPriority(Enum):
    """잔여 포인트를 어디에 부을 것인가 (규칙 4).

    5-4 는 "결정력 / 물리내구 / 특수내구"라고 적었는데, 결정력은 공격과 특공
    어느 쪽인지 모호하다. 그래서 물리/특수를 나눠 명시한다.
    """

    PHYSICAL_OFFENSE = auto()
    SPECIAL_OFFENSE = auto()
    PHYSICAL_BULK = auto()
    SPECIAL_BULK = auto()
    SPEED = auto()


@dataclass(frozen=True)
class OutspeedConstraint:
    """상대 스피드 실수치를 넘는다. 동속은 추월이 아니다.

    `target_speed` 는 **보정 전 순수 실수치**다. 상대의 도구·랭크는
    별도 필드로 받고 엔진이 적용한다 — 보정된 값을 직접 넣으면 두 번 걸린다.
    """

    label: str
    target_speed: int
    opponent_item_id: str | None = None
    opponent_rank_stage: int = 0


@dataclass(frozen=True)
class KnockoutConstraint:
    """상대를 확정 n타로 잡는다. 최소 roll 로도 쓰러져야 한다."""

    label: str
    opponent: Defender
    move: MoveSpec
    hits: int = 1
    opponent_item_id: str | None = None
    opponent_rank_stage: int = 0


@dataclass(frozen=True)
class SurviveConstraint:
    """상대 기술을 n회 맞아도 쓰러지지 않는다. 최대 roll 로도 버텨야 한다."""

    label: str
    opponent: Attacker
    move: MoveSpec
    hits: int = 1
    opponent_item_id: str | None = None
    opponent_rank_stage: int = 0


type Constraint = OutspeedConstraint | KnockoutConstraint | SurviveConstraint


# ---------------------------------------------------------------- 출력


@dataclass(frozen=True)
class Justification:
    """이 포인트가 무엇을 위한 것인가 (규칙 6)."""

    stat: StatKey
    points: int
    constraint_label: str
    detail: str


@dataclass(frozen=True)
class Solution:
    spread: EffortSpread
    justifications: tuple[Justification, ...]
    alternatives: tuple[str, ...] = ()


@dataclass(frozen=True)
class Option:
    """충돌 시 제시하는 선택지 — 무엇을 얻고 무엇을 포기하는가."""

    satisfied: tuple[str, ...]
    dropped: tuple[str, ...]
    spread: EffortSpread
    justifications: tuple[Justification, ...]


@dataclass(frozen=True)
class Infeasible:
    """해가 없다. 왜 없는지를 두 가지로 나눠 알린다.

    - `impossible`: 포인트를 아무리 써도 만족할 수 없는 제약 (상한을 넘는 목표)
    - 예산 초과: 각각은 가능하지만 합이 66을 넘는 경우

    둘을 같은 숫자로 뭉개면 "0포인트면 되는데 왜 안 되지?"가 된다.
    """

    budget: int
    per_constraint_points: dict[str, int]
    impossible: tuple[str, ...] = ()
    options: tuple[Option, ...] = ()

    @property
    def total_required(self) -> int:
        """만족 가능한 제약들의 최소 비용 합. 불가능한 제약은 세지 않는다."""
        return sum(self.per_constraint_points.values())


type SolverResult = Solution | Infeasible


# ---------------------------------------------------------------- 내부


@dataclass(frozen=True)
class Requirement:
    """한 제약을 만족시키는 하나의 배분안과 그 근거.

    공개 타입이다 — 판정을 이 모듈 밖에서 하는 호출자(파티 빌더 후보, `tuning.py`)가
    배분안을 직접 만들어 `solve_requirements()` 에 넘긴다 (ADR-032).
    """

    points: Mapping[StatKey, int]
    justifications: tuple[Justification, ...]

    @property
    def total(self) -> int:
        return sum(self.points.values())


def _effect(catalog: ItemCatalog, item_id: str | None) -> ItemEffect | None:
    """도구 효과 조회. 모르는 도구는 무시하지 않고 실패시킨다.

    조용히 넘기면 "생명의구슬을 들었는데 반영이 안 된" 계산이 나간다.
    """
    if item_id is None:
        return None
    effect = catalog.get(item_id)
    if effect is None:
        raise UnknownItemEffect(f"알 수 없는 도구: {item_id!r}")
    return effect


def _speed_multiplier(effect: ItemEffect | None) -> float:
    if effect is not None and effect.kind is ItemEffectKind.SPEED:
        return effect.multiplier
    return NEUTRAL_MULTIPLIER


def _spread_from(points: Mapping[StatKey, int]) -> EffortSpread:
    return EffortSpread(**{_STAT_FIELDS[stat]: value for stat, value in points.items()})


def _effective_target_speed(catalog: ItemCatalog, constraint: OutspeedConstraint) -> int:
    """상대의 랭크·도구를 반영한 실제 스피드."""
    speed = constraint.target_speed
    if constraint.opponent_rank_stage:
        speed = apply_rank_stage(speed, constraint.opponent_rank_stage)
    multiplier = _speed_multiplier(_effect(catalog, constraint.opponent_item_id))
    return math.floor(speed * multiplier)


def _outspeed_candidates(
    target: BuildTarget,
    constraint: OutspeedConstraint,
    speed_multiplier: float,
    effective_target: int,
) -> tuple[Requirement, ...]:
    for points in _POINT_RANGE:
        actual = math.floor(target.actual(StatKey.SPEED, points) * speed_multiplier)
        if actual > effective_target:
            detail = f"{constraint.label}({effective_target}) 추월 — 실수치 {actual}"
            return (
                Requirement(
                    points={StatKey.SPEED: points},
                    justifications=(
                        Justification(StatKey.SPEED, points, constraint.label, detail),
                    ),
                ),
            )
    return ()


def _knockout_candidates(
    chart: TypeChart,
    catalog: ItemCatalog,
    target: BuildTarget,
    constraint: KnockoutConstraint,
    context: BattleContext,
) -> tuple[Requirement, ...]:
    stat = target.base_stats.offensive_key(constraint.move.category)
    move_type = constraint.move.move_type
    our_item = _effect(catalog, target.item_id)
    their_item = _effect(catalog, constraint.opponent_item_id)
    opponent = _itemized_defender(_ranked_defender(constraint), their_item)
    effectiveness_value = effectiveness(chart, move_type, opponent.types)

    if grants_immunity(their_item, move_type):
        return ()

    item_multiplier = offensive_multiplier(
        our_item, move_type, effectiveness_value
    ) * defensive_multiplier(their_item, move_type, effectiveness_value)

    for points in _POINT_RANGE:
        attack = _itemized(target.actual(stat, points), our_item, stat)
        attacker = Attacker(attack_stat=attack, special_attack_stat=attack, types=target.types)
        result = calculate(
            chart,
            attacker,
            opponent,
            constraint.move,
            weather=context.weather,
            is_critical=context.is_critical,
            screen=context.screen,
            field_multiplier=context.field_multiplier,
            item=item_multiplier,
        )
        if result.rolls[0] * constraint.hits >= opponent.hp_stat:
            detail = (
                f"{constraint.label} 확정 {constraint.hits}타 — "
                f"최소 roll {result.rolls[0]} × {constraint.hits} "
                f"≥ HP {opponent.hp_stat}"
            )
            return (
                Requirement(
                    points={stat: points},
                    justifications=(Justification(stat, points, constraint.label, detail),),
                ),
            )
    return ()


def _survive_candidates(
    chart: TypeChart,
    catalog: ItemCatalog,
    target: BuildTarget,
    constraint: SurviveConstraint,
    context: BattleContext,
) -> tuple[Requirement, ...]:
    """HP 와 방어 두 축이라 파레토 전선을 만든다.

    "HP 32 / 방어 0" 과 "HP 16 / 방어 16" 이 같은 제약을 만족할 수 있다.
    총 투자가 더 적거나 같으면서 다른 축도 더 적은 안만 남긴다.
    """
    defense_stat = target.base_stats.defensive_key(constraint.move.category)
    move_type = constraint.move.move_type
    effectiveness_value = effectiveness(chart, move_type, target.types)

    our_item = _effect(catalog, target.item_id)
    their_item = _effect(catalog, constraint.opponent_item_id)
    if grants_immunity(our_item, move_type):
        # 무효면 투자 없이 버틴다.
        detail = f"{constraint.label} 무효 — 도구가 {move_type.value} 기술을 막는다"
        return (
            Requirement(
                points={},
                justifications=(Justification(StatKey.HP, 0, constraint.label, detail),),
            ),
        )

    item_multiplier = offensive_multiplier(
        their_item, move_type, effectiveness_value
    ) * defensive_multiplier(our_item, move_type, effectiveness_value)
    attacker = _itemized_attacker(_ranked_attacker(constraint), their_item)

    frontier: list[Requirement] = []
    best_defense_points = MAX_POINTS_PER_STAT + 1

    for hp_points in _POINT_RANGE:
        hp = target.actual(StatKey.HP, hp_points)
        for defense_points in range(MIN_POINTS_PER_STAT, best_defense_points):
            defense = _itemized(target.actual(defense_stat, defense_points), our_item, defense_stat)
            defender = Defender(
                defense_stat=defense,
                special_defense_stat=defense,
                hp_stat=hp,
                types=target.types,
            )
            result = calculate(
                chart,
                attacker,
                defender,
                constraint.move,
                weather=context.weather,
                is_critical=context.is_critical,
                screen=context.screen,
                field_multiplier=context.field_multiplier,
                item=item_multiplier,
            )
            if result.rolls[-1] * constraint.hits < hp:
                detail = (
                    f"{constraint.label} {constraint.hits}회 버팀 — "
                    f"최대 roll {result.rolls[-1]} × {constraint.hits} < HP {hp}"
                )
                points: dict[StatKey, int] = {}
                justifications: list[Justification] = []
                if hp_points:
                    points[StatKey.HP] = hp_points
                    justifications.append(
                        Justification(StatKey.HP, hp_points, constraint.label, detail)
                    )
                if defense_points:
                    points[defense_stat] = defense_points
                    justifications.append(
                        Justification(defense_stat, defense_points, constraint.label, detail)
                    )
                if not justifications:
                    justifications.append(Justification(StatKey.HP, 0, constraint.label, detail))
                frontier.append(Requirement(points=points, justifications=tuple(justifications)))
                best_defense_points = defense_points
                break
        if best_defense_points == MIN_POINTS_PER_STAT:
            break
    return tuple(frontier)


def _ranked_attacker(constraint: SurviveConstraint) -> Attacker:
    """상대 공격 측에 랭크를 적용한다. 용의춤 쌓은 상대를 표현한다."""
    stage = constraint.opponent_rank_stage
    if not stage:
        return constraint.opponent
    original = constraint.opponent
    return Attacker(
        attack_stat=apply_rank_stage(original.attack_stat, stage),
        special_attack_stat=apply_rank_stage(original.special_attack_stat, stage),
        types=original.types,
        is_burned=original.is_burned,
    )


def _itemized(value: int, effect: ItemEffect | None, stat: StatKey) -> int:
    """도구의 실수치 배율 (구애머리띠·돌격조끼 등). 랭크 다음에 곱하고 내림한다 (ADR-007)."""
    multiplier = stat_multiplier(effect, stat)
    if multiplier == NEUTRAL_MULTIPLIER:
        return value
    return apply_stat_multiplier(value, multiplier)


def _itemized_attacker(attacker: Attacker, effect: ItemEffect | None) -> Attacker:
    return replace(
        attacker,
        attack_stat=_itemized(attacker.attack_stat, effect, StatKey.ATTACK),
        special_attack_stat=_itemized(attacker.special_attack_stat, effect, StatKey.SP_ATTACK),
    )


def _itemized_defender(defender: Defender, effect: ItemEffect | None) -> Defender:
    return replace(
        defender,
        defense_stat=_itemized(defender.defense_stat, effect, StatKey.DEFENSE),
        special_defense_stat=_itemized(defender.special_defense_stat, effect, StatKey.SP_DEFENSE),
    )


def _ranked_defender(constraint: KnockoutConstraint) -> Defender:
    """상대 방어 측에 랭크를 적용한다. HP 는 랭크가 없다."""
    stage = constraint.opponent_rank_stage
    if not stage:
        return constraint.opponent
    original = constraint.opponent
    return Defender(
        defense_stat=apply_rank_stage(original.defense_stat, stage),
        special_defense_stat=apply_rank_stage(original.special_defense_stat, stage),
        hp_stat=original.hp_stat,
        types=original.types,
    )


def _candidates_for(
    chart: TypeChart,
    catalog: ItemCatalog,
    target: BuildTarget,
    constraint: Constraint,
    context: BattleContext,
) -> tuple[Requirement, ...]:
    if isinstance(constraint, OutspeedConstraint):
        speed = _speed_multiplier(_effect(catalog, target.item_id))
        return _outspeed_candidates(
            target, constraint, speed, _effective_target_speed(catalog, constraint)
        )
    if isinstance(constraint, KnockoutConstraint):
        return _knockout_candidates(chart, catalog, target, constraint, context)
    return _survive_candidates(chart, catalog, target, constraint, context)


def _merge_one(
    merged: Mapping[StatKey, int], candidate: Requirement
) -> tuple[dict[StatKey, int], int]:
    """제약 하나의 안을 합친 사본과 **늘어난 총합**을 돌려준다.

    결합 규칙은 스탯별 `max` 다 — 같은 스탯에 두 제약이 걸리면 더 큰 요구를
    따른다. **요구가 0이어도 키를 남긴다.** 키를 생략하면 배분은 같은데
    딕셔너리가 달라져서, 전수 탐색과 대조하는 차등 테스트가 어긋난다.
    """
    result = dict(merged)
    added = 0
    for stat, value in candidate.points.items():
        previous = result.get(stat, 0)
        result[stat] = value if value > previous else previous
        added += result[stat] - previous
    return result, added


def _search_bound(candidate_sets: Sequence[tuple[Requirement, ...]]) -> int:
    """가지치기의 출발 상한. **최적해는 이 값을 넘지 않는다.**

    각 집합에서 총합이 가장 적은 후보만 골라 합친 조합은 그 자체로 하나의 해다.
    따라서 최적해의 총합은 그 값 이하이고, 예산 66도 넘을 수 없다.
    상한을 미리 알면 첫 리프를 기다리지 않고 1단계부터 자를 수 있다.
    """
    merged: dict[StatKey, int] = {}
    total = 0
    for candidates in candidate_sets:
        cheapest = min(candidates, key=lambda c: c.total)
        merged, added = _merge_one(merged, cheapest)
        total += added
    return min(total, MAX_TOTAL_POINTS)


def _suffix_minimums(candidate_sets: Sequence[tuple[Requirement, ...]]) -> list[int]:
    """`[i]` = i번째 이후 집합들의 최소 총합 중 **최댓값** (잔여 하한).

    결합은 스탯별 `max` 라 병합 결과는 고른 후보를 전부 포함한다. 그래서 최종
    총합은 **남은 어떤 집합의 최소 총합보다도 작을 수 없다.** 이걸 미리 알면
    부분 총합이 아직 작아도 "어차피 넘는다"를 1단계에서 알 수 있다.
    """
    minimums = [0] * (len(candidate_sets) + 1)
    for index in range(len(candidate_sets) - 1, -1, -1):
        cheapest = min(c.total for c in candidate_sets[index])
        minimums[index] = max(minimums[index + 1], cheapest)
    return minimums


def _best_combination(
    candidate_sets: Sequence[tuple[Requirement, ...]],
) -> tuple[dict[StatKey, int], tuple[Justification, ...], int] | None:
    """총 투자가 가장 적은 조합. 예산을 넘으면 None.

    ★ 전수 조합이 아니라 **분기한정(branch and bound)** 이다 (ADR-017).

    결합이 스탯별 `max` 라 **부분 조합의 총합은 단조 증가**한다. 그래서 중간에
    이미 상한을 넘었으면 그 아래 전부 버릴 수 있다. 전수 순회는 제약 8개 ×
    전선 23개에서 23^8 ≈ 783억 조합이라 응답이 사실상 돌아오지 않는다.

    **순회 순서는 바꾸지 않는다.** 집합 순서와 후보 순서를 그대로 둬야 동점
    처리(`_prefers_hp`)와 근거 문장 순서가 전수 탐색과 동일하다.
    동점에서는 자르지 않는다 — 총합이 같고 HP 가 더 실린 안이 이길 수 있다.
    """
    # 빈 집합이 하나라도 있으면 조합이 없다. 전수 탐색의 `product` 도 같았다.
    # 집합이 아예 없는 경우는 "아무것도 고르지 않은 조합" 하나로, 0포인트 해다.
    if any(not candidates for candidates in candidate_sets):
        return None

    depth_limit = len(candidate_sets)
    remaining = _suffix_minimums(candidate_sets)
    bound = _search_bound(candidate_sets)
    best: tuple[dict[StatKey, int], tuple[Justification, ...], int] | None = None

    def walk(
        depth: int,
        merged: dict[StatKey, int],
        total: int,
        chosen: tuple[Requirement, ...],
    ) -> None:
        nonlocal best, bound
        if depth == depth_limit:
            if (
                best is None
                or total < best[2]
                or (total == best[2] and _prefers_hp(merged, best[0]))
            ):
                best = (merged, tuple(j for c in chosen for j in c.justifications), total)
                bound = total
            return
        for candidate in candidate_sets[depth]:
            nxt, added = _merge_one(merged, candidate)
            nxt_total = total + added
            if max(nxt_total, remaining[depth + 1]) > bound:
                continue
            walk(depth + 1, nxt, nxt_total, (*chosen, candidate))

    walk(0, {}, 0, ())
    return best


def _prefers_hp(candidate: Mapping[StatKey, int], current: Mapping[StatKey, int]) -> bool:
    """총합이 같으면 HP 쪽에 실린 안을 고른다 (②번 결정 A안).

    HP 는 물리·특수 양쪽 내구에 작용하므로 같은 비용이면 더 넓게 쓰인다.
    """
    return candidate.get(StatKey.HP, 0) > current.get(StatKey.HP, 0)


def _minimum_total(candidates: tuple[Requirement, ...]) -> int:
    return min((c.total for c in candidates), default=0)


def _alternatives_for(
    constraints: Iterable[Constraint], points: Mapping[StatKey, int]
) -> tuple[str, ...]:
    """솔버가 축을 정했지만 사용자가 직접 고를 수도 있음을 알린다 (②번)."""
    notes: list[str] = []
    for constraint in constraints:
        if isinstance(constraint, SurviveConstraint):
            notes.append(
                f"'{constraint.label}' 은 HP 와 방어 어느 쪽에 실어도 만족할 수 있다. "
                f"현재는 총 투자가 가장 적은 배분(HP {points.get(StatKey.HP, 0)})을 골랐다. "
                "방어 쪽으로 몰아주는 조정도 가능하다."
            )
    return tuple(notes)


_PRIORITY_LABELS: Final[Mapping[AllocationPriority, str]] = {
    AllocationPriority.PHYSICAL_OFFENSE: "물리 결정력",
    AllocationPriority.SPECIAL_OFFENSE: "특수 결정력",
    AllocationPriority.PHYSICAL_BULK: "물리내구",
    AllocationPriority.SPECIAL_BULK: "특수내구",
    AllocationPriority.SPEED: "스피드",
}

_PRIORITY_STATS: Final[Mapping[AllocationPriority, tuple[StatKey, ...]]] = {
    AllocationPriority.PHYSICAL_OFFENSE: (StatKey.ATTACK,),
    AllocationPriority.SPECIAL_OFFENSE: (StatKey.SP_ATTACK,),
    AllocationPriority.PHYSICAL_BULK: (StatKey.HP, StatKey.DEFENSE),
    AllocationPriority.SPECIAL_BULK: (StatKey.HP, StatKey.SP_DEFENSE),
    AllocationPriority.SPEED: (StatKey.SPEED,),
}


def _apply_magic_number(
    target: BuildTarget, points: dict[StatKey, int], budget: int
) -> tuple[int, Justification | None]:
    """상승보정 스탯을 매직넘버에 착지시킨다.

    성격 상승보정은 **한 스탯에만** 걸리므로 대상도 하나뿐이다.
    직전에서 멈추면 1포인트로 실수치 2를 얻을 기회를 버린다.
    """
    rising = [s for s, m in target.natures.items() if m is NatureModifier.UP]
    if not rising:
        return budget, None

    stat = rising[0]
    current = points.get(stat, 0)
    needed = points_to_next_magic_number(target.base_stats.of(stat), current, NatureModifier.UP)
    if not needed or needed > budget:
        return budget, None

    before = target.actual(stat, current)
    points[stat] = current + needed
    after = target.actual(stat, points[stat])
    detail = (
        f"매직넘버 착지 — {needed}포인트로 실수치 {before} → {after} "
        f"(+{after - before}, 버림 손실 0)"
    )
    return budget - needed, Justification(stat, needed, "매직넘버", detail)


def _allocate_bulk(
    target: BuildTarget,
    points: dict[StatKey, int],
    budget: int,
    defense_stat: StatKey,
    label: str,
) -> tuple[int, tuple[Justification, ...]]:
    """내구력(HP × 방어)을 최대화하는 배분. 실수치 합이 아니라 곱을 본다."""
    hp_floor = points.get(StatKey.HP, 0)
    def_floor = points.get(defense_stat, 0)

    def value_of(hp_points: int, def_points: int) -> float:
        return bulk_index(
            hp_stat=target.actual(StatKey.HP, hp_points),
            defense_stat=target.actual(defense_stat, def_points),
        )

    # 바닥값(아무것도 더 쓰지 않는 경우)에서 출발한다. 후보가 없는 경우는 생기지 않는다.
    best = (value_of(hp_floor, def_floor), hp_floor, def_floor)
    for hp_points in range(hp_floor, MAX_POINTS_PER_STAT + 1):
        spent_hp = hp_points - hp_floor
        if spent_hp > budget:
            break
        def_points = min(def_floor + budget - spent_hp, MAX_POINTS_PER_STAT)
        value = value_of(hp_points, def_points)
        if value > best[0]:
            best = (value, hp_points, def_points)

    _, hp_points, def_points = best
    spent = (hp_points - hp_floor) + (def_points - def_floor)
    points[StatKey.HP] = hp_points
    points[defense_stat] = def_points
    detail = (
        f"{label} 최대화 — HP {target.actual(StatKey.HP, hp_points)} × "
        f"방어 {target.actual(defense_stat, def_points)}"
    )
    justifications = tuple(
        Justification(stat, points[stat], label, detail)
        for stat in (StatKey.HP, defense_stat)
        if points[stat] > 0
    )
    return budget - spent, justifications


def _allocate_single(
    target: BuildTarget,
    points: dict[StatKey, int],
    budget: int,
    stat: StatKey,
    label: str,
) -> tuple[int, tuple[Justification, ...]]:
    current = points.get(stat, 0)
    added = min(budget, MAX_POINTS_PER_STAT - current)
    if added <= 0:
        return budget, ()
    points[stat] = current + added
    detail = f"{label} 우선 — 실수치 {target.actual(stat, points[stat])}"
    return budget - added, (Justification(stat, points[stat], label, detail),)


def _allocate_residual(
    target: BuildTarget,
    points: dict[StatKey, int],
    priority: AllocationPriority | None,
) -> tuple[dict[StatKey, int], tuple[Justification, ...]]:
    """제약을 만족하고 남은 포인트를 쓴다 (규칙 4).

    **우선순위를 주지 않으면 아무것도 더 쓰지 않는다.** 그 경우 호출자는
    "제약을 만족하는 최소 투자"를 기대하므로(5-4 규칙 2), 매직넘버 착지라도
    1포인트를 더 쓰면 약속이 깨진다.

    우선순위를 줬다면 매직넘버 착지를 **먼저** 본다 — 1포인트로 실수치 2를 얻는
    구간이라 우선순위를 거스를 만한 이득이고, 근거에 명시되면 납득할 수 있다.
    성격 상승보정은 한 스탯에만 걸리므로 대상도 하나뿐이다.
    """
    allocated = dict(points)
    if priority is None:
        return allocated, ()

    budget = MAX_TOTAL_POINTS - sum(allocated.values())
    extra: list[Justification] = []

    budget, magic = _apply_magic_number(target, allocated, budget)
    if magic is not None:
        extra.append(magic)

    if budget <= 0:
        return allocated, tuple(extra)

    label = _PRIORITY_LABELS[priority]
    stats = _PRIORITY_STATS[priority]
    if len(stats) == 2:
        budget, justifications = _allocate_bulk(target, allocated, budget, stats[1], label)
    else:
        budget, justifications = _allocate_single(target, allocated, budget, stats[0], label)
    extra.extend(justifications)
    return allocated, tuple(extra)


# ---------------------------------------------------------------- 공개 API


def solve(
    chart: TypeChart,
    catalog: ItemCatalog,
    target: BuildTarget,
    constraints: Sequence[Constraint],
    *,
    priority: AllocationPriority | None = None,
    context: BattleContext | None = None,
) -> SolverResult:
    """제약을 만족하는 최소 배분을 찾는다. 없으면 무엇이 충돌하는지 알린다.

    `priority` 를 주면 제약을 만족하고 남은 포인트까지 쓴다 (규칙 4).
    주지 않으면 필요한 만큼만 쓰고 남긴다.

    `context` 는 날씨·급소·벽·필드처럼 제약 전체에 공통으로 걸리는 대면 상황이다.
    도구는 `BuildTarget.item_id` 와 각 제약의 `opponent_item_id` 로 받는다.
    """
    battle = context or BattleContext()

    # 도구를 먼저 해석한다. 제약이 없어도 잘못된 입력은 통과시키지 않는다.
    _effect(catalog, target.item_id)
    for constraint in constraints:
        _effect(catalog, constraint.opponent_item_id)
        if not MIN_RANK_STAGE <= constraint.opponent_rank_stage <= MAX_RANK_STAGE:
            raise InvalidRankStage(
                f"{constraint.label}: 랭크 단계는 {MIN_RANK_STAGE} ~ "
                f"{MAX_RANK_STAGE} 범위다. 받은 값: {constraint.opponent_rank_stage}"
            )

    candidate_sets = [_candidates_for(chart, catalog, target, c, battle) for c in constraints]
    result = solve_requirements(
        target,
        [(c.label, candidates) for c, candidates in zip(constraints, candidate_sets, strict=True)],
        priority=priority,
    )
    if isinstance(result, Solution) and constraints:
        allocated = {stat: result.spread.points_for(stat) for stat in StatKey}
        return replace(result, alternatives=_alternatives_for(constraints, allocated))
    return result


def solve_requirements(
    target: BuildTarget,
    requirements: Sequence[tuple[str, tuple[Requirement, ...]]],
    *,
    priority: AllocationPriority | None = None,
) -> SolverResult:
    """제약마다 이미 만든 배분안 집합을 받아 조합·잔여 배분·충돌 분석을 한다.

    `solve()` 의 뒷부분이다. 판정(이 배분이면 버티는가)을 다른 엔진이 하는 호출자를 위해
    따로 열었다 — 파티 빌더는 특성·메가·필드까지 아는 대면 엔진으로 판정하고, 조합 탐색
    (ADR-017)과 잔여 배분(규칙 4)은 여기 것을 그대로 쓴다 (ADR-032).

    `requirements` 는 (제약 이름, 그 제약을 만족하는 배분안들) 이다. 배분안이 없으면
    그 제약은 불가능이다.
    """
    if not requirements:
        allocated, extra = _allocate_residual(target, {}, priority)
        return Solution(spread=_spread_from(allocated), justifications=extra)

    labels = [label for label, _ in requirements]
    candidate_sets = [candidates for _, candidates in requirements]

    impossible = tuple(label for label, candidates in requirements if not candidates)
    per_constraint = {
        label: _minimum_total(candidates) for label, candidates in requirements if candidates
    }

    if not impossible:
        best = _best_combination(candidate_sets)
        if best is not None:
            merged, justifications, _ = best
            allocated, extra = _allocate_residual(target, merged, priority)
            return Solution(
                spread=_spread_from(allocated),
                justifications=justifications + extra,
            )

    return Infeasible(
        budget=MAX_TOTAL_POINTS,
        per_constraint_points=per_constraint,
        impossible=impossible,
        options=_maximal_options(labels, candidate_sets),
    )


def _maximal_options(
    labels: Sequence[str],
    candidate_sets: Sequence[tuple[Requirement, ...]],
) -> tuple[Option, ...]:
    """만족 가능한 **최대** 부분집합들. 무엇을 얻고 무엇을 포기하는지 보여준다 (③번).

    부분집합이 또 다른 선택지에 포함되면 버린다 — 더 많이 만족하는 안이 있는데
    굳이 적게 만족하는 안을 보여줄 이유가 없다.
    """
    indices = range(len(labels))
    found: list[tuple[frozenset[int], Option]] = []

    for size in range(len(labels) - 1, 0, -1):
        for subset in combinations(indices, size):
            key = frozenset(subset)
            if any(key < existing for existing, _ in found):
                continue
            if any(not candidate_sets[i] for i in subset):
                continue
            best = _best_combination([candidate_sets[i] for i in subset])
            if best is None:
                continue
            merged, justifications, _ = best
            found.append(
                (
                    key,
                    Option(
                        satisfied=tuple(labels[i] for i in subset),
                        dropped=tuple(labels[i] for i in indices if i not in key),
                        spread=_spread_from(merged),
                        justifications=justifications,
                    ),
                )
            )
    return tuple(option for _, option in found)
