"""파티 빌더 — 위협 목록 요청·응답 스키마 (ADR-029 B-1).

★ 메타 스키마와 같은 라이선스 장치를 쓴다 (`schemas/meta.py` 머리말) ★
- `attributions` 에 기본값이 없다. 출처 표기를 빠뜨린 응답은 만들어지지 않는다.
- 원본 통계는 **샘플을 설명하는 데 필요한 만큼만** 싣는다 — 각 항목의 채용률.
- 합성 샘플의 **조합 확률은 싣지 않는다.** 메타가 결합 분포를 주지 않으므로 그런 숫자는
  없다 (ADR-029 "포기한 것", CLAUDE.md 1-3).
"""

from __future__ import annotations

from typing import Final, Literal

from pydantic import BaseModel, Field

from app.schemas.ev_tune import JustificationOut
from app.schemas.meta import MAX_ENTRY_LIMIT, AttributionOut, BattleFormat, SnapshotOut

#: 위협 목록이 기본으로 보는 상대 수. 활성 스냅샷이 주는 상위 50 전부다 (ADR-029).
DEFAULT_OPPONENT_LIMIT: Final[int] = 50
MAX_MOVES: Final[int] = 4

ScenarioKindOut = Literal[
    "base", "speed_tie_order", "entry_off", "later_on", "blade_defense", "switch_in"
]
SideOut = Literal["me", "them"]
OrderOut = Literal["faster", "slower", "tie"]
OutcomeOut = Literal["win", "lose", "contested"]
StatKeyOut = Literal["hp", "attack", "defense", "sp_attack", "sp_defense", "speed"]
MoveCategoryOut = Literal["physical", "special", "status"]


class SpreadIn(BaseModel):
    """노력치 배분 (챔피언스 포인트, CLAUDE.md 5-0). 검증은 도메인 `effort.validate()` 가 한다."""

    hp: int = Field(default=0, ge=0)
    attack: int = Field(default=0, ge=0)
    defense: int = Field(default=0, ge=0)
    sp_attack: int = Field(default=0, ge=0)
    sp_defense: int = Field(default=0, ge=0)
    speed: int = Field(default=0, ge=0)


class BuildIn(BaseModel):
    """내 샘플. 포켓몬은 기본 폼으로 고르고, 메가스톤을 들면 메가 폼으로 계산한다 (ADR-031)."""

    pokemon_id: str
    item: str | None = None
    ability: str = Field(description="등장 폼의 특성 id (예: intimidate)")
    nature: str
    spread: SpreadIn
    moves: list[str] = Field(min_length=1, max_length=MAX_MOVES)


class BuildDraftOut(BaseModel):
    """작성 중인 내 샘플. 메타에 없는 포켓몬은 기술이 비어 있을 수 있다 — 계산 요청(`BuildIn`)은
    기술이 1개 이상이어야 받는다."""

    pokemon_id: str
    item: str | None = None
    ability: str
    nature: str
    spread: SpreadIn
    moves: list[str] = Field(max_length=MAX_MOVES)


class ThreatRequest(BaseModel):
    build: BuildIn
    format: BattleFormat = "Singles"
    limit: int = Field(
        default=DEFAULT_OPPONENT_LIMIT,
        ge=1,
        le=MAX_ENTRY_LIMIT,
        description=f"상대로 볼 메타 상위 포켓몬 수. 상한 {MAX_ENTRY_LIMIT}.",
    )


class NamedOptionOut(BaseModel):
    """id 와 한글명. 한글명이 없으면 null 이다 — 영문 id 를 대신 넣지 않는다."""

    option_id: str
    name_ko: str | None


class RatedOptionOut(NamedOptionOut):
    rate: float | None = Field(description="그 항목 하나의 채용률(%). 조합의 확률이 아니다.")


class SampleOut(BaseModel):
    """상대 합성 샘플 하나. 각 항목의 채용률을 따로 싣는다."""

    notation: str = Field(description="HABCDS 표기 (예: A32S32)")
    points: SpreadIn = Field(
        description="같은 배분의 포인트. 이 샘플을 후보 목표로 되돌려 보낼 때 쓴다"
    )
    spread_rate: float
    nature: RatedOptionOut
    item: RatedOptionOut | None
    ability: RatedOptionOut
    form: NamedOptionOut = Field(description="첫 턴에 싸우는 폼. 메가스톤을 들면 메가 폼이다.")


