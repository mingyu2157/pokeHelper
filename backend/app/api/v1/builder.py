"""파티 빌더 엔드포인트 (ADR-029 B-1). 라우터는 얇게 유지한다 (CLAUDE.md 2장).

위협 목록은 메타 상위 50 × 합성 샘플 최대 50 의 대면을 계산한다. 계산이 무거운 쪽이라
계산 엔드포인트 한도(`calc`)를 쓴다 (ADR-019).

응답은 원본 통계의 덤프가 아니라 **계산 결과**다. 상대 포켓몬마다 대표 샘플 하나만
목록에 싣고, 샘플 전체는 포켓몬 하나를 지정해야 나온다 (CLAUDE.md 8-2).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import RateLimit
from app.db.session import get_session
from app.schemas.builder import (
    BuildDefaultOut,
    CandidateRequest,
    CandidatesOut,
    PartyOut,
    PartyRequest,
    PokemonListOut,
    ThreatDetailOut,
    ThreatListOut,
    ThreatRequest,
)
from app.schemas.meta import BattleFormat
from app.services import builder
from app.services.exceptions import NotAvailableError, ServiceError

router = APIRouter(
    prefix="/api/v1/builder",
    tags=["builder"],
    dependencies=[Depends(RateLimit("calc"))],
)

SessionDep = Annotated[AsyncSession, Depends(get_session)]
FormatQuery = Annotated[BattleFormat, Query(alias="format")]


def _http(exc: ServiceError) -> HTTPException:
    """서비스 계층 베이스를 잡는다 (CLAUDE.md 6장). 돌려줄 게 없으면 404, 불가능한 샘플은 422."""
    if isinstance(exc, NotAvailableError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))


@router.get(
    "/pokemon",
    response_model=PokemonListOut,
    summary="고를 수 있는 포켓몬",
    description=(
        "마스터 시드의 포켓몬 전부와 한글명. 메타 순위에 없어도 고를 수 있다. "
        "메가는 기본 폼 + 메가스톤으로 고르므로 배틀 중에만 되는 폼은 뺀다 (ADR-031)."
    ),
)
async def pokemon_endpoint() -> PokemonListOut:
    return builder.pokemon_choices()


@router.get(
    "/defaults/{pokemon_id}",
    response_model=BuildDefaultOut,
    summary="내 샘플 기본값",
    description=(
        "메타 1위 배분·성격·도구·특성과 채용률 상위 기술 4개(변화 기술 포함). "
        "메타 순위에 없으면 무보정·노력치 0·도구 없음·기술 비움이다 (has_meta=false). "
        "고를 수 있는 선택지도 함께 준다."
    ),
)
async def defaults_endpoint(
    pokemon_id: str, session: SessionDep, battle_format: FormatQuery = "Singles"
) -> BuildDefaultOut:
    try:
        return await builder.default_build(
            session, battle_format=battle_format, pokemon_id=pokemon_id
        )
    except ServiceError as exc:
        raise _http(exc) from exc


@router.post(
    "/threats",
    response_model=ThreatListOut,
    summary="위협 목록",
    description=(
        "메타 상위 포켓몬마다 합성 샘플을 만들어 내 샘플과 첫 턴 대면을 계산하고, "
        "가장 위협적인 샘플을 대표로 위협 순서대로 돌려준다 (ADR-029, ADR-030)."
    ),
)
async def threats_endpoint(request: ThreatRequest, session: SessionDep) -> ThreatListOut:
    try:
        return await builder.threat_list(session, request)
    except ServiceError as exc:
        raise _http(exc) from exc


@router.post(
    "/threats/{opponent_id}",
    response_model=ThreatDetailOut,
    summary="상대 포켓몬 하나의 샘플 전체",
)
async def threat_detail_endpoint(
    opponent_id: str, request: ThreatRequest, session: SessionDep
) -> ThreatDetailOut:
    try:
        return await builder.threat_detail(session, request, opponent_id)
    except ServiceError as exc:
        raise _http(exc) from exc


@router.post(
    "/candidates",
    response_model=CandidatesOut,
    summary="목표를 만족하는 내 샘플 후보",
    description=(
        "위협 목록에서 고른 목표(버티기·확정타·추월)를 기본 줄에서 모두 만족하는 성격·도구·노력치 "
        "후보를 낸다. 판정은 위협 목록과 같은 대면 엔진이 하고, 최종 배분을 다시 판정해 "
        "통과한 것만 돌려준다 (ADR-032)."
    ),
)
async def candidates_endpoint(request: CandidateRequest, session: SessionDep) -> CandidatesOut:
    try:
        return await builder.candidates(session, request)
    except ServiceError as exc:
        raise _http(exc) from exc


@router.post(
    "/party",
    response_model=PartyOut,
    summary="파티 약점과 동료 후보",
    description=(
        "파티원마다 메타 상위 포켓몬과 첫 턴 대면을 계산해, 확실히 이기는 파티원이 없거나 "
        "(대면 약점) 모두 확정 3타 이상 걸리는(돌파 약점) 상대를 찾는다. 그 약점을 첫 턴 "
        "대면이나 교체로 받아주는 동료 후보를 함께 낸다 (ADR-033)."
    ),
)
async def party_endpoint(request: PartyRequest, session: SessionDep) -> PartyOut:
    try:
        return await builder.party_report(session, request)
    except ServiceError as exc:
        raise _http(exc) from exc
