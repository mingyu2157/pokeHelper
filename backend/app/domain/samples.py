"""상대 샘플 합성 (ADR-029 B-1a).

메타는 배분·성격·도구·특성·기술을 **각각 따로** 집계한 주변 분포만 준다.
"이 배분에 이 성격, 이 도구"라는 결합 샘플이 없으므로 규칙으로 합성한다.

합성 규칙 (ADR-029 사용자 지정 + 2026-12-10 사용자 결정):

| 항목 | 규칙 |
|---|---|
| 노력치 배분 | 상위 10개 (메타가 포켓몬당 10개를 준다) |
| 성격 | 상위 2개. 성격이 내리는 공격 스탯(A·C)에 포인트를 넣은 배분과는 조합하지 않는다 |
| 도구 | 메가 가능이면 상위 3개, 아니면 상위 5개, 그리고 채용률 5% 이상 전부 (합집합) |
| 특성 | 1위 + 채용률 20% 이상 |
| 규모 | 최대 50개. 넘으면 채용률 곱이 높은 순으로 자른다 |

★ 채용률 곱은 **자르는 순서로만** 쓴다. 메타가 결합 분포를 주지 않으므로 그 곱은 조합의
확률이 아니다. 화면에는 각 항목의 채용률만 따로 보여준다 (ADR-029 "포기한 것", CLAUDE.md 1-3).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from app.domain.effort import EffortSpread
from app.domain.movedex import MoveDex, MoveEntry
from app.domain.nature import NatureCatalog, StatKey

#: 공격 스탯을 내리는 성격과 그 스탯에 포인트를 넣은 배분은 조합하지 않는다.
_ATTACKING_STATS: Final[frozenset[StatKey]] = frozenset({StatKey.ATTACK, StatKey.SP_ATTACK})


@dataclass(frozen=True)
class RatedOption:
    """채용률이 붙은 선택지 하나. `rate` 는 퍼센트(0~100)다."""

    option_id: str
    rate: float


@dataclass(frozen=True)
class RatedSpread:
    spread: EffortSpread
    rate: float


@dataclass(frozen=True)
class MetaDistribution:
    """한 포켓몬의 메타 주변 분포. 각 튜플은 채용률 내림차순이다."""

    spreads: tuple[RatedSpread, ...]
    natures: tuple[RatedOption, ...]
    items: tuple[RatedOption, ...]
    abilities: tuple[RatedOption, ...]
    moves: tuple[RatedOption, ...]


@dataclass(frozen=True)
class SynthesisRules:
    spreads: int = 10
    natures: int = 2
    items_if_mega: int = 3
    items_otherwise: int = 5
    item_min_rate: float = 5.0
    ability_min_rate: float = 20.0
    max_samples: int = 50


DEFAULT_RULES: Final[SynthesisRules] = SynthesisRules()


@dataclass(frozen=True)
class Sample:
    """합성 샘플 하나. 각 항목의 채용률을 따로 들고 다닌다 — 곱해서 보여주지 않는다."""

    spread: RatedSpread
    nature: RatedOption
    item: RatedOption | None
    ability: RatedOption


def _top(options: Sequence[RatedOption], count: int) -> list[RatedOption]:
    return list(options[:count])


def select_items(
    items: Sequence[RatedOption], *, mega_capable: bool, rules: SynthesisRules
) -> list[RatedOption]:
    """상위 3·5개와 채용률 5% 이상의 합집합. 순서는 메타 순위 그대로다."""
    limit = rules.items_if_mega if mega_capable else rules.items_otherwise
    return [
        item
        for index, item in enumerate(items)
        if index < limit or item.rate >= rules.item_min_rate
    ]


def select_abilities(
    abilities: Sequence[RatedOption], *, rules: SynthesisRules
) -> list[RatedOption]:
    """1위는 항상, 나머지는 채용률 20% 이상만."""
    return [
        ability
        for index, ability in enumerate(abilities)
        if index == 0 or ability.rate >= rules.ability_min_rate
    ]


def conflicts(spread: EffortSpread, lowered: StatKey | None) -> bool:
    """성격이 내리는 공격 스탯에 포인트를 넣은 배분인가 (2026-12-10 사용자 결정)."""
    return lowered is not None and lowered in _ATTACKING_STATS and spread.points_for(lowered) > 0


def synthesize(
    distribution: MetaDistribution,
    natures: NatureCatalog,
    *,
    mega_capable: bool,
    rules: SynthesisRules = DEFAULT_RULES,
) -> tuple[Sample, ...]:
    """주변 분포에서 샘플을 합성한다. 결과는 채용률 곱 내림차순, 최대 `max_samples` 개."""
    spreads = list(distribution.spreads[: rules.spreads])
    chosen_natures = _top(distribution.natures, rules.natures)
    items: list[RatedOption | None] = list(
        select_items(distribution.items, mega_capable=mega_capable, rules=rules)
    ) or [None]
    abilities = select_abilities(distribution.abilities, rules=rules)

    candidates: list[tuple[float, int, Sample]] = []
    order = 0
    for spread in spreads:
        for nature in chosen_natures:
            if conflicts(spread.spread, natures.get(nature.option_id).lowered):
                continue
            for item in items:
                for ability in abilities:
                    weight = spread.rate * nature.rate * ability.rate
                    if item is not None:
                        weight *= item.rate
                    candidates.append((weight, order, Sample(spread, nature, item, ability)))
                    order += 1

    # 같은 곱이면 메타 순위가 높은 조합(먼저 만든 것)이 앞선다 — 결과가 실행마다 같아야 한다.
    candidates.sort(key=lambda entry: (-entry[0], entry[1]))
    return tuple(sample for _, _, sample in candidates[: rules.max_samples])


def with_item_variants(samples: Sequence[Sample], head: int) -> tuple[int, ...]:
    """앞 `head` 개에 더해, 거기 없는 도구마다 그 도구의 첫 샘플을 하나씩 고른다.

    파티 동료 후보용이다 (2026-12-12 사용자 결정). 합성 샘플은 채용률 곱 순이라 앞쪽이
    대부분 1위 도구로 채워진다. 그러면 "같은 포켓몬, 다른 도구" 샘플이 판정에 들어오지
    않는다 — 파티원과 도구가 겹칠 때 고를 대안이 사라진다.

    돌려주는 것은 `samples` 의 인덱스다. 앞 `head` 개가 먼저, 이어서 도구별 대표가
    `samples` 순서(= 채용률 곱 순)대로 온다. 도구 없음(None)도 하나의 도구로 센다.
    """
    chosen = list(range(max(0, min(head, len(samples)))))
    seen = {_item_key(samples[index]) for index in chosen}
    for index in range(len(chosen), len(samples)):
        key = _item_key(samples[index])
        if key not in seen:
            seen.add(key)
            chosen.append(index)
    return tuple(chosen)


def _item_key(sample: Sample) -> str | None:
    return sample.item.option_id if sample.item is not None else None


def select_moves(
    moves: Sequence[RatedOption],
    dex: MoveDex,
    *,
    min_rate: float = 0.0,
    limit: int = 4,
) -> tuple[tuple[MoveEntry, ...], tuple[str, ...]]:
    """계산할 공격 기술을 고른다. (고른 기술, 빠진 공격 기술 id) 를 돌려준다.

    - 변화 기술은 공격이 아니라 고르지 않는다. 빠진 목록에도 넣지 않는다.
    - 위력이 상황에 따라 정해지는 기술(자이로볼 등)은 계산할 수 없어 빼고, **빠진 목록에 남긴다.**
      호출자가 응답 assumptions 에 "계산하지 않음"으로 싣는다.
    - 상대 샘플은 채용률 10% 이상, 내 기본 샘플은 채용률 하한 없이 상위 4개다 (2026-12-10).
    """
    chosen: list[MoveEntry] = []
    skipped: list[str] = []
    for option in moves:
        if len(chosen) >= limit or option.rate < min_rate:
            break
        if not dex.has(option.option_id):
            skipped.append(option.option_id)
            continue
        entry = dex.get(option.option_id)
        if not entry.is_damaging:
            continue
        if entry.has_variable_power:
            skipped.append(option.option_id)
            continue
        chosen.append(entry)
    return tuple(chosen), tuple(skipped)
