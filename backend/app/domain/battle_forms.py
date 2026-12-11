"""배틀 중에만 되는 폼(메가진화·블레이드폼)과 기본 폼의 관계 (ADR-031).

데이터는 `backend/data/battle_forms.json` 에 있고 `scripts/generate_battle_forms.py` 가 만든다.
**domain 은 파일을 읽지 않는다** (ADR-007) — 바깥 계층이 읽어 주입한다.

★ 왜 포켓몬 시드와 따로 두는가 ★

championsbattledata 는 폼의 종족값·타입·특성은 주지만 "어느 기본 폼이 메가진화할 수 있는가"는
구분하지 않는다. 같은 종의 엔트리마다 형제 폼 목록이 똑같다. 그 관계는 Showdown 의 메가스톤
정의에서 받는다. 출처가 다르므로 파일도 나눈다.

★ 세 가지 답 ★

`mega_form(기본 폼, 도구)` 는 셋 중 하나다.
- 메가 폼 id: 그 도구로 메가진화한다
- None: 메가스톤이 아니거나 다른 포켓몬의 메가스톤이다. 메가진화하지 않는다
- `UnresolvedBattleForm`: 메가스톤인데 출처끼리 맞지 않아 무엇이 되는지 모른다
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domain.exceptions import UnknownPokemon, UnresolvedBattleForm


@dataclass(frozen=True)
class BattleForms:
    _links: Mapping[tuple[str, str], str]  # (기본 폼, 메가스톤) -> 메가 폼
    _unresolved: frozenset[tuple[str, str]]
    _bases: Mapping[str, tuple[str, ...]]  # 배틀 폼 -> 기본 폼들

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> BattleForms:
        links = {
            (str(base), str(stone)): str(form)
            for stone, by_base in raw["mega_stones"].items()
            for base, form in by_base.items()
        }
        unresolved = frozenset(
            (str(entry["base"]), str(entry["stone"])) for entry in raw["unresolved"].values()
        )
        bases = {
            str(form): tuple(sorted(str(b) for b in entry["bases"]))
            for form, entry in raw["forms"].items()
        }
        return cls(_links=links, _unresolved=unresolved, _bases=bases)

    def mega_form(self, base_id: str, item_id: str) -> str | None:
        """이 기본 폼이 이 도구를 들면 무엇으로 메가진화하는가."""
        form = self._links.get((base_id, item_id))
        if form is not None:
            return form
        if (base_id, item_id) in self._unresolved:
            raise UnresolvedBattleForm(
                f"{base_id} + {item_id}: 출처끼리 맞지 않아 메가 폼 연결을 보류했다"
            )
        return None

    def bases_of(self, form_id: str) -> tuple[str, ...]:
        """이 배틀 폼이 어느 기본 폼에서 되는가. 배틀 폼이 아니면 실패시킨다."""
        try:
            return self._bases[form_id]
        except KeyError as error:
            raise UnknownPokemon(f"배틀 폼 목록에 없는 id: {form_id!r}") from error

    def is_mega_capable(self, base_id: str) -> bool:
        """이 기본 폼에 메가스톤 연결이 하나라도 있는가.

        샘플 합성의 도구 개수 기준이다 (ADR-029).
        """
        return any(base == base_id for base, _ in self._links)

    def forms_of(self, base_id: str) -> tuple[str, ...]:
        """이 기본 폼이 될 수 있는 배틀 폼. 없으면 빈 튜플이다."""
        return tuple(sorted(form for form, bases in self._bases.items() if base_id in bases))
