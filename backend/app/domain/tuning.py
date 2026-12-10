"""내 샘플 후보 — 목표를 만족하는 성격·도구·노력치 (ADR-029 B-2, ADR-032).

사용자가 위협 목록에서 고른 목표 — "이 샘플의 이 기술을 버틴다", "이 샘플을 이 기술로 확정 n타",
"이 샘플을 추월한다" — 를 모두 만족하는 내 샘플을 여러 개 찾는다.

**판정과 탐색을 나눈다 (ADR-032).**

- 판정: "이 배분이면 버티는가"는 대면 엔진(`matchup.evaluate_base`)이 한다. 위협 목록 화면과
  같은 엔진이라 특성(위협·스카이스킨·멀티스케일…)·메가진화·날씨·필드·도구가 그대로 반영되고,
  화면의 숫자와 후보의 근거가 어긋나지 않는다.
- 탐색: 스탯당 0~32 를 **선형 스캔**한다 (CLAUDE.md 5-4 규칙 2, ADR-008). 판정은 포인트가
  아니라 대면 엔진이 낸 최종 결과로 한다 (규칙 3).
- 조합·잔여 배분·충돌 분석: 솔버(`ev_solver.solve_requirements`)를 그대로 쓴다 (ADR-017, 규칙 4·5).
- 검증: 조합한 최종 배분을 대면 엔진으로 **다시** 판정한다. 목표마다 따로 스캔할 때는 다른 스탯이
  0 이었으므로, 스피드가 바뀌어 날씨 발동 순서가 뒤집히는 식의 상호작용이 있으면 여기서 걸린다.
  걸린 후보는 버리고 개수를 알린다 — 근사치를 정답인 척 내놓지 않는다 (규칙 5).

목표는 **기본 줄**에서만 만족시킨다 (2026-12-10 사용자 결정). 반대 상태 줄(동속 순서·등장 특성 꺼짐·
발동 시·블레이드폼)에서 성립하는지는 후보마다 따로 표시한다.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from enum import Enum
from typing import Final

from app.domain.constants import MAX_POINTS_PER_STAT, MIN_POINTS_PER_STAT
from app.domain.effort import EffortSpread
from app.domain.ev_solver import (
    AllocationPriority,
    BuildTarget,
    Infeasible,
    Justification,
    Option,
    Requirement,
    Solution,
    solve_requirements,
)
from app.domain.exceptions import InvalidGoal
from app.domain.items import ItemEffect
from app.domain.matchup import (
    AttackLine,
    BattleBuild,
    MatchupContext,
    Scenario,
    ScenarioKind,
    evaluate,
    evaluate_base,
)
from app.domain.models import MoveCategory
from app.domain.movedex import MoveEntry
from app.domain.nature import NatureModifier, NatureSpec, StatKey
from app.domain.pokedex import PokemonSpec
from app.domain.speed import TurnOrder

#: 후보를 몇 묶음까지 돌려주는가. 화면이 한눈에 비교할 수 있는 수 (ADR-032).
MAX_CANDIDATES: Final[int] = 5
#: 후보가 없을 때 "가장 가까운 안"을 몇 개까지 돌려주는가.
MAX_CLOSEST: Final[int] = 3

_POINT_RANGE: Final[range] = range(MIN_POINTS_PER_STAT, MAX_POINTS_PER_STAT + 1)
_OFFENSIVE: Final[Mapping[MoveCategory, StatKey]] = {
    MoveCategory.PHYSICAL: StatKey.ATTACK,
    MoveCategory.SPECIAL: StatKey.SP_ATTACK,
}
_DEFENSIVE: Final[Mapping[MoveCategory, StatKey]] = {
    MoveCategory.PHYSICAL: StatKey.DEFENSE,
    MoveCategory.SPECIAL: StatKey.SP_DEFENSE,
}
_FIELDS: Final[Mapping[StatKey, str]] = {
    StatKey.HP: "hp",
    StatKey.ATTACK: "attack",
    StatKey.DEFENSE: "defense",
    StatKey.SP_ATTACK: "sp_attack",
    StatKey.SP_DEFENSE: "sp_defense",
    StatKey.SPEED: "speed",
}
_PRIORITY_STATS: Final[Mapping[AllocationPriority, tuple[StatKey, ...]]] = {
    AllocationPriority.PHYSICAL_OFFENSE: (StatKey.ATTACK,),
    AllocationPriority.SPECIAL_OFFENSE: (StatKey.SP_ATTACK,),
    AllocationPriority.PHYSICAL_BULK: (StatKey.DEFENSE,),
    AllocationPriority.SPECIAL_BULK: (StatKey.SP_DEFENSE,),
    AllocationPriority.SPEED: (StatKey.SPEED,),
}


# ---------------------------------------------------------------------------
# 입력
# ---------------------------------------------------------------------------


class GoalKind(Enum):
    SURVIVE = "survive"
    KNOCKOUT = "knockout"
    OUTSPEED = "outspeed"


@dataclass(frozen=True)
class Goal:
    """목표 하나. 상대는 위협 목록의 **샘플 한 줄**이다 (2026-12-10 사용자 결정).

    - SURVIVE: 상대의 `move` 를 `hits` 번 맞아도 쓰러지지 않는다 (최고 roll 기준)
    - KNOCKOUT: 내 `move` 로 상대를 확정 `hits` 타 (최저 roll 기준)
    - OUTSPEED: 기본 줄에서 내가 먼저 움직인다. 동속은 추월이 아니다
    """

    label: str
    kind: GoalKind
    opponent: BattleBuild
    move: MoveEntry | None = None
    hits: int = 1

    def __post_init__(self) -> None:
        if self.kind is GoalKind.OUTSPEED:
            if self.move is not None:
                raise InvalidGoal(f"{self.label}: 추월 목표에는 기술이 없다")
            return
        if self.move is None:
            raise InvalidGoal(f"{self.label}: 버티기·확정타 목표에는 기술이 필요하다")
        if not self.move.is_damaging:
            raise InvalidGoal(f"{self.label}: 공격 기술이 아니다 ({self.move.move_id})")
        if self.hits < 1:
            raise InvalidGoal(f"{self.label}: 타수는 1 이상이다 (받은 값 {self.hits})")


@dataclass(frozen=True)
class ItemOption:
    """후보로 시험할 도구. 메가스톤이면 `mega` 에 그 메가 폼을 넣는다 (ADR-031).

    메가스톤이 아닌 도구를 고르면 메가진화 없이 계산된다 — 같은 포켓몬이라도 폼이 바뀐다.
    """

    item_id: str | None
    effect: ItemEffect | None
    mega: PokemonSpec | None = None


# ---------------------------------------------------------------------------
# 출력
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GoalCheck:
    """최종 배분으로 기본 줄에서 다시 판정한 결과. 화면의 근거 문장이다."""

    goal_label: str
    satisfied: bool
    detail: str


@dataclass(frozen=True)
class RowCheck:
    """반대 상태 줄에서도 목표가 성립하는가. 기본 줄이 아니므로 후보 조건이 아니다."""

    goal_label: str
    kind: ScenarioKind
    side: int | None
    ability: str | None
    satisfied: bool


@dataclass(frozen=True)
class SampleCandidate:
    """후보 하나. 같은 성격·배분·판정 결과를 내는 도구는 한 묶음으로 모은다.

    `required_points` 는 목표에 든 포인트(잔여 배분 전)다. 적을수록 자유롭다.
    """

    nature: NatureSpec
    items: tuple[ItemOption, ...]
    spread: EffortSpread
    required_points: int
    justifications: tuple[Justification, ...]
    checks: tuple[GoalCheck, ...]
    rows: tuple[RowCheck, ...]


@dataclass(frozen=True)
class ClosestOption:
    """모든 목표를 함께 만족하는 후보가 없을 때, 가장 많이 만족하는 안."""

    nature: NatureSpec
    item: ItemOption
    option: Option


@dataclass(frozen=True)
class CandidateSearch:
    candidates: tuple[SampleCandidate, ...]
    #: 어떤 성격·도구로도 혼자서조차 만족할 수 없는 목표
    impossible: tuple[str, ...]
    closest: tuple[ClosestOption, ...]
    #: 목표별 스캔에서는 통과했지만 최종 배분 검증에서 떨어진 (성격, 도구) 조합 수
    rejected_by_verification: int


# ---------------------------------------------------------------------------
# 판정
# ---------------------------------------------------------------------------


def _spread(points: Mapping[StatKey, int]) -> EffortSpread:
    return EffortSpread(**{_FIELDS[stat]: value for stat, value in points.items()})


def judge(
    context: MatchupContext, me: BattleBuild, goal: Goal
) -> tuple[bool, str, Scenario, AttackLine | None]:
    """기본 줄에서 목표가 성립하는가와 근거 문장. 탐색·검증이 모두 이 함수 하나로 판정한다."""
    if goal.kind is GoalKind.SURVIVE:
        assert goal.move is not None
        scenario = evaluate_base(
            context, replace(me, moves=()), replace(goal.opponent, moves=(goal.move,))
        )
        (line,) = scenario.theirs
        return _survives(line, goal.hits), _attack_detail(line, "최대"), scenario, line
    if goal.kind is GoalKind.KNOCKOUT:
        assert goal.move is not None
        scenario = evaluate_base(
            context, replace(me, moves=(goal.move,)), replace(goal.opponent, moves=())
        )
        (line,) = scenario.mine
        return _knocks_out(line, goal.hits), _attack_detail(line, "최소"), scenario, line
    scenario = evaluate_base(context, replace(me, moves=()), replace(goal.opponent, moves=()))
    detail = f"스피드 {scenario.my_speed} 대 {scenario.their_speed}"
    return scenario.order is TurnOrder.FASTER, detail, scenario, None


def _survives(line: AttackLine, hits: int) -> bool:
    """최고 roll 로도 `hits` 번 안에 쓰러지지 않는다. 무효면 버틴다."""
    fastest = line.knockout.hits_min
    return fastest is None or fastest > hits


def _knocks_out(line: AttackLine, hits: int) -> bool:
    """최저 roll 로도 `hits` 번 안에 쓰러뜨린다."""
    slowest = line.knockout.hits_max
    return slowest is not None and slowest <= hits


def _attack_detail(line: AttackLine, roll: str) -> str:
    percent = line.max_percent if roll == "최대" else line.min_percent
    return f"{roll} {percent:.1f}% — {line.knockout.summary}"


def _scenario_holds(goal: Goal, scenario: Scenario) -> bool:
    if goal.kind is GoalKind.OUTSPEED:
        return scenario.order is TurnOrder.FASTER
    if goal.kind is GoalKind.SURVIVE:
        (line,) = scenario.theirs
        return _survives(line, goal.hits)
    (line,) = scenario.mine
    return _knocks_out(line, goal.hits)


# ---------------------------------------------------------------------------
# 목표별 최소 배분 (선형 스캔)
# ---------------------------------------------------------------------------


def _single_axis(
    context: MatchupContext, me: BattleBuild, goal: Goal, stat: StatKey
) -> tuple[Requirement, ...]:
    """한 스탯만 올리면 되는 목표 (확정타·추월). 처음 성립하는 포인트가 최소다."""
    for points in _POINT_RANGE:
        ok, detail, _, _ = judge(context, replace(me, spread=_spread({stat: points})), goal)
        if ok:
            return (
                Requirement(
                    points={stat: points},
                    justifications=(Justification(stat, points, goal.label, detail),),
                ),
            )
    return ()


def _survive_frontier(
    context: MatchupContext, me: BattleBuild, goal: Goal, defense: StatKey
) -> tuple[Requirement, ...]:
    """HP × 방어(특방) 파레토 전선. 솔버의 `_survive_candidates` 와 같은 가지치기다.

    HP 를 하나씩 올리며, 성립하는 가장 적은 방어 포인트를 찾는다. 다음 HP 에서는 그보다
    적은 방어만 본다 — 그 이상은 이미 지배당한 안이다.
    """
    frontier: list[Requirement] = []
    best_defense = MAX_POINTS_PER_STAT + 1
    for hp_points in _POINT_RANGE:
        for defense_points in range(MIN_POINTS_PER_STAT, best_defense):
            spread = _spread({StatKey.HP: hp_points, defense: defense_points})
            ok, detail, _, _ = judge(context, replace(me, spread=spread), goal)
            if not ok:
                continue
            points: dict[StatKey, int] = {}
            justifications: list[Justification] = []
            if hp_points:
                points[StatKey.HP] = hp_points
                justifications.append(Justification(StatKey.HP, hp_points, goal.label, detail))
            if defense_points:
                points[defense] = defense_points
                justifications.append(Justification(defense, defense_points, goal.label, detail))
            if not justifications:
                justifications.append(Justification(StatKey.HP, 0, goal.label, detail))
            frontier.append(Requirement(points=points, justifications=tuple(justifications)))
            best_defense = defense_points
            break
        if best_defense == MIN_POINTS_PER_STAT:
            break
    return tuple(frontier)


def requirements_for(
    context: MatchupContext, me: BattleBuild, goal: Goal
) -> tuple[Requirement, ...]:
    """목표 하나를 만족하는 최소 배분안들. 없으면 빈 튜플 (그 성격·도구로는 불가능)."""
    if goal.kind is GoalKind.OUTSPEED:
        return _single_axis(context, me, goal, StatKey.SPEED)
    assert goal.move is not None
    category = goal.move.category
    if goal.kind is GoalKind.KNOCKOUT:
        return _single_axis(context, me, goal, _OFFENSIVE[category])
    return _survive_frontier(context, me, goal, _DEFENSIVE[category])


# ---------------------------------------------------------------------------
# 성격 × 도구
# ---------------------------------------------------------------------------


def _relevant_stats(
    goals: Sequence[Goal], priority: AllocationPriority | None
) -> frozenset[StatKey]:
    """성격이 결과를 바꿀 수 있는 스탯. 스피드는 날씨 발동 순서에 닿으므로 항상 넣는다."""
    stats = {StatKey.SPEED}
    for goal in goals:
        if goal.move is None:
            continue
        table = _OFFENSIVE if goal.kind is GoalKind.KNOCKOUT else _DEFENSIVE
        stats.add(table[goal.move.category])
    if priority is not None:
        stats.update(_PRIORITY_STATS[priority])
    return frozenset(stats)


def distinct_natures(
    natures: Sequence[NatureSpec], relevant: frozenset[StatKey]
) -> tuple[NatureSpec, ...]:
    """관련 스탯에 같은 보정을 주는 성격은 하나만 남긴다. 먼저 온 것(메타 순)이 대표다.

    예: 공격·스피드만 보면 노력·성실·수줍음… 같은 무보정과, 특공만 내리는 성격이 아닌 한
    올리고 내리는 스탯이 관련 없는 성격은 모두 같은 결과를 낸다.
    """
    seen: set[tuple[tuple[StatKey, NatureModifier], ...]] = set()
    kept: list[NatureSpec] = []
    for nature in natures:
        signature = tuple(
            sorted(
                (
                    (stat, modifier)
                    for stat, modifier in nature.modifiers().items()
                    if stat in relevant
                ),
                key=lambda pair: pair[0].value,
            )
        )
        if signature in seen:
            continue
        seen.add(signature)
        kept.append(nature)
    return tuple(kept)


def _target(me: BattleBuild) -> BuildTarget:
    spec = me.battle_spec
    return BuildTarget(
        base_stats=spec.base_stats, natures=dict(me.nature.modifiers()), types=spec.types
    )


def _required_total(justifications: Sequence[Justification]) -> int:
    by_stat: dict[StatKey, int] = {}
    for justification in justifications:
        by_stat[justification.stat] = max(by_stat.get(justification.stat, 0), justification.points)
    return sum(by_stat.values())


@dataclass(frozen=True)
class _Found:
    nature_order: int
    item_order: int
    nature: NatureSpec
    item: ItemOption
    build: BattleBuild
    minimal: Solution


def _verify(
    context: MatchupContext, build: BattleBuild, goals: Sequence[Goal]
) -> tuple[tuple[GoalCheck, ...], tuple[RowCheck, ...]]:
    checks: list[GoalCheck] = []
    rows: list[RowCheck] = []
    for goal in goals:
        ok, detail, _, _ = judge(context, build, goal)
        checks.append(GoalCheck(goal.label, ok, detail))
        me, them = _sides(build, goal)
        for scenario in evaluate(context, me, them).scenarios[1:]:
            rows.append(
                RowCheck(
                    goal_label=goal.label,
                    kind=scenario.kind,
                    side=scenario.side,
                    ability=scenario.ability,
                    satisfied=_scenario_holds(goal, scenario),
                )
            )
    return tuple(checks), tuple(rows)


def _sides(build: BattleBuild, goal: Goal) -> tuple[BattleBuild, BattleBuild]:
    if goal.kind is GoalKind.SURVIVE:
        assert goal.move is not None
        return replace(build, moves=()), replace(goal.opponent, moves=(goal.move,))
    if goal.kind is GoalKind.KNOCKOUT:
        assert goal.move is not None
        return replace(build, moves=(goal.move,)), replace(goal.opponent, moves=())
    return replace(build, moves=()), replace(goal.opponent, moves=())


def search(
    context: MatchupContext,
    template: BattleBuild,
    goals: Sequence[Goal],
    *,
    natures: Sequence[NatureSpec],
    items: Sequence[ItemOption],
    priority: AllocationPriority | None = None,
    limit: int = MAX_CANDIDATES,
) -> CandidateSearch:
    """성격 × 도구마다 목표를 만족하는 최소 배분을 찾고, 검증을 통과한 후보를 돌려준다.

    `template` 의 포켓몬·특성·기술은 그대로 쓰고, 성격·도구·노력치만 바꾼다
    (2026-12-10 사용자 결정: 후보 축은 성격 × 도구).
    `natures`·`items` 는 호출자가 정한 순서(메타 채용률 순)이고, 같은 배분이면 앞선 것이
    먼저 나온다. 조합의 채용률 곱으로 정렬하지 않는다 — 확률처럼 보이기 때문이다 (ADR-029).
    """
    labels = [goal.label for goal in goals]
    if len(set(labels)) != len(labels):
        raise InvalidGoal("목표 이름이 겹친다. 근거 문장이 어느 목표 것인지 구분할 수 없다")

    found: list[_Found] = []
    infeasible: list[tuple[int, int, NatureSpec, ItemOption, Infeasible]] = []
    possible_somewhere: set[str] = set()

    for nature_order, nature in enumerate(
        distinct_natures(natures, _relevant_stats(goals, priority))
    ):
        for item_order, item in enumerate(items):
            build = replace(template, nature=nature, item=item.effect, mega=item.mega)
            sets = [(goal.label, requirements_for(context, build, goal)) for goal in goals]
            possible_somewhere.update(label for label, reqs in sets if reqs)
            result = solve_requirements(_target(build), sets)
            if isinstance(result, Solution):
                found.append(_Found(nature_order, item_order, nature, item, build, result))
            else:
                infeasible.append((nature_order, item_order, nature, item, result))

    found.sort(
        key=lambda f: (_required_total(f.minimal.justifications), f.nature_order, f.item_order)
    )
    candidates, rejected = _finalize(context, found, goals, priority, limit)
    impossible = tuple(label for label in labels if label not in possible_somewhere)
    closest = () if candidates else _closest(infeasible)
    return CandidateSearch(
        candidates=candidates,
        impossible=impossible,
        closest=closest,
        rejected_by_verification=rejected,
    )


def _finalize(
    context: MatchupContext,
    found: Sequence[_Found],
    goals: Sequence[Goal],
    priority: AllocationPriority | None,
    limit: int,
) -> tuple[tuple[SampleCandidate, ...], int]:
    """앞에서부터 잔여 배분·검증을 하고, 같은 결과를 내는 도구를 한 묶음으로 모은다."""
    groups: dict[tuple[object, ...], SampleCandidate] = {}
    rejected = 0
    for item in found:
        solution = item.minimal
        if priority is not None:
            sets = [(goal.label, requirements_for(context, item.build, goal)) for goal in goals]
            prioritized = solve_requirements(_target(item.build), sets, priority=priority)
            assert isinstance(prioritized, Solution)  # 최소해가 있으면 잔여 배분도 있다
            solution = prioritized
        final = replace(item.build, spread=solution.spread)
        checks, rows = _verify(context, final, goals)
        if not all(check.satisfied for check in checks):
            rejected += 1
            continue
        key = (item.nature.name, solution.spread, checks, rows)
        existing = groups.get(key)
        if existing is not None:
            groups[key] = replace(existing, items=(*existing.items, item.item))
            continue
        if len(groups) >= limit:
            continue
        groups[key] = SampleCandidate(
            nature=item.nature,
            items=(item.item,),
            spread=solution.spread,
            required_points=_required_total(item.minimal.justifications),
            justifications=solution.justifications,
            checks=checks,
            rows=rows,
        )
    return tuple(groups.values()), rejected


def _closest(
    infeasible: Sequence[tuple[int, int, NatureSpec, ItemOption, Infeasible]],
) -> tuple[ClosestOption, ...]:
    """가장 많은 목표를 함께 만족하는 안. 같으면 포인트가 적은 것, 그다음 메타 순."""
    ranked: list[tuple[tuple[int, int, int, int], ClosestOption]] = []
    for nature_order, item_order, nature, item, result in infeasible:
        for option in result.options:
            key = (-len(option.satisfied), option.spread.total, nature_order, item_order)
            ranked.append((key, ClosestOption(nature=nature, item=item, option=option)))
    ranked.sort(key=lambda pair: pair[0])
    unique: list[ClosestOption] = []
    seen: set[tuple[str, ...]] = set()
    for _, closest in ranked:
        if closest.option.satisfied in seen:
            continue
        seen.add(closest.option.satisfied)
        unique.append(closest)
        if len(unique) >= MAX_CLOSEST:
            break
    return tuple(unique)