class AttackOut(BaseModel):
    """기술 하나의 결과. 퍼센트는 첫 타 기준이다 (멀티스케일 등은 첫 타만 다르다)."""

    move: NamedOptionOut
    move_type: str = Field(description="특성으로 바뀐 뒤의 타입 (스카이스킨이면 flying)")
    min_percent: float
    max_percent: float
    summary: str = Field(description="확정 n타 / 난수 1타 (x%) / 효과 없음")
    ohko_chance: float
    hits_min: int | None
    hits_max: int | None
    abilities: list[NamedOptionOut] = Field(description="이 결과에 영향을 준 특성")
    held_by: NamedOptionOut | None = Field(
        default=None,
        description="HP 가 가득일 때 쓰러질 공격을 HP 1 로 버티게 한 도구 (기합의띠). 확정타가 "
        "데미지 % 보다 늦게 나오는 이유다",
    )


class ScenarioOut(BaseModel):
    """한 줄. 기본 줄(base)과 반대 상태의 줄들 (ADR-030)."""

    kind: ScenarioKindOut
    label: str = Field(description="화면에 띄우는 줄 이름 (예: '독폭주 발동 시')")
    side: SideOut | None
    ability: NamedOptionOut | None
    weather: str
    terrain: str
    my_speed: int
    their_speed: int
    order: OrderOut = Field(description="내 기준. faster = 내가 먼저 움직인다")
    outcome: OutcomeOut = Field(
        description="이 줄의 대면 판정 (ADR-033). win = 확실히 이김, contested = 난수·동속에 달림"
    )
    mine: list[AttackOut]
    theirs: list[AttackOut]


class SampleThreatOut(BaseModel):
    sample: SampleOut
    commonly_active: list[NamedOptionOut] = Field(
        description="기본은 꺼 두지만 실전에서 거의 항상 켜지는 특성 (쟝고 독폭주 등). "
        "이 특성의 '발동 시' 줄을 강조한다 (ADR-030, 2026-12-10)."
    )
    scenarios: list[ScenarioOut]


class OpponentThreatOut(BaseModel):
    pokemon_id: str
    name_ko: str | None
    rank: int | None
    sample_count: int
    top: SampleThreatOut = Field(description="이 포켓몬의 샘플 중 가장 위협적인 것")


class MyBuildOut(BaseModel):
    form: NamedOptionOut
    speed: int = Field(description="첫 턴 폼의 스피드 실수치 (도구·특성 반영 전)")
    hp: int


class ThreatListOut(BaseModel):
    snapshot: SnapshotOut
    attributions: list[AttributionOut]
    assumptions: list[str] = Field(description="이 계산의 전제. 화면에 그대로 띄운다.")
    my_build: MyBuildOut
    opponents: list[OpponentThreatOut]


class ThreatDetailOut(BaseModel):
    snapshot: SnapshotOut
    attributions: list[AttributionOut]
    assumptions: list[str]
    my_build: MyBuildOut
    pokemon_id: str
    name_ko: str | None
    samples: list[SampleThreatOut]


class ChoiceOut(RatedOptionOut):
    """선택지. 메타에 없는 선택지는 rate 가 null 이다."""


class NatureChoiceOut(ChoiceOut):
    """성격 선택지. 올리고 내리는 능력치를 함께 싣는다 — 무보정이면 둘 다 null."""

    raised: StatKeyOut | None
    lowered: StatKeyOut | None


class MoveChoiceOut(ChoiceOut):
    """기술 선택지. 변화 기술·위력이 바뀌는 기술도 고를 수 있지만 데미지는 계산하지 않는다."""

    category: MoveCategoryOut
    move_type: str
    computed: bool = Field(description="데미지를 계산하는 기술인가")


class SpreadChoiceOut(BaseModel):
    notation: str
    points: SpreadIn
    rate: float | None


