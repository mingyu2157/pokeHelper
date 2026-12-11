"""도구 효과 해석.

도메인은 도구를 **이미 분류된 효과**로만 다룬다 (ADR-007). 어느 도구가 몇 배인지는
`backend/data/items.json` 에 있고, JSON 로딩은 바깥 계층 몫이다.

도구 효과는 대부분 조건부다 — 타입이 맞아야 하거나(자석), 효과굉장이어야 한다(달인의띠).
그래서 단순한 배율 표가 아니라 기술 타입과 상성을 함께 받아 판정한다.

**전투 상태는 여기서 모른다.** 풍선이 아직 안 터졌는지, 열매를 이미 먹었는지는
한 번의 계산으로 알 수 없다. 호출자가 판단해서 효과를 넘길지 말지 정한다.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any, Final

from app.domain.damage import Boost, Stage
from app.domain.exceptions import UnknownItemEffect, UnknownPokemonType
from app.domain.nature import StatKey
from app.domain.typechart import PokemonType

NEUTRAL: Final[float] = 1.0
SUPER_EFFECTIVE_THRESHOLD: Final[float] = 2.0


class ItemEffectKind(Enum):
    DAMAGE_FLAT = "DAMAGE_FLAT"
    DAMAGE_TYPE = "DAMAGE_TYPE"
    DAMAGE_SUPER_EFFECTIVE = "DAMAGE_SUPER_EFFECTIVE"
    DEFENSIVE_TYPE_RESIST = "DEFENSIVE_TYPE_RESIST"
    TYPE_IMMUNITY = "TYPE_IMMUNITY"
    SPEED = "SPEED"
    # 실수치 단계 (ADR-007). 구애머리띠·구애안경·돌격조끼. 호출자가 특성·날씨의 실수치 배율과
    # **한 곱으로 모아 한 번만 반올림한다** (ADR-034) — 특성끼리 이미 그렇게 합친다
    # (abilities.resolve_attack).
    STAT = "STAT"
    KO_GUARD = "KO_GUARD"
    NONE = "NONE"
    # ★ NONE 과 배율은 같지만(1.0) 뜻이 다르다 ★
    # NONE 은 "데미지 계산과 무관하다"는 **주장**이다. UNMODELED 는 "아직 계산에 넣지 않았다"는
    # **고백**이다. 메가스톤처럼 실제로는 능력치를 바꾸는 도구에 NONE 을 붙이면 거짓이 된다.
    # 호출자는 이 값을 보고 응답 assumptions 에 "반영되지 않았다"를 싣는다.
    UNMODELED = "UNMODELED"


@dataclass(frozen=True)
class ItemEffect:
    item_id: str
    name_en: str
    kind: ItemEffectKind
    multiplier: float = NEUTRAL
    move_type: PokemonType | None = None
    stat: StatKey | None = None
    source: str = "mainline-assumed"
    # 본가 표기 4096 분의 n. 소수에서 가장 가까운 값과 다를 때만 시드에 적는다 (생명의구슬 5324).
    chain_4096: int | None = None

    @property
    def boost(self) -> Boost:
        """데미지 배율 하나. 위력 단계(타입 강화) / 최종 단계(그 밖) 를 종류로 정한다 (ADR-034)."""
        return Boost.of(
            _STAGE_BY_KIND.get(self.kind, Stage.FINAL), self.multiplier, self.chain_4096
        )


# 타입 강화 도구(자석 등)는 위력에, 생명의구슬·달인의띠·반감 열매는 최종 데미지에 곱한다.
_STAGE_BY_KIND: Final[dict[ItemEffectKind, Stage]] = {
    ItemEffectKind.DAMAGE_TYPE: Stage.POWER,
    ItemEffectKind.DAMAGE_FLAT: Stage.FINAL,
    ItemEffectKind.DAMAGE_SUPER_EFFECTIVE: Stage.FINAL,
    ItemEffectKind.DEFENSIVE_TYPE_RESIST: Stage.FINAL,
}


@dataclass(frozen=True)
class ItemCatalog:
    """도구 id -> 효과. JSON 구조를 받아 만든다."""

    _effects: Mapping[str, ItemEffect]

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Mapping[str, Any]]) -> ItemCatalog:
        effects: dict[str, ItemEffect] = {}
        for item_id, entry in raw.items():
            effects[item_id] = ItemEffect(
                item_id=item_id,
                name_en=str(entry.get("name_en", item_id)),
                kind=_parse_kind(item_id, str(entry["kind"])),
                multiplier=float(entry.get("multiplier", NEUTRAL)),
                move_type=_parse_type(entry.get("move_type")),
                stat=_parse_stat(item_id, entry.get("stat")),
                source=str(entry.get("source", "mainline-assumed")),
                chain_4096=_parse_chain(item_id, entry.get("chain_4096")),
            )
        return cls(_effects=effects)

    def get(self, item_id: str) -> ItemEffect | None:
        return self._effects.get(item_id)


def _parse_kind(item_id: str, raw: str) -> ItemEffectKind:
    try:
        return ItemEffectKind(raw)
    except ValueError as error:
        raise UnknownItemEffect(f"{item_id}: 알 수 없는 효과 종류 {raw!r}") from error


def _parse_chain(item_id: str, raw: Any) -> int | None:
    if raw is None:
        return None
    if not isinstance(raw, int) or isinstance(raw, bool) or raw <= 0:
        raise UnknownItemEffect(f"{item_id}: chain_4096 은 양의 정수여야 한다: {raw!r}")
    return raw


def _parse_stat(item_id: str, raw: str | None) -> StatKey | None:
    """시드의 `stat` ("attack", "sp_defense" …). HP 와 모르는 이름은 실패시킨다.

    HP 에 곱하는 도구는 없다. 들어오면 시드 오타이고, 조용히 무시하면 그 도구가 계산에서
    빠진다.
    """
    if raw is None:
        return None
    try:
        stat = StatKey[raw.upper()]
    except KeyError as error:
        raise UnknownItemEffect(f"{item_id}: 알 수 없는 스탯 {raw!r}") from error
    if stat is StatKey.HP:
        raise UnknownItemEffect(f"{item_id}: HP 에 곱하는 도구는 없다")
    return stat


def _parse_type(raw: str | None) -> PokemonType | None:
    if raw is None:
        return None
    try:
        return PokemonType(raw)
    except ValueError as error:
        raise UnknownPokemonType(f"알 수 없는 타입 이름: {raw!r}") from error


def offensive_boosts(
    effect: ItemEffect | None,
    move_type: PokemonType,
    type_effectiveness: float,
) -> tuple[Boost, ...]:
    """공격 측 도구가 데미지에 곱하는 배율. 걸리지 않으면 빈 튜플이다."""
    if effect is None:
        return ()
    if effect.kind is ItemEffectKind.DAMAGE_FLAT:
        return (effect.boost,)
    if effect.kind is ItemEffectKind.DAMAGE_TYPE and effect.move_type is move_type:
        return (effect.boost,)
    if (
        effect.kind is ItemEffectKind.DAMAGE_SUPER_EFFECTIVE
        and type_effectiveness >= SUPER_EFFECTIVE_THRESHOLD
    ):
        return (effect.boost,)
    return ()


def defensive_boosts(
    effect: ItemEffect | None,
    move_type: PokemonType,
    type_effectiveness: float,
) -> tuple[Boost, ...]:
    """방어 측 도구가 데미지에 곱하는 배율 (약점 보호 열매 등). 걸리지 않으면 빈 튜플이다."""
    if effect is None:
        return ()
    if (
        effect.kind is ItemEffectKind.DEFENSIVE_TYPE_RESIST
        and effect.move_type is move_type
        and type_effectiveness >= SUPER_EFFECTIVE_THRESHOLD
    ):
        return (effect.boost,)
    return ()


def grants_immunity(effect: ItemEffect | None, move_type: PokemonType) -> bool:
    """도구가 해당 타입 기술을 무효화하는가.

    무효는 배율이 아니다. 0배를 곱하는 것과 "맞지 않는다"는 다르고,
    최소 데미지 1 규칙이 그 차이에서 갈린다 (CLAUDE.md 5-2).
    """
    if effect is None:
        return False
    return effect.kind is ItemEffectKind.TYPE_IMMUNITY and effect.move_type is move_type


def stat_multiplier(effect: ItemEffect | None, stat: StatKey) -> float:
    """도구가 그 스탯의 실수치에 곱하는 배율 (실수치 단계, ADR-007).

    데미지 배율(`offensive_boosts`)과 섞지 않는다. 구애머리띠 1.5배는 공격 실수치에
    곱한 뒤 반올림하고, 생명의구슬 1.3배는 최종 데미지에 곱한다 — 정수가 되는 자리가 다르다.
    """
    if effect is not None and effect.kind is ItemEffectKind.STAT and effect.stat is stat:
        return effect.multiplier
    return NEUTRAL
