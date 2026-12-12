"""헬스 체크 라우터.

Phase 0 시점에서는 프로세스 생존 여부만 본다(liveness).
DB/Redis 연결까지 확인하는 readiness 는 세션 계층이 생기는 Phase 2 에서 추가한다.

`commit` 은 이 이미지를 만든 커밋이다 (운영 이미지 태그와 같은 값). 배포 뒤 브라우저로
`/health` 만 열어도 새 버전이 떴는지 확인할 수 있게 한다. 저장소가 공개라 커밋 SHA 는
감출 정보가 아니다.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.core.config import Settings, get_settings

router = APIRouter()


class HealthResponse(BaseModel):
    status: Literal["ok"]
    service: str
    version: str
    commit: str


@router.get("/health", response_model=HealthResponse, tags=["health"])
async def health(settings: Annotated[Settings, Depends(get_settings)]) -> HealthResponse:
    return HealthResponse(
        status="ok",
        service="pokehelper-backend",
        version="0.1.0",
        commit=settings.build_commit,
    )
