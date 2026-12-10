"""파티 빌더 — 위협 목록 유스케이스 (ADR-029 B-1c).

메타 상위 포켓몬마다 상대 샘플을 합성하고(`domain.samples`), 내 샘플과 첫 턴 대면을
계산해(`domain.matchup`) 위협적인 순서로 돌려준다.

★ 숫자는 전부 도메인이 만든다 ★ 이 파일은 메타 JSONB 를 도메인 입력으로 바꾸고,
결과에 한글명·출처·전제를 붙인다. 곱셈·확정타 판정은 하나도 없다 (CLAUDE.md 1-1).

★ 한글명이 없으면 null ★ 영문 id 를 한글명 자리에 넣지 않는다 (services/meta.py 와 같다).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import seed
from app.domain import effort
from app.domain.abilities import AbilityScene, Terrain, ability_id
from app.domain.damage import Weather
from app.domain.effort import EffortSpread
from app.domain.exceptions import UnresolvedBattleForm
from app.domain.items import ItemEffectKind
from app.domain.matchup import (
    AttackLine,
    BattleBuild,
    MatchupContext,
    Scenario,
    ScenarioKind,
    actual_stat,
    evaluate,
    threat_key,
)
from app.domain.movedex import MoveEntry
from app.domain.names import NameMap
from app.domain.nature import StatKey
from app.domain.samples import (
    MetaDistribution,
    RatedOption,
    RatedSpread,
    Sample,
    select_moves,
    synthesize,
)
from app.domain.speed import TurnOrder
from app.ingestion import attribution as attribution_registry
from app.repositories import meta as repo
from app.schemas.builder import (
    AttackOut,
    BuildDefaultOut,
    BuildIn,
    ChoiceOut,
    MyBuildOut,
    NamedOptionOut,
    OpponentThreatOut,
    RatedOptionOut,
    SampleOut,
    SampleThreatOut,
    ScenarioOut,
    SpreadChoiceOut,
    SpreadIn,
    ThreatDetailOut,
    ThreatListOut,
    ThreatRequest,
)
from app.schemas.meta import AttributionOut
from app.services.exceptions import (
    InvalidBuildError,
    PokemonNotInSnapshotError,
    SnapshotNotFoundError,
)
from app.services.meta import _attributions as meta_attributions
from app.services.meta import _notation, _option_rows, _snapshot_out, _spread_rows

#: 상대 기술은 채용률 10% 이상, 최대 4개 (2026-12-10 사용자 결정).
OPPONENT_MOVE_MIN_RATE: Final[float] = 10.0
MOVE_LIMIT: Final[int] = 4

_WEATHER_KO: Final[dict[Weather, str]] = {
    Weather.CLEAR: "없음",
    Weather.SUN: "쾌청",
    Weather.RAIN: "비",
    Weather.SAND: "모래바람",
    Weather.SNOW: "설경",
}
_TERRAIN_KO: Final[dict[Terrain, str]] = {
    Terrain.NONE: "없음",
    Terrain.GRASSY: "그래스필드",
    Terrain.PSYCHIC: "사이코필드",
    Terrain.ELECTRIC: "일렉트릭필드",
}
_ORDER_OUT: Final[dict[TurnOrder, str]] = {
    TurnOrder.FASTER: "faster",
    TurnOrder.SLOWER: "slower",
    TurnOrder.SPEED_TIE: "tie",
}
_FIXED_LABELS: Final[dict[ScenarioKind, str]] = {
    ScenarioKind.BASE: "기본 (막 마주친 첫 턴)",
    ScenarioKind.SPEED_TIE_ORDER: "동속 — 특성 발동 순서가 반대인 경우",
    ScenarioKind.ENTRY_OFF: "등장 특성 없음 (교체로 들어온 경우)",
}

#: 모든 위협 목록에 붙는 전제 (CLAUDE.md 1-3, ADR-029, ADR-030).
BASE_ASSUMPTIONS: Final[tuple[str, ...]] = (
    "막 마주친 첫 턴 기준이다. 등장 즉시 발동하는 특성(위협·날씨·필드)은 켜고, "
    "시간이 지나야 발동하는 특성(맹화·독폭주·가속 등)은 끈 줄이 기본이다. "
    "반대 상태는 별도 줄로 보여준다.",
    "상대 샘플은 메타의 노력치 배분·성격·도구·특성 채용률을 조합한 합성 샘플이다. "
    "그 조합을 실제로 쓰는 사람이 있다는 뜻이 아니며, 조합의 확률은 계산하지 않는다.",
    "상대 기술은 채용률 10% 이상인 공격 기술 최대 4개다.",
    "메가스톤을 든 샘플은 첫 턴에 메가진화한 폼으로 계산한다. 등장할 때의 특성은 기본 폼의 것이다.",
    "급소·화상·벽·랭크업 기술·교체는 반영하지 않았다.",
    "특성·도구 수치 일부는 본가 값을 가정했다(챔피언스 미확인).",
)


@lru_cache(maxsize=1)
def _context() -> MatchupContext:
    return MatchupContext(
        chart=seed.type_chart(), abilities=seed.ability_catalog(), pokedex=seed.pokedex()
    )


def _name(names: NameMap, key: str) -> str | None:
    return names.ko(key) if names.has(key) else None


def _named(names: NameMap, key: str) -> NamedOptionOut:
    return NamedOptionOut(option_id=key, name_ko=_name(names, key))


# ---------------------------------------------------------------------------
# 메타 JSONB → 도메인 입력
# ---------------------------------------------------------------------------


def _rated(value: Any) -> tuple[RatedOption, ...]:
    return tuple(
        RatedOption(row["id"], float(row.get("rate") or 0.0)) for row in _option_rows(value)
    )


def _spread(points: dict[str, Any]) -> EffortSpread:
    return EffortSpread(
        hp=int(points.get("hp", 0)),
        attack=int(points.get("attack", 0)),
        defense=int(points.get("defense", 0)),
        sp_attack=int(points.get("sp_attack", 0)),
        sp_defense=int(points.get("sp_defense", 0)),
        speed=int(points.get("speed", 0)),
    )


def _distribution(data: dict[str, Any]) -> MetaDistribution:
    rates = data.get("option_rates") or {}
    return MetaDistribution(
        spreads=tuple(
            RatedSpread(_spread(row.get("points") or {}), float(row.get("rate") or 0.0))
            for row in _spread_rows(data.get("spreads"))
        ),
        natures=_rated(rates.get("natures")),
        items=_rated(rates.get("items")),
        abilities=_rated(rates.get("abilities")),
        moves=_rated(rates.get("moves")),
    )


# ---------------------------------------------------------------------------
# 전제 수집
# ---------------------------------------------------------------------------


@dataclass
class _Notes:
    """계산 중 만난 '반영 안 된 것'. 끝에 assumptions 문장으로 바꾼다."""

    abilities: set[str] = field(default_factory=set)
    items: set[str] = field(default_factory=set)
    skipped_moves: set[str] = field(default_factory=set)
    unresolved: set[str] = field(default_factory=set)

    def sentences(self) -> list[str]:
        out = list(BASE_ASSUMPTIONS)
        if self.abilities:
            names = _names_of(seed.ability_name_map(), self.abilities)
            out.append(f"다음 특성의 효과는 계산에 반영하지 않았다: {names}")
        if self.items:
            names = _names_of(seed.item_name_map(), self.items)
            out.append(f"다음 도구의 효과는 계산에 반영하지 않았다: {names}")
        if self.skipped_moves:
            names = _names_of(seed.move_name_map(), self.skipped_moves)
            out.append(f"위력이 상황에 따라 정해지거나 변화 기술이라 계산하지 않은 기술: {names}")
        if self.unresolved:
            out.append(
                "출처끼리 메가 폼이 맞지 않아 계산하지 않은 샘플이 있다: "
                + ", ".join(sorted(self.unresolved))
            )
        return out


def _names_of(names: NameMap, keys: Iterable[str]) -> str:
    return ", ".join(sorted(_name(names, key) or key for key in keys))


def _note_line(notes: _Notes, line: AttackLine) -> None:
    notes.abilities.update(line.unmodeled)


def _note_build(notes: _Notes, build: BattleBuild, item_id: str | None) -> None:
    if (
        item_id is not None
        and build.item is not None
        and build.item.kind is ItemEffectKind.UNMODELED
        and build.mega is None
    ):
        notes.items.add(item_id)


# ---------------------------------------------------------------------------
# 내 샘플
# ---------------------------------------------------------------------------


def _my_build(request: BuildIn, notes: _Notes) -> BattleBuild:
    """요청을 검증해 도메인 샘플로 만든다. 불가능한 샘플은 계산하지 않는다."""
    pokedex = seed.pokedex()
    spec = pokedex.get(request.pokemon_id)
    if spec.battle_only:
        raise InvalidBuildError(
            f"{request.pokemon_id!r} 는 배틀 중에만 되는 폼이다. 기본 폼과 메가스톤으로 고른다."
        )
    allowed = {ability_id(name) for name in spec.abilities}
    if request.ability not in allowed:
        raise InvalidBuildError(
            f"{request.pokemon_id!r} 는 특성 {request.ability!r} 를 가질 수 없다: {sorted(allowed)}"
        )
    spread = EffortSpread(**request.spread.model_dump())
    effort.validate(spread)
    unlearnable = seed.learnset().unlearnable(request.pokemon_id, tuple(request.moves))
    if unlearnable:
        raise InvalidBuildError(f"{request.pokemon_id!r} 가 배울 수 없는 기술: {list(unlearnable)}")

    dex = seed.move_dex()
    moves: list[MoveEntry] = []
    for move_id in request.moves:
        entry = dex.get(move_id)
        if entry.is_damaging and not entry.has_variable_power:
            moves.append(entry)
        else:
            notes.skipped_moves.add(move_id)

    item = None
    mega = None
    if request.item is not None:
        item = seed.item_catalog().get(request.item)
        if item is None:
            raise InvalidBuildError(f"모르는 도구: {request.item!r}")
        mega_id = seed.battle_forms().mega_form(request.pokemon_id, request.item)
        mega = pokedex.get(mega_id) if mega_id is not None else None

    build = BattleBuild(
        entry=spec,
        spread=spread,
        nature=seed.nature_catalog().get(request.nature),
        ability=request.ability,
        moves=tuple(moves),
        item=item,
        mega=mega,
    )
    _note_build(notes, build, request.item)
    return build


def _my_build_out(build: BattleBuild) -> MyBuildOut:
    spec = build.battle_spec
    return MyBuildOut(
        form=_named(seed.pokemon_name_map(), spec.showdown_id),
        speed=actual_stat(spec, build.spread, build.nature, StatKey.SPEED),
        hp=actual_stat(spec, build.spread, build.nature, StatKey.HP),
    )


# ---------------------------------------------------------------------------
# 상대 샘플
# ---------------------------------------------------------------------------


def _opponent_builds(
    pokemon_id: str, data: dict[str, Any], notes: _Notes
) -> list[tuple[Sample, BattleBuild]]:
    pokedex = seed.pokedex()
    forms = seed.battle_forms()
    distribution = _distribution(data)
    samples = synthesize(
        distribution,
        seed.nature_catalog(),
        mega_capable=forms.is_mega_capable(pokemon_id),
    )
    moves, skipped = select_moves(
        distribution.moves, seed.move_dex(), min_rate=OPPONENT_MOVE_MIN_RATE, limit=MOVE_LIMIT
    )
    notes.skipped_moves.update(skipped)
    spec = pokedex.get(pokemon_id)
    catalog = seed.item_catalog()

    builds: list[tuple[Sample, BattleBuild]] = []
    for sample in samples:
        item_id = sample.item.option_id if sample.item is not None else None
        mega = None
        if item_id is not None:
            try:
                mega_id = forms.mega_form(pokemon_id, item_id)
            except UnresolvedBattleForm:
                notes.unresolved.add(f"{pokemon_id}+{item_id}")
                continue
            mega = pokedex.get(mega_id) if mega_id is not None else None
        build = BattleBuild(
            entry=spec,
            spread=sample.spread.spread,
            nature=seed.nature_catalog().get(sample.nature.option_id),
            ability=sample.ability.option_id,
            moves=moves,
            item=catalog.get(item_id) if item_id is not None else None,
            mega=mega,
        )
        _note_build(notes, build, item_id)
        builds.append((sample, build))
    return builds


# ---------------------------------------------------------------------------
# 결과 → 응답
# ---------------------------------------------------------------------------


def _attack_out(line: AttackLine) -> AttackOut:
    abilities = seed.ability_name_map()
    return AttackOut(
        move=_named(seed.move_name_map(), line.move_id),
        move_type=line.move_type.value,
        min_percent=round(line.min_percent, 1),
        max_percent=round(line.max_percent, 1),
        summary=line.knockout.summary,
        ohko_chance=line.knockout.ohko_chance,
        hits_min=line.knockout.hits_min,
        hits_max=line.knockout.hits_max,
        abilities=[_named(abilities, key) for key in line.applied],
    )


def _scenario_out(scenario: Scenario) -> ScenarioOut:
    abilities = seed.ability_name_map()
    ability = _named(abilities, scenario.ability) if scenario.ability is not None else None
    if scenario.kind is ScenarioKind.LATER_ON:
        label = f"{(ability.name_ko if ability else None) or scenario.ability} 발동 시"
    elif scenario.kind is ScenarioKind.BLADE_DEFENSE:
        label = "블레이드폼으로 맞을 때"
    else:
        label = _FIXED_LABELS[scenario.kind]
    return ScenarioOut(
        kind=scenario.kind.value,
        label=label,
        side=None if scenario.side is None else ("me" if scenario.side == 0 else "them"),
        ability=ability,
        weather=_WEATHER_KO[scenario.weather],
        terrain=_TERRAIN_KO[scenario.terrain],
        my_speed=scenario.my_speed,
        their_speed=scenario.their_speed,
        order=_ORDER_OUT[scenario.order],  # type: ignore[arg-type]
        mine=[_attack_out(line) for line in scenario.mine],
        theirs=[_attack_out(line) for line in scenario.theirs],
    )


def _rated_out(names: NameMap, option: RatedOption) -> RatedOptionOut:
    return RatedOptionOut(
        option_id=option.option_id, name_ko=_name(names, option.option_id), rate=option.rate
    )


def _sample_out(sample: Sample, build: BattleBuild) -> SampleOut:
    points = {
        "hp": sample.spread.spread.hp,
        "attack": sample.spread.spread.attack,
        "defense": sample.spread.spread.defense,
        "sp_attack": sample.spread.spread.sp_attack,
        "sp_defense": sample.spread.spread.sp_defense,
        "speed": sample.spread.spread.speed,
    }
    return SampleOut(
        notation=_notation(points),
        spread_rate=sample.spread.rate,
        nature=_rated_out(seed.nature_name_map(), sample.nature),
        item=_rated_out(seed.item_name_map(), sample.item) if sample.item else None,
        ability=_rated_out(seed.ability_name_map(), sample.ability),
        form=_named(seed.pokemon_name_map(), build.battle_spec.showdown_id),
    )


def _commonly_active(build: BattleBuild) -> list[NamedOptionOut]:
    catalog = seed.ability_catalog()
    keys = [build.ability] + ([build.mega_ability] if build.mega_ability else [])
    return [
        _named(seed.ability_name_map(), key)
        for key in keys
        if catalog.require(key).commonly_active and catalog.require(key).scene is AbilityScene.LATER
    ]


@dataclass(frozen=True)
class _Evaluated:
    key: tuple[int, int, int]
    out: SampleThreatOut


def _evaluate_opponent(
    me: BattleBuild, pokemon_id: str, data: dict[str, Any], notes: _Notes
) -> list[_Evaluated]:
    context = _context()
    results: list[_Evaluated] = []
    for sample, build in _opponent_builds(pokemon_id, data, notes):
        matchup = evaluate(context, me, build)
        for scenario in matchup.scenarios:
            for line in (*scenario.mine, *scenario.theirs):
                _note_line(notes, line)
        results.append(
            _Evaluated(
                key=threat_key(matchup.base),
                out=SampleThreatOut(
                    sample=_sample_out(sample, build),
                    commonly_active=_commonly_active(build),
                    scenarios=[_scenario_out(s) for s in matchup.scenarios],
                ),
            )
        )
    # 같은 위협도면 합성 순서(채용률 곱 순)를 유지한다 — sort 는 안정 정렬이다.
    results.sort(key=lambda item: item.key)
    return results


# ---------------------------------------------------------------------------
# 유스케이스
# ---------------------------------------------------------------------------


async def _snapshot(session: AsyncSession, battle_format: str) -> repo.SnapshotInfo:
    snapshot = await repo.active_snapshot(session, battle_format=battle_format)
    if snapshot is None:
        raise SnapshotNotFoundError(f"'{battle_format}' 포맷의 활성 스냅샷이 없다")
    return snapshot


def _attributions(snapshot: repo.SnapshotInfo) -> list[AttributionOut]:
    """메타 출처 + 기술 수치 출처(op.gg). 데미지는 op.gg 기술 위력으로 계산한다 (ADR-009)."""
    opgg = attribution_registry.for_source("opgg")
    return [*meta_attributions(snapshot), AttributionOut(text=opgg.text, url=opgg.url)]


async def threat_list(session: AsyncSession, request: ThreatRequest) -> ThreatListOut:
    """메타 상위 포켓몬마다 가장 위협적인 샘플 하나를 대표로, 위협 순으로."""
    snapshot = await _snapshot(session, request.format)
    notes = _Notes()
    me = _my_build(request.build, notes)
    entries = await repo.ranked_entries(session, snapshot_id=snapshot.id, limit=request.limit)

    opponents: list[tuple[tuple[int, int, int], OpponentThreatOut]] = []
    for entry in entries:
        evaluated = _evaluate_opponent(me, entry.pokemon_id, entry.data, notes)
        if not evaluated:
            continue
        top = evaluated[0]
        opponents.append(
            (
                top.key,
                OpponentThreatOut(
                    pokemon_id=entry.pokemon_id,
                    name_ko=entry.name_ko or None,
                    rank=entry.rank,
                    sample_count=len(evaluated),
                    top=top.out,
                ),
            )
        )
    opponents.sort(key=lambda item: item[0])
    return ThreatListOut(
        snapshot=_snapshot_out(snapshot),
        attributions=_attributions(snapshot),
        assumptions=notes.sentences(),
        my_build=_my_build_out(me),
        opponents=[out for _, out in opponents],
    )


async def threat_detail(
    session: AsyncSession, request: ThreatRequest, opponent_id: str
) -> ThreatDetailOut:
    """상대 포켓몬 하나의 합성 샘플 전부를 위협 순으로."""
    snapshot = await _snapshot(session, request.format)
    notes = _Notes()
    me = _my_build(request.build, notes)
    entry = await repo.entry_for(session, snapshot_id=snapshot.id, pokemon_id=opponent_id)
    if entry is None:
        raise PokemonNotInSnapshotError(f"'{opponent_id}' 는 활성 스냅샷에 없다")
    evaluated = _evaluate_opponent(me, entry.pokemon_id, entry.data, notes)
    return ThreatDetailOut(
        snapshot=_snapshot_out(snapshot),
        attributions=_attributions(snapshot),
        assumptions=notes.sentences(),
        my_build=_my_build_out(me),
        pokemon_id=entry.pokemon_id,
        name_ko=entry.name_ko or None,
        samples=[item.out for item in evaluated],
    )


async def default_build(
    session: AsyncSession, *, battle_format: str, pokemon_id: str
) -> BuildDefaultOut:
    """메타 1위 조합 + 채용률 상위 공격 기술 4개 (2026-12-10 사용자 결정)."""
    snapshot = await _snapshot(session, battle_format)
    spec = seed.pokedex().get(pokemon_id)
    if spec.battle_only:
        raise InvalidBuildError(f"{pokemon_id!r} 는 배틀 중에만 되는 폼이다.")
    entry = await repo.entry_for(session, snapshot_id=snapshot.id, pokemon_id=pokemon_id)
    if entry is None:
        raise PokemonNotInSnapshotError(f"'{pokemon_id}' 는 활성 스냅샷에 없다")

    distribution = _distribution(entry.data)
    species_abilities = [ability_id(name) for name in spec.abilities]
    ability_rates = {o.option_id: o.rate for o in distribution.abilities}
    top_ability = next(
        (o.option_id for o in distribution.abilities if o.option_id in species_abilities),
        species_abilities[0],
    )
    moves, _ = select_moves(distribution.moves, seed.move_dex(), limit=MOVE_LIMIT)
    top_spread = distribution.spreads[0].spread if distribution.spreads else EffortSpread()
    nature_rates = {o.option_id: o.rate for o in distribution.natures}
    move_rates = {o.option_id: o.rate for o in distribution.moves}
    dex = seed.move_dex()
    learnable = [
        key
        for key in sorted(seed.learnset().moves_of(pokemon_id))
        if dex.has(key) and dex.get(key).is_damaging and not dex.get(key).has_variable_power
    ]
    learnable.sort(key=lambda key: -move_rates.get(key, -1.0))

    natures = seed.nature_name_map()
    abilities = seed.ability_name_map()
    items = seed.item_name_map()
    move_names = seed.move_name_map()
    return BuildDefaultOut(
        snapshot=_snapshot_out(snapshot),
        attributions=_attributions(snapshot),
        pokemon_id=pokemon_id,
        name_ko=entry.name_ko or None,
        build=BuildIn(
            pokemon_id=pokemon_id,
            item=distribution.items[0].option_id if distribution.items else None,
            ability=top_ability,
            nature=distribution.natures[0].option_id if distribution.natures else "hardy",
            spread=SpreadIn(**_points(top_spread)),
            moves=[m.move_id for m in moves] or learnable[:1],
        ),
        abilities=[
            ChoiceOut(option_id=key, name_ko=_name(abilities, key), rate=ability_rates.get(key))
            for key in species_abilities
        ],
        items=[_choice(items, o) for o in distribution.items],
        natures=sorted(
            (
                ChoiceOut(option_id=key, name_ko=_name(natures, key), rate=nature_rates.get(key))
                for key in seed.nature_catalog().names()
            ),
            key=lambda choice: -(choice.rate or -1.0),
        ),
        moves=[
            ChoiceOut(option_id=key, name_ko=_name(move_names, key), rate=move_rates.get(key))
            for key in learnable
        ],
        spreads=[
            SpreadChoiceOut(
                notation=_notation(_points(rated.spread)),
                points=SpreadIn(**_points(rated.spread)),
                rate=rated.rate,
            )
            for rated in distribution.spreads
        ],
    )


def _choice(names: NameMap, option: RatedOption) -> ChoiceOut:
    return ChoiceOut(
        option_id=option.option_id, name_ko=_name(names, option.option_id), rate=option.rate
    )


def _points(spread: EffortSpread) -> dict[str, int]:
    return {
        "hp": spread.hp,
        "attack": spread.attack,
        "defense": spread.defense,
        "sp_attack": spread.sp_attack,
        "sp_defense": spread.sp_defense,
        "speed": spread.speed,
    }