class BuildDefaultOut(BaseModel):
    """내 샘플의 기본값과 고를 수 있는 선택지.

    메타에 있으면 메타 1위 조합(2026-12-10 사용자 결정), 없으면 무보정·노력치 0·기술 비움이다
    (2026-12-12 사용자 결정). 어느 쪽인지 `has_meta` 와 `assumptions` 가 말한다.
    """

    snapshot: SnapshotOut
    attributions: list[AttributionOut]
    pokemon_id: str
    name_ko: str | None
    has_meta: bool = Field(description="활성 스냅샷의 메타 순위에 있는가")
    assumptions: list[str]
    build: BuildDraftOut
    abilities: list[ChoiceOut]
    items: list[ChoiceOut] = Field(
        description="지닐 수 있는 도구 전부. 메타 채용률 순, 채용률이 없으면 이름 순"
    )
    natures: list[NatureChoiceOut]
    moves: list[MoveChoiceOut] = Field(description="배울 수 있는 기술 전부 (채용률 순)")
    spreads: list[SpreadChoiceOut] = Field(description="메타 노력치 배분 (채용률 순)")


class PokemonChoiceOut(BaseModel):
    """빌더에서 고를 수 있는 포켓몬. 마스터 시드에서 오고, 수집 통계는 싣지 않는다."""

    pokemon_id: str
    name_ko: str | None


class PokemonListOut(BaseModel):
    pokemon: list[PokemonChoiceOut]


# ---------------------------------------------------------------------------
# 내 샘플 후보 (ADR-029 B-2, ADR-032)
# ---------------------------------------------------------------------------

#: 한 번에 거는 목표 수 상한. 탐색은 성격 × 도구 × 목표에 비례한다 (ADR-032 "되돌리는 조건").
MAX_GOALS: Final[int] = 6
#: 버티기·확정타 타수 상한. 그 이상은 첫 턴 판단이 아니다.
MAX_GOAL_HITS: Final[int] = 4

GoalKindIn = Literal["survive", "knockout", "outspeed"]
PriorityIn = Literal[
    "physical_offense", "special_offense", "physical_bulk", "special_bulk", "speed"
]


class OpponentIn(BaseModel):
    """목표의 상대 — 위협 목록의 **샘플 한 줄** (2026-12-10 사용자 결정)."""

    pokemon_id: str
    ability: str
    nature: str
    item: str | None = None
    spread: SpreadIn


class GoalIn(BaseModel):
    kind: GoalKindIn
    opponent: OpponentIn
    move: str | None = Field(
        default=None,
        description="survive 면 상대 기술, knockout 이면 내 기술. outspeed 는 비운다",
    )
    hits: int = Field(default=1, ge=1, le=MAX_GOAL_HITS)


class CandidateRequest(BaseModel):
    build: BuildIn = Field(description="포켓몬·특성·기술은 그대로 쓰고 성격·도구·노력치를 바꿔본다")
    goals: list[GoalIn] = Field(min_length=1, max_length=MAX_GOALS)
    priority: PriorityIn | None = Field(
        default=None, description="목표를 채우고 남은 포인트를 부을 곳. 없으면 남긴다"
    )
    format: BattleFormat = "Singles"


class GoalOut(BaseModel):
    label: str
    kind: GoalKindIn


class GoalCheckOut(BaseModel):
    goal: str
    satisfied: bool
    detail: str = Field(description="기본 줄에서 다시 판정한 근거 (예: 최대 63.9% — 확정 2타)")


class RowCheckOut(BaseModel):
    """반대 상태 줄에서도 성립하는가. 후보의 조건은 아니다 (기본 줄만, ADR-032)."""

    goal: str
    label: str
    satisfied: bool


class CandidateOut(BaseModel):
    nature: RatedOptionOut
    items: list[RatedOptionOut | None] = Field(
        description="결과가 같은 도구 묶음. null 은 도구 없음"
    )
    spread: SpreadIn
    notation: str
    required_points: int = Field(description="목표에 든 포인트 (잔여 배분 전)")
    remaining_points: int
    justifications: list[JustificationOut]
    checks: list[GoalCheckOut]
    rows: list[RowCheckOut]


class ClosestOut(BaseModel):
    """모든 목표를 함께 만족하는 후보가 없을 때 가장 많이 만족하는 안."""

    nature: RatedOptionOut
    item: RatedOptionOut | None
    notation: str
    satisfied: list[str]
    dropped: list[str]


class CandidatesOut(BaseModel):
    snapshot: SnapshotOut
    attributions: list[AttributionOut]
    assumptions: list[str]
    goals: list[GoalOut]
    candidates: list[CandidateOut]
    impossible: list[str] = Field(description="어떤 성격·도구로도 혼자서조차 만족할 수 없는 목표")
    closest: list[ClosestOut]
    rejected_by_verification: int = Field(
        description="목표별 계산은 통과했지만 최종 배분 재판정에서 떨어진 성격·도구 조합 수"
    )


