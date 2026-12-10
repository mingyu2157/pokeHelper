"""포켓몬 마스터 시드 조회.

데이터는 `backend/data/pokemon.json` 에 있고 생성 스크립트가 만든다.
**domain 은 파일을 읽지 않는다** (ADR-007) — 바깥 계층이 읽어 주입한다.

여기 담긴 `base_stats` 는 **진짜 종족값**이다. championsbattledata 가 주는
값은 노력치 0·무보정 실수치라 오프셋이 더해져 있고, 생성기가 벗겨낸다.
자세한 내용은 `scripts/generate_pokemon.py` 의 설명 참조.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domain.exceptions import UnknownPokemon, UnknownPokemonType
from app.domain.models import BaseStats
from app.domain.typechart import PokemonType


@dataclass(frozen=True)
class PokemonSpec:
    """계산에 필요한 포켓몬 정보. 한국어 명칭은 여기 없다 (ADR-005)."""

    showdown_id: str
    name: str
    display_name: str
    form_kind: str
    types: tuple[PokemonType, ...]
    base_stats: BaseStats
    abilities: tuple[str, ...]
    # 배틀 중에만 되는 폼(메가진화·블레이드폼)이면 어느 기본 폼에서 변하는지.
    # 비어 있으면 사용자가 직접 고르는 폼이다 (ADR-031).
    base_forms: tuple[str, ...] = ()

    @property
    def is_battle_form(self) -> bool:
        return bool(self.base_forms)


@dataclass(frozen=True)
class Pokedex:
    """showdownId -> 포켓몬. 폼도 각각 별개 항목이다 (CLAUDE.md 8-1)."""

    _specs: Mapping[str, PokemonSpec]

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Mapping[str, Any]]) -> Pokedex:
        specs: dict[str, PokemonSpec] = {}
        for showdown_id, record in raw.items():
            specs[showdown_id] = PokemonSpec(
                showdown_id=showdown_id,
                name=str(record["name"]),
                display_name=str(record["display_name"]),
                form_kind=str(record["form_kind"]),
                types=tuple(_parse_type(showdown_id, t) for t in record["types"]),
                base_stats=BaseStats(**record["base_stats"]),
                abilities=tuple(record["abilities"]),
                base_forms=tuple(record.get("base_forms", ())),
            )
        return cls(_specs=specs)

    def get(self, showdown_id: str) -> PokemonSpec:
        """정확 일치 조회. 모르는 id 는 추측하지 않고 실패시킨다 (ADR-005)."""
        try:
            return self._specs[showdown_id]
        except KeyError as error:
            raise UnknownPokemon(f"마스터 시드에 없는 포켓몬: {showdown_id!r}") from error

    def ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._specs))

    def selectable_ids(self) -> tuple[str, ...]:
        """사용자가 직접 고르는 폼만. 메가는 기본 폼 + 메가스톤으로 도달한다 (ADR-031)."""
        return tuple(sorted(k for k, spec in self._specs.items() if not spec.is_battle_form))

    def battle_forms_of(self, base_id: str) -> tuple[str, ...]:
        """이 기본 폼에서 될 수 있는 배틀 폼 id. 모르는 기본 폼은 실패시킨다."""
        self.get(base_id)
        return tuple(sorted(k for k, spec in self._specs.items() if base_id in spec.base_forms))


def _parse_type(showdown_id: str, raw: str) -> PokemonType:
    try:
        return PokemonType(raw)
    except ValueError as error:
        raise UnknownPokemonType(f"{showdown_id}: 알 수 없는 타입 {raw!r}") from error
