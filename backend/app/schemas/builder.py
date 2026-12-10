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

from app.schemas.meta import MAX_ENTRY_LIMIT, AttributionOut, BattleFormat, SnapshotOut

#: 위협 목록이 기본으로 보는 상대 수. 활성 스냅샷이 주는 상위 50 전부다 (ADR-029).
DEFAULT_OPPONENT_LIMIT: Final[int] = 50
MAX_MOVES: Final[int] = 4

ScenarioKindOut = Literal["base", "speed_tie_order", "entry_off", "later_on", "blade_defense"]
SideOut = Literal["me", "them"]
OrderOut = Literal["faster", "slower", "tie"]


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


class SpreadChoiceOut(BaseModel):
    notation: str
    points: SpreadIn
    rate: float | None


class BuildDefaultOut(BaseModel):
    """내 샘플의 기본값과 고를 수 있는 선택지 (2026-12-10 사용자 결정: 메타 1위 조합)."""

    snapshot: SnapshotOut
    attributions: list[AttributionOut]
    pokemon_id: str
    name_ko: str | None
    build: BuildIn
    abilities: list[ChoiceOut]
    items: list[ChoiceOut]
    natures: list[ChoiceOut]
    moves: list[ChoiceOut]
    spreads: list[SpreadChoiceOut] = Field(description="메타 노력치 배분 (채용률 순)")