# ---------------------------------------------------------------------------
# 파티 약점과 동료 후보 (ADR-029 B-3, ADR-033)
# ---------------------------------------------------------------------------

#: 파티 최대 인원.
MAX_PARTY: Final[int] = 6
#: 파티 약점을 찾을 때 기본으로 보는 메타 상위 수. 파티원 수에 비례해 계산이 늘어난다.
DEFAULT_PARTY_OPPONENT_LIMIT: Final[int] = 30


class PartyRequest(BaseModel):
    members: list[BuildIn] = Field(min_length=1, max_length=MAX_PARTY)
    format: BattleFormat = "Singles"
    limit: int = Field(
        default=DEFAULT_PARTY_OPPONENT_LIMIT,
        ge=1,
        le=MAX_ENTRY_LIMIT,
        description="약점을 찾을 메타 상위 포켓몬 수. 동료 후보도 이 범위에서 고른다.",
    )


class MemberCheckOut(BaseModel):
    """파티원 하나 대 상대 하나 — 그 파티원에게 가장 위협적인 샘플로 판정한다."""

    member: int = Field(description="요청 members 의 순서 (0부터)")
    outcome: OutcomeOut = Field(description="win = 확실히 이김, contested = 난수·동속에 달림")
    walled: bool = Field(description="확정 3타 이상 걸린다(또는 못 잡는다)")
    order: OrderOut
    sample: SampleOut
    mine: AttackOut | None = Field(description="내가 가장 빨리 잡는 기술")
    theirs: AttackOut | None = Field(description="상대가 가장 빨리 잡는 기술")


class WeaknessOut(BaseModel):
    pokemon_id: str
    name_ko: str | None
    rank: int | None
    face: bool = Field(description="대면 약점 — 확실히 이기는 파티원이 없다")
    wall: bool = Field(description="돌파 약점 — 모든 파티원이 확정 3타 이상 걸린다")
    sample: SampleOut = Field(description="파티에 가장 위협적인 샘플. 동료를 이 샘플로 판정한다")
    checks: list[MemberCheckOut]


class CoverOut(BaseModel):
    """동료 샘플 하나 대 약점 하나. 첫 턴 대면과 교체 후 대면을 따로 싣는다."""

    weakness: str = Field(description="약점의 pokemon_id")
    face: OutcomeOut
    face_order: OrderOut
    face_mine: AttackOut | None
    face_theirs: AttackOut | None
    switch_in: OutcomeOut
    hit: AttackOut | None = Field(description="교체로 받는 기술 — 상대 기술 중 가장 아픈 것")
    remaining_percent: float = Field(description="그 기술을 최고 roll 로 맞고 남는 HP(%)")
    duel_order: OrderOut
    duel_mine: AttackOut | None
    duel_theirs: AttackOut | None = Field(description="확정타는 남은 HP 기준이다")


class TeammateSampleOut(BaseModel):
    """동료 포켓몬의 샘플 하나와 그 샘플의 약점별 판정."""

    sample: SampleOut
    build: BuildIn = Field(description="파티에 넣을 때 그대로 쓰는 샘플")
    covered: int = Field(description="대면이나 교체로 이기는 약점 수")
    switch_wins: int
    face_wins: int
    covers: list[CoverOut]


class TeammateOut(BaseModel):
    pokemon_id: str
    name_ko: str | None
    rank: int | None
    sample: SampleOut = Field(description="이 포켓몬의 합성 샘플 중 가장 잘 받아주는 것")
    build: BuildIn = Field(description="파티에 넣을 때 그대로 쓰는 샘플")
    covered: int = Field(description="대면이나 교체로 이기는 약점 수")
    switch_wins: int
    face_wins: int
    covers: list[CoverOut]
    alternatives: list[TeammateSampleOut] = Field(
        description="판정한 나머지 샘플. 잘 받아주는 순이고, 하나도 못 받는 샘플도 포함한다"
    )


class PartyOut(BaseModel):
    snapshot: SnapshotOut
    attributions: list[AttributionOut]
    assumptions: list[str]
    opponents_checked: int
    weaknesses: list[WeaknessOut] = Field(description="메타 순위 순")
    targets: list[str] = Field(description="동료 후보를 판정한 약점 (메타 순위 상위)")
    teammates: list[TeammateOut] = Field(description="받아주는 약점이 많은 순")
