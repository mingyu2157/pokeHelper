"""특성 효과 해석 (ADR-030).

도구(`items.py`)와 같은 원칙이다. 도메인은 특성을 **이미 분류된 효과**로만 다루고,
어느 특성이 몇 배인지는 `backend/data/abilities.json` 에 있다. JSON 로딩은 바깥 계층 몫이다.

계산 엔진은 배틀 상황을 모른다. 그래서 ADR-030 의 **기준 장면(막 마주친 첫 턴)** 을
전제로, 특성을 세 묶음으로 나눠 켜고 끈다.

- `ALWAYS`   : 조건 없음. 항상 켠다.
- `ON_ENTRY` : 등장 즉시 발동. 기본으로 켜고, `entry_effects=False` 로 끈 줄을 만든다.
- `LATER`    : 시간이 지나야 발동. 기본으로 끄고, `active_later` 에 id 를 넣어 켠 줄을 만든다.

이 모듈은 두 가지를 계산한다.

1. `resolve_first_turn()` — 첫 턴이 시작될 때까지 등장·메가진화 특성이 남긴 상태
   (랭크, 날씨, 필드). 날씨는 나중에 발동한 쪽이 이긴다. 동시에 등장하면 빠른 쪽이 먼저
   발동하므로 **느린 쪽의 날씨**가 남는다(ADR-030). 메가진화는 등장 뒤에 일어나므로
   메가진화로 얻은 날씨·위협은 등장 특성보다 뒤에 발동한다.
2. `resolve_attack()` — 그 상태에서 기술 하나를 쓸 때 특성이 바꾸는 값.
   결과는 `damage.calculate()` 에 넘길 재료이고, 곱셈은 여기서 하지 않는다 (ADR-007, ADR-034).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any, Final

from app.domain.constants import MAX_RANK_STAGE, MIN_RANK_STAGE
from app.domain.damage import (
    STAB_MULTIPLIER,
    Boost,
    Stage,
    Weather,
    nominal,
    weather_defense_multiplier,
)
from app.domain.exceptions import UnknownAbility, UnknownAbilityEffect, UnknownPokemonType
from app.domain.models import MoveCategory, MoveSpec
from app.domain.movedex import MoveEntry
from app.domain.nature import StatKey
from app.domain.typechart import PokemonType

NEUTRAL: Final[float] = 1.0
NO_STAB: Final[float] = 1.0
# 위협은 상대 공격을 1랭크 내린다.
INTIMIDATE_STAGE: Final[int] = -1
# 다운로드는 공격 또는 특공을 1랭크 올린다.
DOWNLOAD_STAGE: Final[int] = 1
# 그래스필드에서 땅에 붙은 상대에게 쓰는 지진류는 반감된다 (ADR-007 근거).
TERRAIN_HALVED: Final[float] = 0.5

_NON_ALNUM = re.compile(r"[^a-z0-9]")


class AbilityEffectKind(Enum):
    STAB_BOOST = "STAB_BOOST"
    STAB_ALL = "STAB_ALL"
    TYPE_CONVERT = "TYPE_CONVERT"
    POWER_LOW_BASE = "POWER_LOW_BASE"
    CONTACT_BOOST = "CONTACT_BOOST"
    TYPE_BOOST = "TYPE_BOOST"
    PINCH_TYPE_BOOST = "PINCH_TYPE_BOOST"
    STATUS_BOOST = "STATUS_BOOST"
    STAT_BOOST = "STAT_BOOST"
    WEATHER_STAT_BOOST = "WEATHER_STAT_BOOST"
    SELF_WEATHER = "SELF_WEATHER"
    TYPE_IMMUNITY = "TYPE_IMMUNITY"
    FULL_HP_DAMAGE_REDUCTION = "FULL_HP_DAMAGE_REDUCTION"
    CONTACT_DAMAGE_REDUCTION = "CONTACT_DAMAGE_REDUCTION"
    KO_GUARD = "KO_GUARD"
    FIRST_HIT_BLOCK = "FIRST_HIT_BLOCK"
    IGNORE_RANKS = "IGNORE_RANKS"
    CRIT_IMMUNITY = "CRIT_IMMUNITY"
    IGNORE_ABILITIES = "IGNORE_ABILITIES"
    ENTRY_LOWER_ATTACK = "ENTRY_LOWER_ATTACK"
    ENTRY_RAISE_BY_TARGET = "ENTRY_RAISE_BY_TARGET"
    ENTRY_WEATHER = "ENTRY_WEATHER"
    ENTRY_TERRAIN = "ENTRY_TERRAIN"
    BLOCK_INTIMIDATE = "BLOCK_INTIMIDATE"
    REFLECT_STAT_DROP = "REFLECT_STAT_DROP"
    RAISE_ON_STAT_DROP = "RAISE_ON_STAT_DROP"
    INVERT_STAT_CHANGES = "INVERT_STAT_CHANGES"
    SPEED_WEATHER = "SPEED_WEATHER"
    SPEED_AFTER_ITEM = "SPEED_AFTER_ITEM"
    SPEED_RANK_PER_TURN = "SPEED_RANK_PER_TURN"
    FORM_ON_ATTACK = "FORM_ON_ATTACK"
    # ★ NONE 과 UNMODELED 는 배율이 같지만(효과 없음) 뜻이 다르다 (items.py 와 같은 구분) ★
    # NONE 은 "이번 공격의 데미지·스피드와 무관하다"는 주장, UNMODELED 는 "아직 넣지 않았다"는
    # 고백이다. 호출자는 UNMODELED 를 응답 assumptions 에 싣는다.
    NONE = "NONE"
    UNMODELED = "UNMODELED"


class AbilityScene(Enum):
    """ADR-030 의 기준 장면 묶음."""

    ALWAYS = "ALWAYS"
    ON_ENTRY = "ON_ENTRY"
    LATER = "LATER"


class EffectLayer(Enum):
    """배율의 적용 지점 (ADR-007, ADR-034).

    STAT 은 기초 계산 전 실수치, POWER 는 기술 위력, FINAL 은 최종 데미지다.
    """

    STAT = "stat"
    POWER = "power"
    FINAL = "final"


class Terrain(Enum):
    NONE = "none"
    GRASSY = "grassy"
    PSYCHIC = "psychic"
    ELECTRIC = "electric"


_WEATHER_BY_NAME: Final[Mapping[str, Weather]] = {
    "sun": Weather.SUN,
    "rain": Weather.RAIN,
    "sand": Weather.SAND,
    "snow": Weather.SNOW,
}
_STAT_BY_NAME: Final[Mapping[str, StatKey]] = {
    "attack": StatKey.ATTACK,
    "defense": StatKey.DEFENSE,
    "sp_attack": StatKey.SP_ATTACK,
    "sp_defense": StatKey.SP_DEFENSE,
    "speed": StatKey.SPEED,
}
_CATEGORY_BY_NAME: Final[Mapping[str, MoveCategory]] = {
    "physical": MoveCategory.PHYSICAL,
    "special": MoveCategory.SPECIAL,
}


def ability_id(name_en: str) -> str:
    """영문 특성명 → 시드 키 (Showdown 식: 영숫자만 남긴 소문자).

    `Stance Change` → `stancechange`.
    """
    return _NON_ALNUM.sub("", name_en.lower())


@dataclass(frozen=True)
class AbilityEffect:
    ability_id: str
    name_en: str
    kind: AbilityEffectKind
    scene: AbilityScene = AbilityScene.ALWAYS
    layer: EffectLayer = EffectLayer.FINAL
    multiplier: float = NEUTRAL
    move_type: PokemonType | None = None
    from_type: PokemonType | None = None
    category: MoveCategory | None = None
    stat: StatKey | None = None
    weather: Weather | None = None
    terrain: Terrain | None = None
    power_threshold: int | None = None
    chip_denominator: int | None = None
    rank: int = 0
    field_wide: bool = False
    breakable: bool = False
    commonly_active: bool = False
    attacking_form: str | None = None
    defending_form: str | None = None
    source: str = "mainline-assumed"


@dataclass(frozen=True)
class TerrainSpec:
    move_type: PokemonType
    multiplier: float
    halved_moves: frozenset[str]
    source: str


@dataclass(frozen=True)
class AbilityCatalog:
    """특성 id → 효과, 필드 → 규칙. JSON 구조를 받아 만든다."""

    _effects: Mapping[str, AbilityEffect]
    _terrains: Mapping[Terrain, TerrainSpec]

    @classmethod
    def from_mapping(
        cls,
        abilities: Mapping[str, Mapping[str, Any]],
        terrains: Mapping[str, Mapping[str, Any]],
    ) -> AbilityCatalog:
        effects = {key: _parse_effect(key, entry) for key, entry in abilities.items()}
        parsed_terrains = {
            _parse_enum(Terrain, name, name): TerrainSpec(
                move_type=_require_type(name, entry.get("move_type")),
                multiplier=float(entry["multiplier"]),
                halved_moves=frozenset(str(m) for m in entry.get("halved_moves", ())),
                source=str(entry.get("source", "mainline-assumed")),
            )
            for name, entry in terrains.items()
        }
        return cls(_effects=effects, _terrains=parsed_terrains)

    def get(self, key: str) -> AbilityEffect | None:
        return self._effects.get(key)

    def require(self, key: str) -> AbilityEffect:
        """카탈로그에 없는 특성은 실패한다. "효과 없음"으로 추측하지 않는다."""
        effect = self._effects.get(key)
        if effect is None:
            raise UnknownAbility(f"특성 카탈로그에 없는 id: {key!r}")
        return effect

    def terrain(self, terrain: Terrain) -> TerrainSpec | None:
        return self._terrains.get(terrain)

    def ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._effects))


# ---------------------------------------------------------------------------
# 파싱
# ---------------------------------------------------------------------------


def _parse_enum[E: Enum](enum: type[E], owner: str, raw: object) -> E:
    try:
        return enum(raw)
    except ValueError as error:
        raise UnknownAbilityEffect(f"{owner}: 알 수 없는 {enum.__name__} 값 {raw!r}") from error


def _parse_type(raw: object) -> PokemonType | None:
    if raw is None:
        return None
    try:
        return PokemonType(raw)
    except ValueError as error:
        raise UnknownPokemonType(f"알 수 없는 타입 이름: {raw!r}") from error


def _require_type(owner: str, raw: object) -> PokemonType:
    parsed = _parse_type(raw)
    if parsed is None:
        raise UnknownAbilityEffect(f"{owner}: move_type 이 필요하다")
    return parsed


def _lookup[V](table: Mapping[str, V], owner: str, field_name: str, raw: object) -> V | None:
    if raw is None:
        return None
    value = table.get(str(raw))
    if value is None:
        raise UnknownAbilityEffect(f"{owner}: 알 수 없는 {field_name} 값 {raw!r}")
    return value


def _parse_effect(key: str, entry: Mapping[str, Any]) -> AbilityEffect:
    terrain_raw = entry.get("terrain")
    threshold = entry.get("power_threshold")
    chip = entry.get("chip_denominator")
    return AbilityEffect(
        ability_id=key,
        name_en=str(entry.get("name_en", key)),
        kind=_parse_enum(AbilityEffectKind, key, entry["kind"]),
        scene=_parse_enum(AbilityScene, key, entry.get("scene", "ALWAYS")),
        layer=_parse_enum(EffectLayer, key, entry.get("layer", "final")),
        multiplier=float(entry.get("multiplier", NEUTRAL)),
        move_type=_parse_type(entry.get("move_type")),
        from_type=_parse_type(entry.get("from_type")),
        category=_lookup(_CATEGORY_BY_NAME, key, "category", entry.get("category")),
        stat=_lookup(_STAT_BY_NAME, key, "stat", entry.get("stat")),
        weather=_lookup(_WEATHER_BY_NAME, key, "weather", entry.get("weather")),
        terrain=None if terrain_raw is None else _parse_enum(Terrain, key, terrain_raw),
        power_threshold=None if threshold is None else int(threshold),
        chip_denominator=None if chip is None else int(chip),
        rank=int(entry.get("rank", 0)),
        field_wide=bool(entry.get("field_wide", False)),
        breakable=bool(entry.get("breakable", False)),
        commonly_active=bool(entry.get("commonly_active", False)),
        attacking_form=entry.get("attacking_form"),
        defending_form=entry.get("defending_form"),
        source=str(entry.get("source", "mainline-assumed")),
    )


# ---------------------------------------------------------------------------
# 1. 첫 턴 상태 — 등장·메가진화 특성
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Combatant:
    """첫 턴에 마주친 한쪽.

    `ability` 는 등장할 때의 특성(기본 폼)이고, 첫 턴에 메가진화하면 `mega_ability` 를 준다.
    `speed` 는 발동 순서를 정하는 등장 시점 스피드 실수치다(도구·랭크는 호출자가 반영).
    `defense` / `special_defense` 는 상대의 다운로드가 비교하는 값이다.
    """

    ability: str
    speed: int
    defense: int
    special_defense: int
    mega_ability: str | None = None


class EventAction(Enum):
    MEGA_EVOLVE = "mega_evolve"
    STAT_CHANGE = "stat_change"
    BLOCKED = "blocked"
    REFLECTED = "reflected"
    WEATHER = "weather"
    TERRAIN = "terrain"


@dataclass(frozen=True)
class AbilityEvent:
    """첫 턴에 일어난 특성 발동 하나. 설명("위협으로 공격 −1")의 근거가 된다."""

    side: int
    ability: str
    action: EventAction
    target: int | None = None
    stat: StatKey | None = None
    delta: int = 0
    weather: Weather | None = None
    terrain: Terrain | None = None


@dataclass(frozen=True)
class FirstTurn:
    """첫 턴이 시작된 시점의 상태. 인덱스 0/1 은 `resolve_first_turn` 의 a/b 다."""

    abilities: tuple[str, str]
    stages: tuple[Mapping[StatKey, int], Mapping[StatKey, int]]
    weather: Weather
    terrain: Terrain
    events: tuple[AbilityEvent, ...]
    order: tuple[int, int]

    def stage(self, side: int, stat: StatKey) -> int:
        return self.stages[side].get(stat, 0)

    def outcome_key(self) -> tuple[object, ...]:
        """발동 순서(events·order)를 뺀 결과. 동속의 두 순서가 같은 결과면 하나로 합친다."""
        return (
            self.abilities,
            tuple(sorted((k.name, v) for k, v in self.stages[0].items())),
            tuple(sorted((k.name, v) for k, v in self.stages[1].items())),
            self.weather,
            self.terrain,
        )


class _FirstTurnBuilder:
    """한 가지 발동 순서로 첫 턴을 시뮬레이션한다. 바깥에 노출하지 않는 가변 상태."""

    def __init__(self, catalog: AbilityCatalog, combatants: tuple[Combatant, Combatant]) -> None:
        self._catalog = catalog
        self._combatants = combatants
        self.abilities = [combatants[0].ability, combatants[1].ability]
        self.stages: list[dict[StatKey, int]] = [{}, {}]
        self.weather = Weather.CLEAR
        self.terrain = Terrain.NONE
        self.events: list[AbilityEvent] = []

    def mega_evolve(self, side: int) -> bool:
        mega = self._combatants[side].mega_ability
        if mega is None:
            return False
        self._catalog.require(mega)
        self.abilities[side] = mega
        self.events.append(AbilityEvent(side=side, ability=mega, action=EventAction.MEGA_EVOLVE))
        return True

    def assume_evolved(self, side: int) -> None:
        """이미 메가진화해 필드에 있던 쪽. 지난 일이라 이벤트는 남기지 않는다."""
        mega = self._combatants[side].mega_ability
        if mega is not None:
            self._catalog.require(mega)
            self.abilities[side] = mega

    def restore_field(self, side: int, ability: str) -> None:
        """이미 필드에 있던 쪽이 깔아 둔 날씨·필드. 랭크 변화는 이전 상대에게 쓴 것이라 없다."""
        effect = self._catalog.require(ability)
        if effect.kind in (AbilityEffectKind.ENTRY_WEATHER, AbilityEffectKind.ENTRY_TERRAIN):
            saved = self.abilities[side]
            self.abilities[side] = ability
            self.trigger_entry(side)
            self.abilities[side] = saved

    def trigger_entry(self, side: int) -> None:
        effect = self._catalog.require(self.abilities[side])
        opponent = 1 - side
        if effect.kind is AbilityEffectKind.ENTRY_LOWER_ATTACK:
            self._lower(side, opponent, StatKey.ATTACK, INTIMIDATE_STAGE, effect.ability_id, True)
        elif effect.kind is AbilityEffectKind.ENTRY_RAISE_BY_TARGET:
            target = self._combatants[opponent]
            stat = StatKey.ATTACK if target.defense < target.special_defense else StatKey.SP_ATTACK
            self._change(side, side, effect.ability_id, stat, DOWNLOAD_STAGE)
        elif effect.kind is AbilityEffectKind.ENTRY_WEATHER and effect.weather is not None:
            self.weather = effect.weather
            self.events.append(
                AbilityEvent(
                    side=side,
                    ability=effect.ability_id,
                    action=EventAction.WEATHER,
                    weather=effect.weather,
                )
            )
        elif effect.kind is AbilityEffectKind.ENTRY_TERRAIN and effect.terrain is not None:
            self.terrain = effect.terrain
            self.events.append(
                AbilityEvent(
                    side=side,
                    ability=effect.ability_id,
                    action=EventAction.TERRAIN,
                    terrain=effect.terrain,
                )
            )

    def _lower(
        self,
        source: int,
        target: int,
        stat: StatKey,
        delta: int,
        cause: str,
        reflectable: bool,
    ) -> None:
        guard = self._catalog.require(self.abilities[target])
        if guard.kind is AbilityEffectKind.BLOCK_INTIMIDATE:
            self.events.append(
                AbilityEvent(
                    side=target, ability=guard.ability_id, action=EventAction.BLOCKED, target=source
                )
            )
            return
        if guard.kind is AbilityEffectKind.REFLECT_STAT_DROP and reflectable:
            self.events.append(
                AbilityEvent(
                    side=target,
                    ability=guard.ability_id,
                    action=EventAction.REFLECTED,
                    target=source,
                )
            )
            self._lower(target, source, stat, delta, guard.ability_id, False)
            return
        if guard.kind is AbilityEffectKind.INVERT_STAT_CHANGES:
            self._change(source, target, guard.ability_id, stat, -delta)
            return
        lowered = self._change(source, target, cause, stat, delta)
        if (
            lowered
            and guard.kind is AbilityEffectKind.RAISE_ON_STAT_DROP
            and guard.stat is not None
        ):
            # 오기: 위협이면 −1 뒤 +2 라 최종 +1 (2026-12-10 사용자 확인)
            self._change(target, target, guard.ability_id, guard.stat, guard.rank)

    def _change(self, side: int, target: int, cause: str, stat: StatKey, delta: int) -> bool:
        """랭크를 바꾸고 실제로 바뀌었는지 돌려준다. ±6 에서 막힌다."""
        before = self.stages[target].get(stat, 0)
        after = max(MIN_RANK_STAGE, min(MAX_RANK_STAGE, before + delta))
        if after == before:
            return False
        self.stages[target][stat] = after
        self.events.append(
            AbilityEvent(
                side=side,
                ability=cause,
                action=EventAction.STAT_CHANGE,
                target=target,
                stat=stat,
                delta=after - before,
            )
        )
        return True

    def build(self, order: tuple[int, int]) -> FirstTurn:
        return FirstTurn(
            abilities=(self.abilities[0], self.abilities[1]),
            stages=(dict(self.stages[0]), dict(self.stages[1])),
            weather=self.weather,
            terrain=self.terrain,
            events=tuple(self.events),
            order=order,
        )


def resolve_first_turn(
    catalog: AbilityCatalog,
    a: Combatant,
    b: Combatant,
    *,
    entry_effects: bool = True,
) -> tuple[FirstTurn, ...]:
    """막 마주친 첫 턴의 상태 (ADR-030).

    1. 두 포켓몬이 동시에 등장한다. 빠른 쪽의 등장 특성이 먼저 발동한다.
    2. 첫 턴 시작에 메가진화한다. 같은 순서로, 메가 폼의 등장 특성이 다시 발동한다
       (메가진화로 위협을 얻으면 한 번 더 깎는다 — 2026-12-10 사용자 확인).
    3. 날씨·필드는 나중에 발동한 것이 남는다.

    **동속이면 어느 쪽이 먼저 발동할지 정할 수 없다.** 두 순서를 모두 계산하고,
    결과가 같으면 하나로 합친다. 결과가 다르면 둘 다 돌려준다 — 날씨가 갈리는 경우
    두 줄로 보여준다 (2026-12-10 사용자 결정).

    `entry_effects=False` 는 등장 즉시 발동 묶음을 끈 줄이다. 메가진화 자체는 일어난다.
    """
    for combatant in (a, b):
        catalog.require(combatant.ability)
    if a.speed > b.speed:
        orders: tuple[tuple[int, int], ...] = ((0, 1),)
    elif b.speed > a.speed:
        orders = ((1, 0),)
    else:
        orders = ((0, 1), (1, 0))

    results: list[FirstTurn] = []
    for order in orders:
        builder = _FirstTurnBuilder(catalog, (a, b))
        if entry_effects:
            for side in order:
                builder.trigger_entry(side)
        for side in order:
            if builder.mega_evolve(side) and entry_effects:
                builder.trigger_entry(side)
        turn = builder.build(order)
        if all(turn.outcome_key() != seen.outcome_key() for seen in results):
            results.append(turn)
    return tuple(results)


#: `resolve_switch_in` 의 인덱스. 0 = 교체로 들어오는 쪽, 1 = 이미 필드에 있던 쪽.
INCOMING: Final[int] = 0
STANDING: Final[int] = 1


def resolve_switch_in(
    catalog: AbilityCatalog, incoming: Combatant, standing: Combatant
) -> tuple[FirstTurn, FirstTurn]:
    """교체로 들어오는 장면 — (교체 턴, 다음 턴) (ADR-029 B-3, 2026-12-10 사용자 확인).

    1. 필드에 있던 쪽은 이미 메가진화했고, 기본 폼·메가 폼 특성이 깐 날씨·필드가 남아 있다
       (나중에 발동한 것이 남는다). 위협 같은 랭크 변화는 이전 상대에게 쓴 것이라 없다.
    2. 들어오는 쪽의 등장 특성이 상대 공격보다 먼저 발동한다 — 위협이 걸리고 날씨를 덮어쓴다.
    3. 들어오는 쪽은 그 턴에 메가진화하지 못하고 기본 폼으로 맞는다 → **교체 턴**.
    4. 다음 턴 시작에 메가진화하고, 메가 폼 특성이 그때 발동한다 → **다음 턴**.

    인덱스는 `INCOMING` / `STANDING` 이다.
    """
    for combatant in (incoming, standing):
        catalog.require(combatant.ability)
    builder = _FirstTurnBuilder(catalog, (incoming, standing))
    builder.restore_field(STANDING, standing.ability)
    if standing.mega_ability is not None:
        builder.restore_field(STANDING, standing.mega_ability)
        builder.assume_evolved(STANDING)
    order = (STANDING, INCOMING)
    builder.trigger_entry(INCOMING)
    switch_turn = builder.build(order)
    if builder.mega_evolve(INCOMING):
        builder.trigger_entry(INCOMING)
    return switch_turn, builder.build(order)


# ---------------------------------------------------------------------------
# 2. 공격 하나 — 특성이 바꾸는 값
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BattlerView:
    """공격 시점의 한쪽. `ability` 는 그 시점 특성(메가진화했으면 메가 특성)이다."""

    ability: str
    types: tuple[PokemonType, ...]
    grounded: bool = True


@dataclass(frozen=True)
class AttackEffects:
    """특성·날씨·필드가 이 공격에 주는 영향. `damage.calculate()` 의 재료다.

    - `attack_multiplier` / `defense_multiplier` 는 **실수치 단계** — 호출자가
      `stats.apply_stat_multiplier()` 로 실수치에 반영한다 (ADR-007).
    - `boosts` / `field` 는 데미지 배율 — 그대로
      `calculate(ability=, field_multiplier=)` 에 넘긴다. `boosts` 는 배율마다 위력·최종
      단계를 갖는다 (ADR-034). `ability` 는 그 표기값 곱으로, 설명·테스트용이다.
    - `ignore_*_ranks` 는 천진. 호출자가 랭크를 빼고 실수치를 만든다.
    - `ko_guard` / `first_hit_block` 은 배율이 아니다. 확정타 판정에서 호출자가 다룬다.
    """

    move: MoveSpec
    stab: float
    attack_multiplier: float
    defense_multiplier: float
    boosts: tuple[Boost, ...]
    field: float
    weather: Weather
    is_immune: bool
    critical_blocked: bool
    ignore_attacker_ranks: bool
    ignore_defender_ranks: bool
    ko_guard: bool
    first_hit_block: bool
    applied: tuple[str, ...]
    unmodeled: tuple[str, ...]

    @property
    def ability(self) -> float:
        """특성 데미지 배율의 표기값 곱. 계산에는 `boosts` 를 쓴다."""
        return nominal(self.boosts)


_STAGE_BY_LAYER: Final[Mapping[EffectLayer, Stage]] = {
    EffectLayer.POWER: Stage.POWER,
    EffectLayer.FINAL: Stage.FINAL,
}


def is_active(effect: AbilityEffect, *, entry_effects: bool, active_later: frozenset[str]) -> bool:
    """기준 장면에서 이 특성이 켜져 있는가 (ADR-030)."""
    if effect.scene is AbilityScene.ON_ENTRY:
        return entry_effects
    if effect.scene is AbilityScene.LATER:
        return effect.ability_id in active_later
    return True


def _offensive_stat(category: MoveCategory) -> StatKey:
    return StatKey.SP_ATTACK if category is MoveCategory.SPECIAL else StatKey.ATTACK


def resolve_attack(
    catalog: AbilityCatalog,
    attacker: BattlerView,
    defender: BattlerView,
    move: MoveEntry,
    *,
    weather: Weather = Weather.CLEAR,
    terrain: Terrain = Terrain.NONE,
    power: int | None = None,
    first_hit: bool = True,
    entry_effects: bool = True,
    active_later: frozenset[str] = frozenset(),
) -> AttackEffects:
    """기술 하나에 특성이 주는 영향을 모은다.

    `first_hit=True` 는 방어 측이 아직 맞지 않은 상태다 — 멀티스케일·옹골참·탈이 켜진다.
    두 번째 타격부터는 `False` 로 다시 부른다.
    """
    atk = catalog.require(attacker.ability)
    dfn = catalog.require(defender.ability)

    def on(effect: AbilityEffect) -> bool:
        return is_active(effect, entry_effects=entry_effects, active_later=active_later)

    spec = move.to_move_spec(power)
    applied: list[str] = []
    unmodeled = [e.ability_id for e in (atk, dfn) if e.kind is AbilityEffectKind.UNMODELED]
    attack_multiplier = NEUTRAL
    boosts: list[Boost] = []

    def add(effect: AbilityEffect) -> None:
        nonlocal attack_multiplier
        if effect.layer is EffectLayer.STAT:
            attack_multiplier *= effect.multiplier
        else:
            boosts.append(Boost.of(_STAGE_BY_LAYER[effect.layer], effect.multiplier))
        applied.append(effect.ability_id)

    # 타입 변경이 자속·상성·무효보다 먼저다 — 스카이스킨의 노말 기술은 비행 기술로 계산한다.
    if (
        atk.kind is AbilityEffectKind.TYPE_CONVERT
        and on(atk)
        and spec.move_type is atk.from_type
        and atk.move_type is not None
    ):
        spec = replace(spec, move_type=atk.move_type)
        add(atk)
    move_type = spec.move_type

    attack_weather = (
        atk.weather
        if atk.kind is AbilityEffectKind.SELF_WEATHER and on(atk) and atk.weather is not None
        else weather
    )
    if attack_weather is not weather:
        applied.append(atk.ability_id)

    stab = _stab(atk, attacker.types, move_type, on(atk), applied)

    offensive = _offensive_stat(spec.category)
    attack_rules: Mapping[AbilityEffectKind, Callable[[], bool]] = {
        AbilityEffectKind.POWER_LOW_BASE: lambda: (
            atk.power_threshold is not None and spec.power <= atk.power_threshold
        ),
        AbilityEffectKind.CONTACT_BOOST: lambda: move.contact,
        AbilityEffectKind.TYPE_BOOST: lambda: not atk.field_wide and move_type is atk.move_type,
        AbilityEffectKind.PINCH_TYPE_BOOST: lambda: move_type is atk.move_type,
        AbilityEffectKind.STATUS_BOOST: lambda: spec.category is atk.category,
        AbilityEffectKind.STAT_BOOST: lambda: atk.stat is offensive,
        AbilityEffectKind.WEATHER_STAT_BOOST: lambda: (
            atk.stat is offensive and attack_weather is atk.weather
        ),
    }
    rule = attack_rules.get(atk.kind)
    if rule is not None and on(atk) and rule():
        add(atk)

    # 페어리오라는 필드 전체에 걸린다 — 어느 쪽이 가졌든 페어리 기술이면 한 번 곱한다.
    aura = _field_aura(move_type, (atk, dfn), on)
    if aura is not None:
        add(aura)

    mold_breaker = atk.kind is AbilityEffectKind.IGNORE_ABILITIES and on(atk)
    defender_on = on(dfn) and not (mold_breaker and dfn.breakable)
    if mold_breaker and dfn.breakable:
        applied.append(atk.ability_id)

    is_immune = False
    ko_guard = False
    first_hit_block = False
    critical_blocked = False
    ignore_attacker_ranks = False
    if defender_on:
        kind = dfn.kind
        if kind is AbilityEffectKind.TYPE_IMMUNITY and move_type is dfn.move_type:
            is_immune = True
            applied.append(dfn.ability_id)
        elif (kind is AbilityEffectKind.FULL_HP_DAMAGE_REDUCTION and first_hit) or (
            kind is AbilityEffectKind.CONTACT_DAMAGE_REDUCTION and move.contact
        ):
            add(dfn)
        elif kind is AbilityEffectKind.KO_GUARD and first_hit:
            ko_guard = True
            applied.append(dfn.ability_id)
        elif kind is AbilityEffectKind.FIRST_HIT_BLOCK and first_hit:
            first_hit_block = True
            applied.append(dfn.ability_id)
        elif kind is AbilityEffectKind.IGNORE_RANKS:
            ignore_attacker_ranks = True
            applied.append(dfn.ability_id)
        elif kind is AbilityEffectKind.CRIT_IMMUNITY:
            critical_blocked = True
            applied.append(dfn.ability_id)

    ignore_defender_ranks = atk.kind is AbilityEffectKind.IGNORE_RANKS and on(atk)
    if ignore_defender_ranks:
        applied.append(atk.ability_id)

    return AttackEffects(
        move=spec,
        stab=stab,
        attack_multiplier=attack_multiplier,
        # 날씨의 방어 보정은 필드 날씨를 따른다 — 메가솔라는 자기 기술에만 걸린다.
        defense_multiplier=weather_defense_multiplier(weather, defender.types, spec.category),
        boosts=tuple(boosts),
        field=terrain_multiplier(
            catalog,
            terrain,
            move.move_id,
            move_type,
            attacker_grounded=attacker.grounded,
            defender_grounded=defender.grounded,
        ),
        weather=attack_weather,
        is_immune=is_immune,
        critical_blocked=critical_blocked,
        ignore_attacker_ranks=ignore_attacker_ranks,
        ignore_defender_ranks=ignore_defender_ranks,
        ko_guard=ko_guard,
        first_hit_block=first_hit_block,
        applied=tuple(dict.fromkeys(applied)),
        unmodeled=tuple(unmodeled),
    )


def _stab(
    effect: AbilityEffect,
    types: tuple[PokemonType, ...],
    move_type: PokemonType,
    active: bool,
    applied: list[str],
) -> float:
    natural = move_type in types
    granted = effect.kind is AbilityEffectKind.STAB_ALL and active
    if not (natural or granted):
        return NO_STAB
    if granted and not natural:
        applied.append(effect.ability_id)
    if effect.kind is AbilityEffectKind.STAB_BOOST and active:
        applied.append(effect.ability_id)
        return effect.multiplier
    return STAB_MULTIPLIER


def _field_aura(
    move_type: PokemonType,
    effects: Iterable[AbilityEffect],
    on: Callable[[AbilityEffect], bool],
) -> AbilityEffect | None:
    for effect in effects:
        if (
            effect.kind is AbilityEffectKind.TYPE_BOOST
            and effect.field_wide
            and effect.move_type is move_type
            and on(effect)
        ):
            return effect
    return None


def terrain_multiplier(
    catalog: AbilityCatalog,
    terrain: Terrain,
    move_id: str,
    move_type: PokemonType,
    *,
    attacker_grounded: bool,
    defender_grounded: bool,
) -> float:
    """필드가 데미지에 곱하는 배율.

    - 땅에 붙은 공격 측의 해당 타입 기술 1.3배 (2026-12-10 사용자 확인)
    - 그래스필드에서 땅에 붙은 상대에게 쓰는 지진류 0.5배 (ADR-007)
    """
    spec = catalog.terrain(terrain)
    if spec is None:
        return NEUTRAL
    multiplier = NEUTRAL
    if attacker_grounded and move_type is spec.move_type:
        multiplier *= spec.multiplier
    if defender_grounded and move_id in spec.halved_moves:
        multiplier *= TERRAIN_HALVED
    return multiplier


def is_grounded(
    catalog: AbilityCatalog,
    ability: str,
    types: tuple[PokemonType, ...],
    *,
    floating_item: bool = False,
) -> bool:
    """필드의 영향을 받는가. 비행타입·부유·풍선이면 떠 있다."""
    if PokemonType.FLYING in types or floating_item:
        return False
    effect = catalog.require(ability)
    return not (
        effect.kind is AbilityEffectKind.TYPE_IMMUNITY and effect.move_type is PokemonType.GROUND
    )


# ---------------------------------------------------------------------------
# 3. 스피드
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SpeedEffects:
    multiplier: float
    rank_delta: int
    applied: tuple[str, ...]


def speed_effects(
    catalog: AbilityCatalog,
    ability: str,
    *,
    weather: Weather = Weather.CLEAR,
    active_later: frozenset[str] = frozenset(),
) -> SpeedEffects:
    """특성이 스피드에 주는 영향. 배율은 실수치에 곱하고, 랭크는 따로 돌려준다.

    가속은 "한 턴이 지난 뒤"의 줄에서 켠다 — `rank_delta` 가 한 턴치(+1)다.
    """
    effect = catalog.require(ability)
    on = is_active(effect, entry_effects=True, active_later=active_later)
    if effect.kind is AbilityEffectKind.SPEED_WEATHER and weather is effect.weather:
        return SpeedEffects(effect.multiplier, 0, (effect.ability_id,))
    if effect.kind is AbilityEffectKind.SPEED_AFTER_ITEM and on:
        return SpeedEffects(effect.multiplier, 0, (effect.ability_id,))
    if effect.kind is AbilityEffectKind.SPEED_RANK_PER_TURN and on:
        return SpeedEffects(NEUTRAL, effect.rank, (effect.ability_id,))
    return SpeedEffects(NEUTRAL, 0, ())


def battle_form(catalog: AbilityCatalog, ability: str, *, attacking: bool) -> str | None:
    """배틀스위치처럼 공격·방어에 따라 폼이 바뀌는 특성이면 그 폼 id. 아니면 None."""
    effect = catalog.require(ability)
    if effect.kind is not AbilityEffectKind.FORM_ON_ATTACK:
        return None
    return effect.attacking_form if attacking else effect.defending_form
