"""파티 빌더 — 위협 목록 유스케이스 (ADR-029 B-1c).

메타 상위 포켓몬마다 상대 샘플을 합성하고(`domain.samples`), 내 샘플과 첫 턴 대면을
계산해(`domain.matchup`) 위협적인 순서로 돌려준다.

★ 숫자는 전부 도메인이 만든다 ★ 이 파일은 메타 JSONB 를 도메인 입력으로 바꾸고,
결과에 한글명·출처·전제를 붙인다. 곱셈·확정타 판정은 하나도 없다 (CLAUDE.md 1-1).

★ 한글명이 없으면 null ★ 영문 id 를 한글명 자리에 넣지 않는다 (services/meta.py 와 같다).
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import seed
from app.domain import effort
from app.domain.abilities import AbilityEffectKind, AbilityScene, Terrain, ability_id
from app.domain.constants import MAX_TOTAL_POINTS
from app.domain.damage import Weather
from app.domain.effort import EffortSpread
from app.domain.ev_solver import AllocationPriority, Justification
from app.domain.exceptions import UnknownPokemon, UnresolvedBattleForm
from app.domain.items import ItemEffectKind
from app.domain.matchup import (
    UNREACHABLE_HITS,
    AttackLine,
    BattleBuild,
    MatchupContext,
    Scenario,
    ScenarioKind,
    actual_stat,
    evaluate,
    threat_key,
)
from app.domain.models import MoveCategory
from app.domain.movedex import MoveEntry
from app.domain.names import NameMap
from app.domain.nature import StatKey
from app.domain.samples import (
    DEFAULT_RULES,
    MetaDistribution,
    RatedOption,
    RatedSpread,
    Sample,
    select_items,
    select_moves,
    synthesize,
    with_item_variants,
)
from app.domain.speed import TurnOrder
from app.domain.teammates import (
    CoverCheck,
    MemberCheck,
    OpponentAssessment,
    TeammateFit,
    assess_opponent,
    duel_outcome,
    ranked_fits,
)
from app.domain.tuning import (
    CandidateSearch,
    ClosestOption,
    Goal,
    GoalKind,
    ItemOption,
    SampleCandidate,
    search,
)
from app.ingestion import attribution as attribution_registry
from app.repositories import meta as repo
from app.schemas.builder import (
    MAX_PARTY,
    AttackOut,
    BuildDefaultOut,
    BuildDraftOut,
    BuildIn,
    CandidateOut,
    CandidateRequest,
    CandidatesOut,
    ChoiceOut,
    ClosestOut,
    CoverOut,
    GoalCheckOut,
    GoalIn,
    GoalOut,
    MemberCheckOut,
    MoveChoiceOut,
    MyBuildOut,
    NamedOptionOut,
    NatureChoiceOut,
    OpponentIn,
    OpponentThreatOut,
    PartyOut,
    PartyRequest,
    PokemonChoiceOut,
    PokemonListOut,
    RatedOptionOut,
    RowCheckOut,
    SampleOut,
    SampleThreatOut,
    ScenarioOut,
    SpreadChoiceOut,
    SpreadIn,
    TeammateOut,
    TeammateSampleOut,
    ThreatDetailOut,
    ThreatListOut,
    ThreatRequest,
    WeaknessOut,
)
from app.schemas.ev_tune import JustificationOut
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
    ScenarioKind.SWITCH_IN: "교체로 한 번 맞은 뒤",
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


#: 메타 순위에 없는 포켓몬의 분포. 채용률이 하나도 없다 (2026-12-12 사용자 결정).
_NO_META: Final[MetaDistribution] = MetaDistribution(
    spreads=(), natures=(), items=(), abilities=(), moves=()
)
#: 메타가 없을 때 기본 성격. 무보정이다 (CLAUDE.md 8-5 의 무보정 가정과 같은 원칙).
NO_META_NATURE: Final[str] = "hardy"
NO_META_ASSUMPTION: Final[str] = (
    "메타 순위에 없는 포켓몬이라 채용률이 없다. 기본 샘플은 무보정 성격·노력치 0·도구 없음이고, "
    "기술은 직접 골라야 한다. 이 포켓몬의 결과는 입력한 샘플만을 근거로 한다."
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
    excluded_items: set[str] = field(default_factory=set)
    no_meta: bool = False

    def sentences(self, base: Iterable[str] = BASE_ASSUMPTIONS) -> list[str]:
        out = list(base)
        if self.no_meta:
            out.append(NO_META_ASSUMPTION)
        if self.abilities:
            names = _names_of(seed.ability_name_map(), self.abilities)
            out.append(f"다음 특성의 효과는 계산에 반영하지 않았다: {names}")
        if self.items:
            names = _names_of(seed.item_name_map(), self.items)
            out.append(f"다음 도구의 효과는 계산에 반영하지 않았다: {names}")
        if self.skipped_moves:
            names = _names_of(seed.move_name_map(), self.skipped_moves)
            out.append(f"위력이 상황에 따라 정해지거나 변화 기술이라 계산하지 않은 기술: {names}")
        if self.excluded_items:
            names = _names_of(seed.item_name_map(), self.excluded_items)
            out.append(f"효과를 계산하지 못해 후보에서 뺀 도구: {names}")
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
    return _build_from(
        pokemon_id=request.pokemon_id,
        ability=request.ability,
        nature=request.nature,
        item_id=request.item,
        spread_in=request.spread,
        move_ids=request.moves,
        notes=notes,
    )


def _build_from(
    *,
    pokemon_id: str,
    ability: str,
    nature: str,
    item_id: str | None,
    spread_in: SpreadIn,
    move_ids: list[str],
    notes: _Notes,
) -> BattleBuild:
    """내 샘플과 목표의 상대 샘플이 같은 검증을 거친다 (배틀 전용 폼·특성·배분·기술)."""
    pokedex = seed.pokedex()
    spec = pokedex.get(pokemon_id)
    if spec.battle_only:
        raise InvalidBuildError(
            f"{pokemon_id!r} 는 배틀 중에만 되는 폼이다. 기본 폼과 메가스톤으로 고른다."
        )
    allowed = {ability_id(name) for name in spec.abilities}
    if ability not in allowed:
        raise InvalidBuildError(
            f"{pokemon_id!r} 는 특성 {ability!r} 를 가질 수 없다: {sorted(allowed)}"
        )
    spread = EffortSpread(**spread_in.model_dump())
    effort.validate(spread)
    unlearnable = seed.learnset().unlearnable(pokemon_id, tuple(move_ids))
    if unlearnable:
        raise InvalidBuildError(f"{pokemon_id!r} 가 배울 수 없는 기술: {list(unlearnable)}")

    dex = seed.move_dex()
    moves: list[MoveEntry] = []
    for move_id in move_ids:
        entry = dex.get(move_id)
        if entry.is_damaging and not entry.has_variable_power:
            moves.append(entry)
        else:
            notes.skipped_moves.add(move_id)

    item = None
    mega = None
    if item_id is not None:
        item = seed.item_catalog().get(item_id)
        if item is None:
            raise InvalidBuildError(f"모르는 도구: {item_id!r}")
        mega_id = seed.battle_forms().mega_form(pokemon_id, item_id)
        mega = pokedex.get(mega_id) if mega_id is not None else None

    build = BattleBuild(
        entry=spec,
        spread=spread,
        nature=seed.nature_catalog().get(nature),
        ability=ability,
        moves=tuple(moves),
        item=item,
        mega=mega,
    )
    _note_build(notes, build, item_id)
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
        held_by=_named(seed.item_name_map(), line.held_by) if line.held_by else None,
    )


def _row_label(kind: ScenarioKind, ability_key: str | None) -> str:
    """줄 이름. 위협 목록과 후보 화면이 같은 이름을 쓴다."""
    if kind is ScenarioKind.LATER_ON:
        name = _name(seed.ability_name_map(), ability_key) if ability_key else None
        return f"{name or ability_key} 발동 시"
    if kind is ScenarioKind.BLADE_DEFENSE:
        return "블레이드폼으로 맞을 때"
    return _FIXED_LABELS[kind]


def _scenario_out(scenario: Scenario) -> ScenarioOut:
    abilities = seed.ability_name_map()
    ability = _named(abilities, scenario.ability) if scenario.ability is not None else None
    return ScenarioOut(
        kind=scenario.kind.value,
        label=_row_label(scenario.kind, scenario.ability),
        side=None if scenario.side is None else ("me" if scenario.side == 0 else "them"),
        ability=ability,
        weather=_WEATHER_KO[scenario.weather],
        terrain=_TERRAIN_KO[scenario.terrain],
        my_speed=scenario.my_speed,
        their_speed=scenario.their_speed,
        order=_ORDER_OUT[scenario.order],  # type: ignore[arg-type]
        outcome=duel_outcome(scenario).value,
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
        points=SpreadIn(**points),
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
    # 계산은 수 초 걸리는 CPU 작업이다. 이벤트 루프에서 돌리면 그동안 이 워커가 헬스체크도
    # 받지 못한다 (2026-12-13 파티 분석 504). DB 는 위에서 끝냈고 스레드에는 순수 데이터만 넘긴다.
    return await asyncio.to_thread(_threat_list_out, snapshot, me, notes, entries)


def _threat_list_out(
    snapshot: repo.SnapshotInfo, me: BattleBuild, notes: _Notes, entries: list[repo.MetaEntry]
) -> ThreatListOut:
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
    """메타 1위 조합 + 채용률 상위 기술 4개 (변화 기술 포함, 2026-12-11 사용자 결정).

    2026-12-10 에는 공격 기술만 넣었다. 변화 기술이 파티 전술과 맞물리므로 고를 수 있게 하고,
    기본값도 메타 그대로 둔다. 변화 기술·위력이 바뀌는 기술은 계산에서 빠지고 전제에 적힌다.

    메타 순위에 없는 포켓몬도 고를 수 있다 (2026-12-12 사용자 결정). 그때는 무보정 성격·
    노력치 0·첫 특성·도구 없음·기술 비움으로 채우고 전제에 적는다. 추측한 배분을 넣지 않는다.
    """
    snapshot = await _snapshot(session, battle_format)
    try:
        spec = seed.pokedex().get(pokemon_id)
    except UnknownPokemon as exc:
        raise InvalidBuildError(str(exc)) from exc
    if spec.battle_only:
        raise InvalidBuildError(f"{pokemon_id!r} 는 배틀 중에만 되는 폼이다.")
    entry = await repo.entry_for(session, snapshot_id=snapshot.id, pokemon_id=pokemon_id)
    has_meta = entry is not None
    distribution = _distribution(entry.data) if entry is not None else _NO_META
    species_abilities = [ability_id(name) for name in spec.abilities]
    ability_rates = {o.option_id: o.rate for o in distribution.abilities}
    top_ability = next(
        (o.option_id for o in distribution.abilities if o.option_id in species_abilities),
        species_abilities[0],
    )
    top_spread = distribution.spreads[0].spread if distribution.spreads else EffortSpread()
    nature_rates = {o.option_id: o.rate for o in distribution.natures}
    move_rates = {o.option_id: o.rate for o in distribution.moves}
    dex = seed.move_dex()
    learnable = [key for key in sorted(seed.learnset().moves_of(pokemon_id)) if dex.has(key)]
    learnable.sort(key=lambda key: -move_rates.get(key, -1.0))
    allowed = set(learnable)
    moves = [o.option_id for o in distribution.moves if o.option_id in allowed][:MOVE_LIMIT]
    if has_meta and not moves:
        moves = learnable[:1]

    abilities = seed.ability_name_map()
    items = seed.item_name_map()
    move_names = seed.move_name_map()
    name_ko = (entry.name_ko if entry is not None else None) or _name(
        seed.pokemon_name_map(), pokemon_id
    )
    return BuildDefaultOut(
        snapshot=_snapshot_out(snapshot),
        attributions=_attributions(snapshot),
        pokemon_id=pokemon_id,
        name_ko=name_ko,
        has_meta=has_meta,
        assumptions=[] if has_meta else [NO_META_ASSUMPTION],
        build=BuildDraftOut(
            pokemon_id=pokemon_id,
            item=distribution.items[0].option_id if distribution.items else None,
            ability=top_ability,
            nature=distribution.natures[0].option_id if distribution.natures else NO_META_NATURE,
            spread=SpreadIn(**_points(top_spread)),
            moves=moves,
        ),
        abilities=[
            ChoiceOut(option_id=key, name_ko=_name(abilities, key), rate=ability_rates.get(key))
            for key in species_abilities
        ],
        items=_item_choices(items, distribution),
        natures=sorted(
            (_nature_choice(key, nature_rates.get(key)) for key in seed.nature_catalog().names()),
            key=lambda choice: -(choice.rate or -1.0),
        ),
        moves=[
            _move_choice(dex.get(key), _name(move_names, key), move_rates.get(key))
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


_STAT_OUT: Final[dict[StatKey, str]] = {
    StatKey.HP: "hp",
    StatKey.ATTACK: "attack",
    StatKey.DEFENSE: "defense",
    StatKey.SP_ATTACK: "sp_attack",
    StatKey.SP_DEFENSE: "sp_defense",
    StatKey.SPEED: "speed",
}
_CATEGORY_OUT: Final[dict[MoveCategory, str]] = {
    MoveCategory.PHYSICAL: "physical",
    MoveCategory.SPECIAL: "special",
    MoveCategory.STATUS: "status",
}


def _nature_choice(key: str, rate: float | None) -> NatureChoiceOut:
    spec = seed.nature_catalog().get(key)
    return NatureChoiceOut(
        option_id=key,
        name_ko=_name(seed.nature_name_map(), key),
        rate=rate,
        raised=_STAT_OUT[spec.raised] if spec.raised else None,  # type: ignore[arg-type]
        lowered=_STAT_OUT[spec.lowered] if spec.lowered else None,  # type: ignore[arg-type]
    )


def _move_choice(entry: MoveEntry, name_ko: str | None, rate: float | None) -> MoveChoiceOut:
    return MoveChoiceOut(
        option_id=entry.move_id,
        name_ko=name_ko,
        rate=rate,
        category=_CATEGORY_OUT[entry.category],  # type: ignore[arg-type]
        move_type=entry.move_type.value,
        computed=entry.is_damaging and not entry.has_variable_power,
    )


def _item_choices(names: NameMap, distribution: MetaDistribution) -> list[ChoiceOut]:
    """지닐 수 있는 도구 전부 — 메타 채용 도구를 채용률 순으로 먼저, 나머지는 한글명 순.

    직접 샘플을 짜려면 메타 밖의 도구도 골라야 한다 (2026-12-12 사용자 결정). 채용률이
    없는 도구는 rate 를 비운다 — 0% 로 적으면 "아무도 안 쓴다"는 수집값처럼 읽힌다.
    """
    rated = [_choice(names, o) for o in distribution.items if names.has(o.option_id)]
    seen = {choice.option_id for choice in rated}
    rest = sorted((key for key in names.ids() if key not in seen), key=lambda key: names.ko(key))
    return rated + [ChoiceOut(option_id=key, name_ko=names.ko(key), rate=None) for key in rest]


def pokemon_choices() -> PokemonListOut:
    """빌더에서 고를 수 있는 포켓몬 전부 (2026-12-12 사용자 결정).

    마스터 시드만 쓴다 — 수집 통계(순위·사용률)는 싣지 않는다. 메가는 기본 폼 + 메가스톤으로
    고르므로 배틀 중에만 되는 폼은 뺀다 (ADR-031). 한글명이 없으면 null 로 두고 영문 id 를
    이름 대신 내보내지 않는다 (ADR-005).
    """
    names = seed.pokemon_name_map()
    ids = seed.pokedex().selectable_ids()
    choices = [PokemonChoiceOut(pokemon_id=key, name_ko=_name(names, key)) for key in ids]
    choices.sort(key=lambda choice: (choice.name_ko is None, choice.name_ko or choice.pokemon_id))
    return PokemonListOut(pokemon=choices)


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


# ---------------------------------------------------------------------------
# 내 샘플 후보 (ADR-029 B-2, ADR-032)
# ---------------------------------------------------------------------------

#: 후보 화면에 붙는 전제. 첫 턴 기준·메가·미반영 항목은 위협 목록과 같다.
CANDIDATE_ASSUMPTIONS: Final[tuple[str, ...]] = (
    BASE_ASSUMPTIONS[0],
    "목표는 기본 줄에서만 만족시킨다. 다른 줄에서도 성립하는지는 후보마다 따로 표시한다.",
    "포켓몬·특성·기술은 고른 그대로 두고 성격·도구·노력치만 바꿔 찾았다.",
    "후보 도구는 내 포켓몬의 메타 상위 도구와 지금 고른 도구다.",
    "관련 능력치에 같은 보정을 주는 성격은 메타 채용률이 가장 높은 것 하나만 보여준다.",
    "괄호 안 % 는 그 항목 하나의 채용률이다. 조합의 확률이 아니다.",
    BASE_ASSUMPTIONS[3],
    BASE_ASSUMPTIONS[4],
    BASE_ASSUMPTIONS[5],
)

_PRIORITIES: Final[dict[str, AllocationPriority]] = {
    "physical_offense": AllocationPriority.PHYSICAL_OFFENSE,
    "special_offense": AllocationPriority.SPECIAL_OFFENSE,
    "physical_bulk": AllocationPriority.PHYSICAL_BULK,
    "special_bulk": AllocationPriority.SPECIAL_BULK,
    "speed": AllocationPriority.SPEED,
}
_GOAL_KINDS: Final[dict[str, GoalKind]] = {kind.value: kind for kind in GoalKind}


def _note_unmodeled_abilities(notes: _Notes, build: BattleBuild) -> None:
    catalog = seed.ability_catalog()
    for key in (build.ability, build.mega_ability):
        if key is not None and catalog.require(key).kind is AbilityEffectKind.UNMODELED:
            notes.abilities.add(key)


def _goal_label(goal_in: GoalIn, opponent: BattleBuild) -> str:
    """'A32S32 고집 메가보만다@보만다나이트 — 이판사판태클 1회 버팀' 처럼 샘플을 그대로 말한다."""
    points = _points(opponent.spread)
    form = opponent.battle_spec.showdown_id
    desc = (
        f"{_notation(points)} "
        f"{_name(seed.nature_name_map(), goal_in.opponent.nature) or goal_in.opponent.nature} "
        f"{_name(seed.pokemon_name_map(), form) or form}"
    )
    if goal_in.opponent.item is not None:
        item = goal_in.opponent.item
        desc += f"@{_name(seed.item_name_map(), item) or item}"
    if goal_in.kind == "outspeed":
        return f"{desc} — 추월"
    move = goal_in.move or ""
    move_ko = _name(seed.move_name_map(), move) or move
    if goal_in.kind == "survive":
        return f"{desc} — {move_ko} {goal_in.hits}회 버팀"
    return f"{desc} — {move_ko} 확정 {goal_in.hits}타"


def _goal(goal_in: GoalIn, me: BattleBuild, notes: _Notes, seen: set[str]) -> Goal:
    opponent_in: OpponentIn = goal_in.opponent
    kind = _GOAL_KINDS[goal_in.kind]
    if kind is GoalKind.OUTSPEED:
        if goal_in.move is not None:
            raise InvalidBuildError("추월 목표에는 기술을 넣지 않는다")
    elif goal_in.move is None:
        raise InvalidBuildError("버티기·확정타 목표에는 기술이 필요하다")

    opponent = _build_from(
        pokemon_id=opponent_in.pokemon_id,
        ability=opponent_in.ability,
        nature=opponent_in.nature,
        item_id=opponent_in.item,
        spread_in=opponent_in.spread,
        move_ids=[goal_in.move] if kind is GoalKind.SURVIVE and goal_in.move else [],
        notes=notes,
    )
    _note_unmodeled_abilities(notes, opponent)

    move: MoveEntry | None = None
    if kind is GoalKind.SURVIVE:
        if not opponent.moves:
            raise InvalidBuildError(f"계산할 수 없는 기술이다: {goal_in.move!r}")
        (move,) = opponent.moves
    elif kind is GoalKind.KNOCKOUT:
        move = next((m for m in me.moves if m.move_id == goal_in.move), None)
        if move is None:
            raise InvalidBuildError(
                f"확정타 목표의 기술은 내 샘플의 계산 가능한 공격 기술이어야 한다: {goal_in.move!r}"
            )

    label = _goal_label(goal_in, opponent)
    if label in seen:
        label = f"{label} ({len([s for s in seen if s.startswith(label)]) + 1})"
    seen.add(label)
    return Goal(label=label, kind=kind, opponent=opponent, move=move, hits=goal_in.hits)


def _item_options(
    pokemon_id: str, distribution: MetaDistribution, current: str | None, notes: _Notes
) -> list[ItemOption]:
    """내 포켓몬의 메타 상위 도구(B-1 합성 규칙) + 지금 고른 도구 (2026-12-10 사용자 결정)."""
    pokedex = seed.pokedex()
    forms = seed.battle_forms()
    catalog = seed.item_catalog()
    chosen = select_items(
        distribution.items, mega_capable=forms.is_mega_capable(pokemon_id), rules=DEFAULT_RULES
    )
    ids: list[str | None] = [option.option_id for option in chosen]
    if current not in ids:
        ids.append(current)

    options: list[ItemOption] = []
    for item_id in ids:
        if item_id is None:
            options.append(ItemOption(None, None))
            continue
        effect = catalog.get(item_id)
        if effect is None:
            continue
        try:
            mega_id = forms.mega_form(pokemon_id, item_id)
        except UnresolvedBattleForm:
            notes.unresolved.add(f"{pokemon_id}+{item_id}")
            continue
        mega = pokedex.get(mega_id) if mega_id is not None else None
        if effect.kind is ItemEffectKind.UNMODELED and mega is None:
            # 효과를 모르는 도구로 "이 배분이면 된다"고 말할 수 없다.
            notes.excluded_items.add(item_id)
            continue
        options.append(ItemOption(item_id, effect, mega))
    return options


def _justification_out(justification: Justification) -> JustificationOut:
    return JustificationOut(
        stat=justification.stat.name,  # type: ignore[arg-type]
        points=justification.points,
        constraint=justification.constraint_label,
        detail=justification.detail,
    )


def _item_rated(option: ItemOption, rates: dict[str, float]) -> RatedOptionOut | None:
    if option.item_id is None:
        return None
    return RatedOptionOut(
        option_id=option.item_id,
        name_ko=_name(seed.item_name_map(), option.item_id),
        rate=rates.get(option.item_id),
    )


def _nature_rated(key: str, rates: dict[str, float]) -> RatedOptionOut:
    return RatedOptionOut(
        option_id=key, name_ko=_name(seed.nature_name_map(), key), rate=rates.get(key)
    )


def _candidate_out(
    candidate: SampleCandidate, natures: dict[str, float], items: dict[str, float]
) -> CandidateOut:
    points = _points(candidate.spread)
    return CandidateOut(
        nature=_nature_rated(candidate.nature.name, natures),
        items=[_item_rated(option, items) for option in candidate.items],
        spread=SpreadIn(**points),
        notation=_notation(points),
        required_points=candidate.required_points,
        remaining_points=MAX_TOTAL_POINTS - candidate.spread.total,
        justifications=[_justification_out(j) for j in candidate.justifications],
        checks=[
            GoalCheckOut(goal=c.goal_label, satisfied=c.satisfied, detail=c.detail)
            for c in candidate.checks
        ],
        rows=[
            RowCheckOut(
                goal=r.goal_label, label=_row_label(r.kind, r.ability), satisfied=r.satisfied
            )
            for r in candidate.rows
        ],
    )


def _closest_out(
    closest: ClosestOption, natures: dict[str, float], items: dict[str, float]
) -> ClosestOut:
    return ClosestOut(
        nature=_nature_rated(closest.nature.name, natures),
        item=_item_rated(closest.item, items),
        notation=_notation(_points(closest.option.spread)),
        satisfied=list(closest.option.satisfied),
        dropped=list(closest.option.dropped),
    )


async def candidates(session: AsyncSession, request: CandidateRequest) -> CandidatesOut:
    """목표를 모두 만족하는 내 샘플 후보 (성격 × 도구 × 노력치)."""
    snapshot = await _snapshot(session, request.format)
    pokemon_id = request.build.pokemon_id
    entry = await repo.entry_for(session, snapshot_id=snapshot.id, pokemon_id=pokemon_id)

    notes = _Notes(no_meta=entry is None)
    template = _my_build(request.build, notes)
    _note_unmodeled_abilities(notes, template)
    seen: set[str] = set()
    goals = [_goal(goal_in, template, notes, seen) for goal_in in request.goals]

    distribution = _distribution(entry.data) if entry is not None else _NO_META
    nature_rates = {o.option_id: o.rate for o in distribution.natures}
    item_rates = {o.option_id: o.rate for o in distribution.items}
    catalog = seed.nature_catalog()
    ordered = [o.option_id for o in distribution.natures if o.option_id in catalog.names()]
    ordered += [key for key in catalog.names() if key not in ordered]
    items = _item_options(pokemon_id, distribution, request.build.item, notes)

    result: CandidateSearch = search(
        _context(),
        template,
        goals,
        natures=[catalog.get(key) for key in ordered],
        items=items,
        priority=_PRIORITIES[request.priority] if request.priority else None,
    )
    return CandidatesOut(
        snapshot=_snapshot_out(snapshot),
        attributions=_attributions(snapshot),
        assumptions=notes.sentences(CANDIDATE_ASSUMPTIONS),
        goals=[GoalOut(label=g.label, kind=g.kind.value) for g in goals],
        candidates=[_candidate_out(c, nature_rates, item_rates) for c in result.candidates],
        impossible=list(result.impossible),
        closest=[_closest_out(c, nature_rates, item_rates) for c in result.closest],
        rejected_by_verification=result.rejected_by_verification,
    )


# ---------------------------------------------------------------------------
# 파티 약점과 동료 후보 (ADR-029 B-3, ADR-033)
# ---------------------------------------------------------------------------

#: 동료 후보를 판정할 약점 수 — 메타 순위 상위부터.
MAX_TARGETS: Final[int] = 6
#: 동료 포켓몬마다 판정할 합성 샘플 수 — 채용률 곱 상위부터 (2026-12-10 사용자 결정: 여러 개).
#: 여기에 더해 이 안에 없는 도구마다 대표 샘플 하나씩을 판정한다 (2026-12-12 사용자 결정:
#: 모든 동료 후보에 대해). 파티원과 도구가 겹칠 때 고를 대안을 보여주기 위해서다.
TEAMMATE_SAMPLES: Final[int] = 5
#: 돌려줄 동료 후보 수.
MAX_TEAMMATES: Final[int] = 10

PARTY_ASSUMPTIONS: Final[tuple[str, ...]] = (
    "약점은 파티원마다 상대의 합성 샘플 중 가장 위협적인 것과의 첫 턴 대면으로 판정한다 "
    "(위협 목록과 같은 기준). 확실히 이기는 파티원이 없으면 대면 약점, 모든 파티원이 "
    "확정 3타 이상 걸리면 돌파 약점이다.",
    "'이김'은 내 확정 타수(최저 roll)가 상대의 가장 빠른 타수(최고 roll)보다 적거나, "
    "같고 내가 빠를 때다. 난수·동속에 달리면 '갈림'이다.",
    "교체 판정은 동료가 교체로 들어와 상대 기술 중 가장 아픈 것을 최고 roll 로 한 번 맞고, "
    "다음 턴부터 남은 HP 로 대면하는 장면이다. 교체 턴에는 메가진화하지 못하고 기본 폼으로 "
    "맞는다. 동료의 등장 특성은 맞기 전에 발동하고, 상대의 위협은 동료에게 걸리지 않는다.",
    f"동료 후보는 메타 상위 포켓몬마다 합성 샘플 상위 {TEAMMATE_SAMPLES}개와, 거기 없는 도구마다 "
    "채용률이 가장 높은 샘플 하나씩을 판정해 가장 잘 받아주는 것을 대표로 보여준다. 나머지 샘플은 "
    f"'다른 샘플'로 잘 받아주는 순서대로 싣는다. 파티에 있는 포켓몬은 뺀다. 메타 순위가 높은 약점 "
    f"{MAX_TARGETS}개까지로 판정한다.",
    BASE_ASSUMPTIONS[1],
    "상대·동료 기술은 채용률 10% 이상인 공격 기술 최대 4개다.",
    BASE_ASSUMPTIONS[3],
    "선공 기술의 우선도·급소·화상·벽·랭크업 기술·두 번째 이후의 교체는 반영하지 않았다.",
    BASE_ASSUMPTIONS[5],
)


def _fastest_line(lines: tuple[AttackLine, ...]) -> AttackOut | None:
    """가장 빨리 잡는 기술 — 확정 타수, 최고 roll 타수, 데미지 순."""
    if not lines:
        return None
    line = min(
        lines,
        key=lambda item: (
            item.knockout.hits_max or UNREACHABLE_HITS,
            item.knockout.hits_min or UNREACHABLE_HITS,
            -item.max_percent,
        ),
    )
    return _attack_out(line)


def _member_check_out(
    check: MemberCheck, samples: list[tuple[Sample, BattleBuild]]
) -> MemberCheckOut:
    sample, build = samples[check.sample]
    return MemberCheckOut(
        member=check.member,
        outcome=check.outcome.value,
        walled=check.walled,
        order=_ORDER_OUT[check.scenario.order],  # type: ignore[arg-type]
        sample=_sample_out(sample, build),
        mine=_fastest_line(check.scenario.mine),
        theirs=_fastest_line(check.scenario.theirs),
    )


def _cover_out(weakness: str, check: CoverCheck) -> CoverOut:
    switch = check.switch
    return CoverOut(
        weakness=weakness,
        face=check.face.value,
        face_order=_ORDER_OUT[check.face_scenario.order],  # type: ignore[arg-type]
        face_mine=_fastest_line(check.face_scenario.mine),
        face_theirs=_fastest_line(check.face_scenario.theirs),
        switch_in=check.switch_in.value,
        hit=_attack_out(switch.hit) if switch.hit is not None else None,
        remaining_percent=round(switch.remaining / switch.hp * 100, 1),
        duel_order=_ORDER_OUT[switch.duel.order],  # type: ignore[arg-type]
        duel_mine=_fastest_line(switch.duel.mine),
        duel_theirs=_fastest_line(switch.duel.theirs),
    )


def _build_in(pokemon_id: str, sample: Sample, build: BattleBuild) -> BuildIn:
    """동료 샘플을 그대로 파티에 넣을 수 있는 요청 모양으로."""
    return BuildIn(
        pokemon_id=pokemon_id,
        item=sample.item.option_id if sample.item is not None else None,
        ability=sample.ability.option_id,
        nature=sample.nature.option_id,
        spread=SpreadIn(**_points(sample.spread.spread)),
        moves=[move.move_id for move in build.moves],
    )


def _note_scenario(notes: _Notes, scenario: Scenario) -> None:
    for line in (*scenario.mine, *scenario.theirs):
        _note_line(notes, line)


@dataclass(frozen=True)
class _Weakness:
    entry: repo.MetaEntry
    samples: list[tuple[Sample, BattleBuild]]
    assessment: OpponentAssessment


@dataclass(frozen=True)
class _Teammate:
    entry: repo.MetaEntry
    #: (샘플, 판정) — 잘 받아주는 순. 첫 번째가 대표다.
    ranked: list[tuple[tuple[Sample, BattleBuild], TeammateFit]]

    @property
    def fit(self) -> TeammateFit:
        return self.ranked[0][1]


def _weakness_out(weakness: _Weakness) -> WeaknessOut:
    assessment = weakness.assessment
    return WeaknessOut(
        pokemon_id=weakness.entry.pokemon_id,
        name_ko=weakness.entry.name_ko or None,
        rank=weakness.entry.rank,
        face=assessment.face_weakness,
        wall=assessment.break_weakness,
        sample=_sample_out(*weakness.samples[assessment.sample]),
        checks=[_member_check_out(check, weakness.samples) for check in assessment.checks],
    )


def _teammate_sample_out(
    pokemon_id: str,
    pair: tuple[Sample, BattleBuild],
    fit: TeammateFit,
    targets: list[_Weakness],
) -> TeammateSampleOut:
    sample, build = pair
    return TeammateSampleOut(
        sample=_sample_out(sample, build),
        build=_build_in(pokemon_id, sample, build),
        covered=fit.covered,
        switch_wins=fit.switch_wins,
        face_wins=fit.face_wins,
        covers=[
            _cover_out(target.entry.pokemon_id, check)
            for target, check in zip(targets, fit.checks, strict=True)
        ],
    )


def _teammate_out(mate: _Teammate, targets: list[_Weakness]) -> TeammateOut:
    pokemon_id = mate.entry.pokemon_id
    best, *rest = [
        _teammate_sample_out(pokemon_id, pair, fit, targets) for pair, fit in mate.ranked
    ]
    return TeammateOut(
        pokemon_id=pokemon_id,
        name_ko=mate.entry.name_ko or None,
        rank=mate.entry.rank,
        sample=best.sample,
        build=best.build,
        covered=best.covered,
        switch_wins=best.switch_wins,
        face_wins=best.face_wins,
        covers=best.covers,
        alternatives=rest,
    )


async def party_report(session: AsyncSession, request: PartyRequest) -> PartyOut:
    """파티 약점과, 그 약점을 대면이나 교체로 받아주는 동료 후보."""
    snapshot = await _snapshot(session, request.format)
    notes = _Notes()
    members = [_my_build(member, notes) for member in request.members]
    for member in members:
        _note_unmodeled_abilities(notes, member)
    entries = await repo.ranked_entries(session, snapshot_id=snapshot.id, limit=request.limit)
    # threat_list 와 같은 이유로 계산은 스레드에서 돈다. 파티 6마리면 운영에서 10초를 넘는다.
    return await asyncio.to_thread(_party_out, snapshot, request, members, notes, entries)


def _party_out(
    snapshot: repo.SnapshotInfo,
    request: PartyRequest,
    members: list[BattleBuild],
    notes: _Notes,
    entries: list[repo.MetaEntry],
) -> PartyOut:
    party_ids = {member.pokemon_id for member in request.members}
    context = _context()

    sampled: dict[str, list[tuple[Sample, BattleBuild]]] = {}
    weaknesses: list[_Weakness] = []
    for entry in entries:
        samples = _opponent_builds(entry.pokemon_id, entry.data, notes)
        sampled[entry.pokemon_id] = samples
        if not samples:
            continue
        assessment = assess_opponent(context, members, [build for _, build in samples])
        for check in assessment.checks:
            _note_scenario(notes, check.scenario)
        if assessment.is_weakness:
            weaknesses.append(_Weakness(entry, samples, assessment))

    targets = weaknesses[:MAX_TARGETS]
    threats = [w.samples[w.assessment.sample][1] for w in targets]
    teammates: list[_Teammate] = []
    if threats and len(members) < MAX_PARTY:
        for entry in entries:
            if entry.pokemon_id in party_ids:
                continue
            pool = sampled.get(entry.pokemon_id, [])
            picked = with_item_variants([sample for sample, _ in pool], TEAMMATE_SAMPLES)
            candidates = [pool[index] for index in picked if pool[index][1].moves]
            if not candidates:
                continue
            fits = ranked_fits(context, [build for _, build in candidates], threats)
            if fits[0].covered == 0:
                continue
            for fit in fits:
                for cover in fit.checks:
                    _note_scenario(notes, cover.face_scenario)
                    _note_scenario(notes, cover.switch.duel)
            teammates.append(_Teammate(entry, [(candidates[fit.sample], fit) for fit in fits]))
    # 같은 결과면 메타 순위 순을 유지한다 — sort 는 안정 정렬이다.
    teammates.sort(key=lambda mate: mate.fit.key())

    return PartyOut(
        snapshot=_snapshot_out(snapshot),
        attributions=_attributions(snapshot),
        assumptions=notes.sentences(PARTY_ASSUMPTIONS),
        opponents_checked=len(entries),
        weaknesses=[_weakness_out(w) for w in weaknesses],
        targets=[w.entry.pokemon_id for w in targets],
        teammates=[_teammate_out(mate, targets) for mate in teammates[:MAX_TEAMMATES]],
    )
