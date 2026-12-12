"""대면 계산 — 내 샘플 하나 대 상대 샘플 하나 (ADR-029 B-1b).

막 마주친 첫 턴(ADR-030)을 기준으로 다음을 계산한다.

1. 등장·메가진화 특성이 남긴 상태 — `abilities.resolve_first_turn()`
2. 스피드 — 첫 턴 폼의 실수치, 도구, 특성
3. 양방향 데미지 — 기술마다 16 roll 과 확정타 판정

기본 줄 외에 **반대 상태의 줄**을 함께 만든다 (ADR-030).

- `ENTRY_OFF` : 등장 즉시 발동 특성이 꺼진 줄 (교체로 들어온 장면에 가깝다)
- `LATER_ON` : 시간이 지나야 발동하는 특성이 켜진 줄 (맹화, 독폭주 등)
- `SPEED_TIE_ORDER` : 동속이라 특성 발동 순서가 갈려 결과가 다른 줄
- `BLADE_DEFENSE` : 킬가르도가 블레이드폼으로 맞는 줄 (2026-12-10 사용자 요청)

교체로 들어오는 장면(`evaluate_switch_in`)은 따로 계산한다 (ADR-029 B-3).

곱셈은 여기서 하지 않는다. 실수치 단계 보정은 `stats`, 데미지 배율은 `damage.calculate()` 가
맡는다 (ADR-007, ADR-034). 이 모듈은 재료를 모아 넘기고 결과를 묶는다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from enum import Enum
from typing import Final

from app.domain.abilities import (
    AbilityCatalog,
    AbilityEffectKind,
    AbilityEvent,
    AbilityScene,
    AttackEffects,
    BattlerView,
    Combatant,
    FirstTurn,
    Terrain,
    ability_id,
    battle_form,
    is_grounded,
    resolve_attack,
    resolve_first_turn,
    resolve_switch_in,
    speed_effects,
)
from app.domain.damage import ROLL_COUNT, Weather, calculate
from app.domain.effort import EffortSpread
from app.domain.items import (
    ItemEffect,
    ItemEffectKind,
    defensive_boosts,
    grants_immunity,
    offensive_boosts,
    stat_multiplier,
)
from app.domain.models import Attacker, Defender, MoveCategory
from app.domain.movedex import MoveEntry
from app.domain.nature import NatureModifier, NatureSpec, StatKey
from app.domain.pokedex import Pokedex, PokemonSpec
from app.domain.speed import TurnOrder, resolve_order
from app.domain.stats import apply_rank_stage, apply_stat_multiplier, calc_hp, calc_stat
from app.domain.typechart import PokemonType, TypeChart, effectiveness

NEUTRAL: Final[float] = 1.0
ME: Final[int] = 0
THEM: Final[int] = 1
#: 쓰러뜨릴 수 없을 때 정렬에 쓰는 타수. 실제 타수로 표시하지 않는다.
UNREACHABLE_HITS: Final[int] = 99

_OFFENSIVE: Final[dict[MoveCategory, StatKey]] = {
    MoveCategory.PHYSICAL: StatKey.ATTACK,
    MoveCategory.SPECIAL: StatKey.SP_ATTACK,
}
_DEFENSIVE: Final[dict[MoveCategory, StatKey]] = {
    MoveCategory.PHYSICAL: StatKey.DEFENSE,
    MoveCategory.SPECIAL: StatKey.SP_DEFENSE,
}


# ---------------------------------------------------------------------------
# 입력
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BattleBuild:
    """한쪽 샘플.

    `entry` 는 등장하는 폼(기본 폼), `mega` 는 첫 턴에 메가진화하는 폼이다(메가스톤을 들었을 때).
    `ability` 는 등장 폼의 특성 id 이고, 메가 폼의 특성은 `mega` 의 특성에서 읽는다.
    """

    entry: PokemonSpec
    spread: EffortSpread
    nature: NatureSpec
    ability: str
    moves: tuple[MoveEntry, ...]
    item: ItemEffect | None = None
    mega: PokemonSpec | None = None

    @property
    def mega_ability(self) -> str | None:
        if self.mega is None:
            return None
        return ability_id(self.mega.abilities[0])

    @property
    def battle_spec(self) -> PokemonSpec:
        """첫 턴의 폼 — 메가진화했으면 메가 폼."""
        return self.mega if self.mega is not None else self.entry


@dataclass(frozen=True)
class MatchupContext:
    """대면 계산에 필요한 정적 데이터. 시드에서 한 번 만들어 재사용한다."""

    chart: TypeChart
    abilities: AbilityCatalog
    pokedex: Pokedex


def actual_stat(spec: PokemonSpec, spread: EffortSpread, nature: NatureSpec, stat: StatKey) -> int:
    """종족값·포인트·성격으로 실수치를 낸다 (CLAUDE.md 5-1)."""
    base = spec.base_stats.of(stat)
    points = spread.points_for(stat)
    if stat is StatKey.HP:
        return calc_hp(base, points)
    return calc_stat(base, points, nature.modifiers().get(stat, NatureModifier.NEUTRAL))


# ---------------------------------------------------------------------------
# 확정타 — 첫 타만 다른 경우
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Knockout:
    """확정타 판정. `hits_min` 은 최고 roll, `hits_max` 는 최저 roll 기준이다.

    쓰러뜨릴 수 없으면(무효) 둘 다 None 이다.
    """

    summary: str
    ohko_chance: float
    hits_min: int | None
    hits_max: int | None


def knockout(
    first: tuple[int, ...],
    later: tuple[int, ...],
    hp: int,
    *,
    survives_from_full: bool = False,
    first_hit_fixed: int | None = None,
) -> Knockout:
    """첫 타와 이후 타의 데미지가 다를 수 있는 확정타 판정.

    - 멀티스케일: 첫 타만 반감 → `first` 와 `later` 가 다르다.
    - 옹골참·기합의띠: HP 가 가득일 때 쓰러질 공격을 HP 1 로 버틴다 → `survives_from_full`.
    - 탈: 첫 공격을 막고 최대 HP 의 1/8 이 깎인다 → `first_hit_fixed`.

    첫 타와 이후 타가 같고 특수 규칙이 없으면 `damage.calculate()` 의 판정과 같다
    (테스트가 이 관계를 확인한다).
    """
    if first[-1] <= 0 and later[-1] <= 0:
        return Knockout("효과 없음", 0.0, None, None)

    def hits(first_damage: int, later_damage: int) -> int | None:
        dealt = first_hit_fixed if first_hit_fixed is not None else first_damage
        if survives_from_full and dealt >= hp:
            dealt = hp - 1
        remaining = hp - dealt
        if remaining <= 0:
            return 1
        if later_damage <= 0:
            return None
        return 1 + math.ceil(remaining / later_damage)

    hits_min = hits(first[-1], later[-1])
    hits_max = hits(first[0], later[0])
    blocked = survives_from_full or first_hit_fixed is not None
    ohko = 0.0 if blocked else sum(1 for roll in first if roll >= hp) / ROLL_COUNT

    if hits_min is None:
        return Knockout("효과 없음", 0.0, None, None)
    if hits_max is None:
        return Knockout(f"난수 {hits_min}타", ohko, hits_min, None)
    if hits_min == hits_max:
        return Knockout(f"확정 {hits_min}타", ohko, hits_min, hits_max)
    if hits_min == 1:
        return Knockout(f"난수 1타 ({ohko * 100:.1f}%)", ohko, hits_min, hits_max)
    return Knockout(f"난수 {hits_min}타", ohko, hits_min, hits_max)


# ---------------------------------------------------------------------------
# 출력
# ---------------------------------------------------------------------------


class ScenarioKind(Enum):
    BASE = "base"
    SPEED_TIE_ORDER = "speed_tie_order"
    ENTRY_OFF = "entry_off"
    LATER_ON = "later_on"
    BLADE_DEFENSE = "blade_defense"
    SWITCH_IN = "switch_in"


@dataclass(frozen=True)
class AttackLine:
    """기술 하나의 결과. 퍼센트는 첫 타 기준이다."""

    move_id: str
    move_type: PokemonType
    min_percent: float
    max_percent: float
    knockout: Knockout
    applied: tuple[str, ...]
    unmodeled: tuple[str, ...]
    #: HP 가 가득일 때 쓰러질 공격을 HP 1 로 버티게 한 도구 (기합의띠). 실제로 버틴 경우에만 채운다.
    #: 확정타가 데미지 % 와 달라 보이는 이유를 화면에 적기 위해서다 (2026-12-12 사용자 질문:
    #: "난수 1타인데 왜 확정 2타로 표시되는거야?"). 특성(옹골참)은 `applied` 에 이미 실린다.
    held_by: str | None = None


@dataclass(frozen=True)
class Scenario:
    """한 줄. `side` / `ability` 는 이 줄을 만든 특성(기본 줄이면 None)이다."""

    kind: ScenarioKind
    side: int | None
    ability: str | None
    weather: Weather
    terrain: Terrain
    my_speed: int
    their_speed: int
    order: TurnOrder
    mine: tuple[AttackLine, ...]
    theirs: tuple[AttackLine, ...]
    events: tuple[AbilityEvent, ...]


@dataclass(frozen=True)
class Matchup:
    scenarios: tuple[Scenario, ...]

    @property
    def base(self) -> Scenario:
        return self.scenarios[0]


def best_hits(lines: tuple[AttackLine, ...]) -> int:
    """가장 빨리 쓰러뜨리는 기술의 확정 타수. 못 쓰러뜨리면 UNREACHABLE_HITS."""
    guaranteed = [line.knockout.hits_max for line in lines if line.knockout.hits_max is not None]
    return min(guaranteed, default=UNREACHABLE_HITS)


_ORDER_RANK: Final[dict[TurnOrder, int]] = {
    TurnOrder.SLOWER: 0,  # 상대가 먼저 — 가장 위협적
    TurnOrder.SPEED_TIE: 1,
    TurnOrder.FASTER: 2,
}


def threat_key(scenario: Scenario) -> tuple[int, int, int]:
    """위협 정렬 키 — 작을수록 위협적 (2026-12-10 사용자 결정).

    1. 상대가 나를 쓰러뜨리는 확정 타수 (적을수록)
    2. 스피드 (상대가 빠를수록)
    3. 내가 상대를 쓰러뜨리는 확정 타수 (많을수록)
    """
    return (
        best_hits(scenario.theirs),
        _ORDER_RANK[scenario.order],
        -best_hits(scenario.mine),
    )


# ---------------------------------------------------------------------------
# 계산
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Side:
    """한 줄을 계산할 때 한쪽의 상태."""

    build: BattleBuild
    ability: str
    attack_form: PokemonSpec
    defense_form: PokemonSpec


def _forms(
    context: MatchupContext, build: BattleBuild, ability: str, *, blade_defense: bool
) -> tuple[PokemonSpec, PokemonSpec]:
    """공격할 때 폼과 맞을 때 폼. 배틀스위치만 둘이 다르다."""
    spec = build.battle_spec
    attacking = battle_form(context.abilities, ability, attacking=True)
    # 맞을 때는 실드폼이 기본이고, BLADE_DEFENSE 줄에서만 블레이드폼으로 맞는다.
    defending = battle_form(context.abilities, ability, attacking=blade_defense)
    return (
        context.pokedex.get(attacking) if attacking is not None else spec,
        context.pokedex.get(defending) if defending is not None else spec,
    )


def _item_kind(item: ItemEffect | None, kind: ItemEffectKind) -> bool:
    return item is not None and item.kind is kind


def _speed(
    context: MatchupContext, side: _Side, turn: FirstTurn, active_later: frozenset[str]
) -> int:
    build = side.build
    raw = actual_stat(side.attack_form, build.spread, build.nature, StatKey.SPEED)
    effect = speed_effects(
        context.abilities, side.ability, weather=turn.weather, active_later=active_later
    )
    speed = apply_rank_stage(raw, effect.rank_delta) if effect.rank_delta else raw
    if _item_kind(build.item, ItemEffectKind.SPEED) and build.item is not None:
        speed = apply_stat_multiplier(speed, build.item.multiplier)
    if effect.multiplier != NEUTRAL:
        speed = apply_stat_multiplier(speed, effect.multiplier)
    return speed


def _entry_speed(build: BattleBuild) -> int:
    """특성 발동 순서를 정하는 등장 시점 스피드 (기본 폼, 도구 반영)."""
    speed = actual_stat(build.entry, build.spread, build.nature, StatKey.SPEED)
    if build.item is not None and build.item.kind is ItemEffectKind.SPEED:
        speed = apply_stat_multiplier(speed, build.item.multiplier)
    return speed


def _combatant(build: BattleBuild) -> Combatant:
    return Combatant(
        ability=build.ability,
        speed=_entry_speed(build),
        defense=actual_stat(build.entry, build.spread, build.nature, StatKey.DEFENSE),
        special_defense=actual_stat(build.entry, build.spread, build.nature, StatKey.SP_DEFENSE),
        mega_ability=build.mega_ability,
    )


@dataclass(frozen=True)
class _Hit:
    """기술 하나의 결과와, 한 번 맞았을 때 깎일 수 있는 최대 HP(교체 판정용)."""

    line: AttackLine
    worst_dealt: int


def _attack(
    context: MatchupContext,
    attacker: _Side,
    attacker_index: int,
    defender: _Side,
    defender_index: int,
    move: MoveEntry,
    turn: FirstTurn,
    *,
    entry_effects: bool,
    active_later: frozenset[str],
    damaged_hp: int | None = None,
) -> _Hit:
    """`damaged_hp` 는 방어 측이 이미 한 번 맞아 남은 HP 다.

    이미 맞았으니 첫 타 전용 효과(멀티스케일·옹골참·기합의띠·탈)는 없고, 확정타는 남은 HP 로
    센다. 퍼센트는 최대 HP 기준 그대로다.
    """
    catalog = context.abilities
    a_build, d_build = attacker.build, defender.build
    a_form, d_form = attacker.attack_form, defender.defense_form
    a_view = BattlerView(
        ability=attacker.ability,
        types=a_form.types,
        grounded=is_grounded(
            catalog,
            attacker.ability,
            a_form.types,
            floating_item=_item_kind(a_build.item, ItemEffectKind.TYPE_IMMUNITY),
        ),
    )
    d_view = BattlerView(
        ability=defender.ability,
        types=d_form.types,
        grounded=is_grounded(
            catalog,
            defender.ability,
            d_form.types,
            floating_item=_item_kind(d_build.item, ItemEffectKind.TYPE_IMMUNITY),
        ),
    )

    def effects_for(first_hit: bool) -> AttackEffects:
        return resolve_attack(
            catalog,
            a_view,
            d_view,
            move,
            weather=turn.weather,
            terrain=turn.terrain,
            first_hit=first_hit,
            entry_effects=entry_effects,
            active_later=active_later,
        )

    fresh = damaged_hp is None
    first_effects = effects_for(fresh)
    spec = first_effects.move
    hp = actual_stat(d_form, d_build.spread, d_build.nature, StatKey.HP)
    type_effect = effectiveness(context.chart, spec.move_type, d_form.types)
    item_boosts = offensive_boosts(a_build.item, spec.move_type, type_effect) + defensive_boosts(
        d_build.item, spec.move_type, type_effect
    )
    immune = first_effects.is_immune or grants_immunity(d_build.item, spec.move_type)

    def rolls(effects: AttackEffects) -> tuple[int, ...]:
        offensive_key = _OFFENSIVE[spec.category]
        defensive_key = _DEFENSIVE[spec.category]
        attack = actual_stat(a_form, a_build.spread, a_build.nature, offensive_key)
        if not effects.ignore_attacker_ranks:
            attack = apply_rank_stage(attack, turn.stage(attacker_index, offensive_key))
        # 특성·날씨·도구의 실수치 배율은 한 곱으로 모아 한 번 반올림한다 (items.STAT).
        attack_multiplier = effects.attack_multiplier * stat_multiplier(a_build.item, offensive_key)
        if attack_multiplier != NEUTRAL:
            attack = apply_stat_multiplier(attack, attack_multiplier)
        defense = actual_stat(d_form, d_build.spread, d_build.nature, defensive_key)
        if not effects.ignore_defender_ranks:
            defense = apply_rank_stage(defense, turn.stage(defender_index, defensive_key))
        defense_multiplier = effects.defense_multiplier * stat_multiplier(
            d_build.item, defensive_key
        )
        if defense_multiplier != NEUTRAL:
            defense = apply_stat_multiplier(defense, defense_multiplier)
        result = calculate(
            context.chart,
            Attacker(attack_stat=attack, special_attack_stat=attack, types=a_form.types),
            Defender(
                defense_stat=defense,
                special_defense_stat=defense,
                hp_stat=hp,
                types=d_form.types,
            ),
            effects.move,
            weather=effects.weather,
            is_immune=immune,
            field_multiplier=effects.field,
            ability=effects.boosts,
            item=item_boosts,
            stab=effects.stab,
        )
        return result.rolls

    first = rolls(first_effects)
    later_effects = effects_for(False)
    later = first if later_effects == first_effects else rolls(later_effects)

    chip: int | None = None
    if fresh and first_effects.first_hit_block:
        disguise = catalog.require(defender.ability)
        if disguise.chip_denominator:
            chip = hp // disguise.chip_denominator
    item_guard = fresh and _item_kind(d_build.item, ItemEffectKind.KO_GUARD)
    guard = fresh and (first_effects.ko_guard or item_guard)
    current_hp = hp if damaged_hp is None else damaged_hp

    outcome = knockout(
        first,
        later,
        current_hp,
        survives_from_full=guard,
        first_hit_fixed=chip,
    )
    worst = chip if chip is not None else first[-1]
    # 특성으로도 버티면 특성이 먼저 실린다(applied). 도구는 그 특성이 없을 때만 이유로 적는다.
    held_by = (
        d_build.item.item_id
        if item_guard
        and d_build.item is not None
        and not first_effects.ko_guard
        and worst >= current_hp
        else None
    )
    if guard and worst >= current_hp:
        worst = current_hp - 1
    line = AttackLine(
        move_id=move.move_id,
        move_type=spec.move_type,
        min_percent=first[0] / hp * 100,
        max_percent=first[-1] / hp * 100,
        knockout=outcome,
        applied=first_effects.applied,
        unmodeled=first_effects.unmodeled,
        held_by=held_by,
    )
    return _Hit(line=line, worst_dealt=worst)


def _scenario(
    context: MatchupContext,
    me: BattleBuild,
    them: BattleBuild,
    turn: FirstTurn,
    kind: ScenarioKind,
    *,
    side: int | None = None,
    ability: str | None = None,
    entry_effects: bool = True,
    active_later: frozenset[str] = frozenset(),
    blade_defense_side: int | None = None,
    my_hp: int | None = None,
) -> Scenario:
    sides: list[_Side] = []
    for index, build in enumerate((me, them)):
        current = turn.abilities[index]
        attack_form, defense_form = _forms(
            context, build, current, blade_defense=blade_defense_side == index
        )
        sides.append(_Side(build, current, attack_form, defense_form))
    mine_side, their_side = sides

    my_speed = _speed(context, mine_side, turn, active_later)
    their_speed = _speed(context, their_side, turn, active_later)

    def lines(
        attacker: _Side, a_index: int, defender: _Side, d_index: int, damaged_hp: int | None
    ) -> tuple[AttackLine, ...]:
        return tuple(
            _attack(
                context,
                attacker,
                a_index,
                defender,
                d_index,
                move,
                turn,
                entry_effects=entry_effects,
                active_later=active_later,
                damaged_hp=damaged_hp,
            ).line
            for move in attacker.build.moves
        )

    return Scenario(
        kind=kind,
        side=side,
        ability=ability,
        weather=turn.weather,
        terrain=turn.terrain,
        my_speed=my_speed,
        their_speed=their_speed,
        order=resolve_order(my_speed, their_speed),
        mine=lines(mine_side, ME, their_side, THEM, None),
        theirs=lines(their_side, THEM, mine_side, ME, my_hp),
        events=turn.events,
    )


def _abilities_of(build: BattleBuild) -> tuple[str, ...]:
    return (build.ability,) if build.mega_ability is None else (build.ability, build.mega_ability)


def evaluate_base(context: MatchupContext, me: BattleBuild, them: BattleBuild) -> Scenario:
    """기본 줄 하나만 계산한다. `evaluate(...).base` 와 같은 값이다.

    노력치 후보 탐색(`tuning.py`)이 포인트마다 판정할 때 쓴다 — 반대 상태 줄까지 매번
    계산하면 탐색이 몇 배 느려진다 (ADR-032).
    """
    turns = resolve_first_turn(context.abilities, _combatant(me), _combatant(them))
    return _scenario(context, me, them, turns[0], ScenarioKind.BASE)


def evaluate(context: MatchupContext, me: BattleBuild, them: BattleBuild) -> Matchup:
    """기본 줄과 반대 상태의 줄을 모두 계산한다. 첫 번째가 기본 줄이다."""
    catalog = context.abilities
    turns = resolve_first_turn(catalog, _combatant(me), _combatant(them))
    base_turn = turns[0]
    scenarios = [_scenario(context, me, them, base_turn, ScenarioKind.BASE)]
    scenarios.extend(
        _scenario(context, me, them, turn, ScenarioKind.SPEED_TIE_ORDER) for turn in turns[1:]
    )

    has_entry = any(
        catalog.require(key).scene is AbilityScene.ON_ENTRY
        for build in (me, them)
        for key in _abilities_of(build)
    )
    if has_entry:
        (off_turn, *_) = resolve_first_turn(
            catalog, _combatant(me), _combatant(them), entry_effects=False
        )
        scenarios.append(
            _scenario(context, me, them, off_turn, ScenarioKind.ENTRY_OFF, entry_effects=False)
        )

    for index in (ME, THEM):
        effect = catalog.require(base_turn.abilities[index])
        if effect.scene is AbilityScene.LATER and effect.kind is not AbilityEffectKind.UNMODELED:
            scenarios.append(
                _scenario(
                    context,
                    me,
                    them,
                    base_turn,
                    ScenarioKind.LATER_ON,
                    side=index,
                    ability=effect.ability_id,
                    active_later=frozenset({effect.ability_id}),
                )
            )
        if effect.kind is AbilityEffectKind.FORM_ON_ATTACK:
            scenarios.append(
                _scenario(
                    context,
                    me,
                    them,
                    base_turn,
                    ScenarioKind.BLADE_DEFENSE,
                    side=index,
                    ability=effect.ability_id,
                    blade_defense_side=index,
                )
            )
    return Matchup(scenarios=tuple(scenarios))


# ---------------------------------------------------------------------------
# 교체로 들어오는 장면 (ADR-029 B-3)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SwitchIn:
    """내가 교체로 들어와 상대 기술을 한 번 맞고, 다음 턴부터 대면하는 장면.

    - `hit` : 교체 턴에 맞는 기술 — 상대 기술 중 내게 가장 아픈 것(최고 roll 기준).
      상대에게 계산할 공격 기술이 없으면 None 이다.
    - `remaining` : 그 기술을 최고 roll 로 맞고 남는 HP. 0 이면 교체로 받지 못한다.
    - `duel` : 다음 턴 상태(메가진화 후). `theirs` 의 확정타는 `remaining` 에서 센다.
      `remaining` 이 0 이면 대면이 성립하지 않는다 — `duel` 은 HP 1 로 계산한 참고값이다.
    """

    hit: AttackLine | None
    hp: int
    remaining: int
    duel: Scenario


def evaluate_switch_in(
    context: MatchupContext, incoming: BattleBuild, standing: BattleBuild
) -> SwitchIn:
    """`incoming`(나) 이 `standing`(상대) 앞에 교체로 들어온다 (2026-12-10 사용자 확인).

    교체 턴에는 메가진화하지 못하고 기본 폼으로 맞는다. 내 등장 특성은 맞기 전에 발동하고,
    상대가 등장할 때 쓴 위협 등은 내게 걸리지 않는다 (`abilities.resolve_switch_in`).
    """
    entry_form = replace(incoming, mega=None)
    switch_turn, next_turn = resolve_switch_in(
        context.abilities,
        _combatant(entry_form),
        _combatant(standing),
    )

    def side(build: BattleBuild, index: int, turn: FirstTurn) -> _Side:
        current = turn.abilities[index]
        attack_form, defense_form = _forms(context, build, current, blade_defense=False)
        return _Side(build, current, attack_form, defense_form)

    mine = side(entry_form, ME, switch_turn)
    theirs = side(standing, THEM, switch_turn)
    hp = actual_stat(entry_form.entry, incoming.spread, incoming.nature, StatKey.HP)
    hits = [
        _attack(
            context,
            theirs,
            THEM,
            mine,
            ME,
            move,
            switch_turn,
            entry_effects=True,
            active_later=frozenset(),
        )
        for move in standing.moves
    ]
    hardest = max(hits, key=lambda hit: hit.worst_dealt, default=None)
    remaining = hp if hardest is None else max(0, hp - hardest.worst_dealt)
    duel = _scenario(
        context,
        incoming,
        standing,
        next_turn,
        ScenarioKind.SWITCH_IN,
        my_hp=max(remaining, 1),
    )
    return SwitchIn(
        hit=None if hardest is None else hardest.line,
        hp=hp,
        remaining=remaining,
        duel=duel,
    )
