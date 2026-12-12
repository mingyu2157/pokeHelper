"""파티 약점과 동료 후보 (ADR-029 B-3, ADR-033).

파티원마다 메타 상대와 대면을 계산해 **파티 약점**을 찾고, 그 약점을 받아주는 **동료 후보**를
판정한다. 대면 계산은 전부 `matchup` 이 하고, 이 모듈은 그 결과를 이김/짐/갈림으로 읽는다.

**약점 (2026-12-10 사용자 결정)** — 상대 포켓몬 하나에 대해

- 대면 약점: 그 상대를 확실히 이기는 파티원이 없다.
- 돌파 약점: 모든 파티원이 그 상대를 확정 `WALL_HITS` 타 이상 걸려야 잡는다(또는 못 잡는다).

파티원마다 상대의 합성 샘플 중 **가장 위협적인 샘플**(`matchup.threat_key`, 위협 목록과 같은 기준)로
판정한다.

**받아주기 (2026-12-10 사용자 결정 — 둘 다 보여준다)**

- 대면: 첫 턴에 막 마주쳤을 때 이긴다 (`evaluate_base`).
- 교체: 교체로 들어와 상대 기술 중 가장 아픈 것을 최고 roll 로 한 번 맞고, 남은 HP 로 이긴다
  (`evaluate_switch_in`).

**이김/짐 판정은 보수적이다.** 내 타수는 최저 roll(확정), 상대 타수는
최고 roll(가장 빠른 경우)로 센다. 어느 쪽도 확실하지 않으면 '갈림'이다 —
난수나 동속에 맡기는 대면을 이긴다고 말하지 않는다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Final

from app.domain.exceptions import InvalidParty
from app.domain.matchup import (
    UNREACHABLE_HITS,
    AttackLine,
    BattleBuild,
    MatchupContext,
    Scenario,
    SwitchIn,
    best_hits,
    evaluate_base,
    evaluate_switch_in,
    threat_key,
)
from app.domain.speed import TurnOrder

#: 내가 확정 이 타수 이상 걸리면(또는 못 잡으면) '돌파 불가'다 (2026-12-10 사용자 결정).
WALL_HITS: Final[int] = 3


class Outcome(Enum):
    WIN = "win"
    LOSE = "lose"
    CONTESTED = "contested"


def fastest_hits(lines: tuple[AttackLine, ...]) -> int:
    """가장 운이 좋을 때(최고 roll) 쓰러뜨리는 타수. 못 쓰러뜨리면 UNREACHABLE_HITS."""
    hits = [line.knockout.hits_min for line in lines if line.knockout.hits_min is not None]
    return min(hits, default=UNREACHABLE_HITS)


def duel_outcome(scenario: Scenario) -> Outcome:
    """한 줄을 이김/짐/갈림으로 읽는다.

    - 이김: 내 확정 타수가 상대의 가장 빠른 타수보다 적다. 같으면 내가 빨라야 한다.
    - 짐: 상대 확정 타수가 내 가장 빠른 타수보다 적다. 같으면 상대가 빨라야 한다.
    - 그 밖(난수·동속에 달림, 둘 다 못 잡음)은 갈림.

    확정 ≥ 가장 빠름이므로 이김과 짐은 동시에 성립하지 않는다.
    """
    mine_sure, theirs_sure = best_hits(scenario.mine), best_hits(scenario.theirs)
    mine_fast, theirs_fast = fastest_hits(scenario.mine), fastest_hits(scenario.theirs)
    if mine_sure != UNREACHABLE_HITS and (
        mine_sure < theirs_fast or (mine_sure == theirs_fast and scenario.order is TurnOrder.FASTER)
    ):
        return Outcome.WIN
    if theirs_sure != UNREACHABLE_HITS and (
        theirs_sure < mine_fast or (theirs_sure == mine_fast and scenario.order is TurnOrder.SLOWER)
    ):
        return Outcome.LOSE
    return Outcome.CONTESTED


def is_walled(scenario: Scenario) -> bool:
    """내가 상대를 확정 `WALL_HITS` 타 안에 잡지 못한다."""
    return best_hits(scenario.mine) >= WALL_HITS


def switch_outcome(switch: SwitchIn) -> Outcome:
    """교체로 받은 뒤의 대면. 받는 한 방에 쓰러지면 짐이다."""
    if switch.remaining == 0:
        return Outcome.LOSE
    return duel_outcome(switch.duel)


# ---------------------------------------------------------------------------
# 파티 약점
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MemberCheck:
    """파티원 하나 대 상대 하나. `sample` 은 이 파티원에게 가장 위협적인 상대 샘플의 번호다."""

    member: int
    sample: int
    scenario: Scenario
    outcome: Outcome
    walled: bool


@dataclass(frozen=True)
class OpponentAssessment:
    """상대 포켓몬 하나에 대한 파티 전체의 판정.

    `sample` 은 파티원별 대표 샘플 중 가장 위협적인 것 — 동료 후보를 이 샘플로 판정한다.
    """

    checks: tuple[MemberCheck, ...]
    sample: int

    @property
    def face_weakness(self) -> bool:
        return all(check.outcome is not Outcome.WIN for check in self.checks)

    @property
    def break_weakness(self) -> bool:
        return all(check.walled for check in self.checks)

    @property
    def is_weakness(self) -> bool:
        return self.face_weakness or self.break_weakness


def assess_opponent(
    context: MatchupContext, party: Sequence[BattleBuild], samples: Sequence[BattleBuild]
) -> OpponentAssessment:
    """파티원마다 상대 샘플 전부와 대면해 가장 위협적인 샘플로 판정한다.

    위협도가 같으면 앞의 샘플(합성 순서 = 채용률 곱 순)을 고른다.
    """
    if not party:
        raise InvalidParty("파티원이 한 마리 이상 있어야 한다")
    if not samples:
        raise InvalidParty("상대 샘플이 한 개 이상 있어야 한다")

    checks: list[MemberCheck] = []
    for member_index, member in enumerate(party):
        scenarios = [evaluate_base(context, member, sample) for sample in samples]
        worst = min(range(len(scenarios)), key=lambda i: threat_key(scenarios[i]))
        scenario = scenarios[worst]
        checks.append(
            MemberCheck(
                member=member_index,
                sample=worst,
                scenario=scenario,
                outcome=duel_outcome(scenario),
                walled=is_walled(scenario),
            )
        )
    representative = min(checks, key=lambda check: threat_key(check.scenario))
    return OpponentAssessment(checks=tuple(checks), sample=representative.sample)


# ---------------------------------------------------------------------------
# 동료 후보
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CoverCheck:
    """동료 샘플 하나 대 약점 하나. 대면과 교체를 따로 판정한다."""

    face: Outcome
    face_scenario: Scenario
    switch_in: Outcome
    switch: SwitchIn

    @property
    def covers(self) -> bool:
        return self.face is Outcome.WIN or self.switch_in is Outcome.WIN


def check_cover(context: MatchupContext, candidate: BattleBuild, threat: BattleBuild) -> CoverCheck:
    face_scenario = evaluate_base(context, candidate, threat)
    switch = evaluate_switch_in(context, candidate, threat)
    return CoverCheck(
        face=duel_outcome(face_scenario),
        face_scenario=face_scenario,
        switch_in=switch_outcome(switch),
        switch=switch,
    )


@dataclass(frozen=True)
class TeammateFit:
    """동료 포켓몬 하나의 가장 잘 받아주는 샘플. `checks` 는 약점 순서다."""

    sample: int
    checks: tuple[CoverCheck, ...]

    @property
    def covered(self) -> int:
        return sum(1 for check in self.checks if check.covers)

    @property
    def switch_wins(self) -> int:
        return sum(1 for check in self.checks if check.switch_in is Outcome.WIN)

    @property
    def face_wins(self) -> int:
        return sum(1 for check in self.checks if check.face is Outcome.WIN)

    def key(self) -> tuple[int, int, int]:
        """작을수록 좋다 — 받아주는 약점 수, 교체로 이기는 수, 대면으로 이기는 수 순."""
        return (-self.covered, -self.switch_wins, -self.face_wins)


def ranked_fits(
    context: MatchupContext, samples: Sequence[BattleBuild], threats: Sequence[BattleBuild]
) -> tuple[TeammateFit, ...]:
    """동료 샘플마다 약점 전부를 판정하고, 잘 받아주는 순으로 전부 돌려준다.

    같으면 앞의 샘플(채용률 곱 순)이 앞선다 — 안정 정렬이다. 첫 번째가 대표 샘플이고,
    나머지는 화면의 "다른 샘플 보기"가 된다 (2026-12-12 사용자 결정).
    """
    if not samples:
        raise InvalidParty("동료 샘플이 한 개 이상 있어야 한다")
    fits = [
        TeammateFit(
            sample=index,
            checks=tuple(check_cover(context, sample, threat) for threat in threats),
        )
        for index, sample in enumerate(samples)
    ]
    return tuple(sorted(fits, key=lambda fit: fit.key()))


def best_fit(
    context: MatchupContext, samples: Sequence[BattleBuild], threats: Sequence[BattleBuild]
) -> TeammateFit:
    """가장 잘 받아주는 샘플 — `ranked_fits` 의 첫 번째. 같으면 앞의 샘플을 고른다."""
    return ranked_fits(context, samples, threats)[0]
