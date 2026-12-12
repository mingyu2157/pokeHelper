"""상대 샘플 합성 테스트 (ADR-029 B-1a)."""

import json
from pathlib import Path

import pytest

from app.domain.effort import EffortSpread
from app.domain.movedex import MoveDex
from app.domain.nature import NatureCatalog
from app.domain.samples import (
    MetaDistribution,
    RatedOption,
    RatedSpread,
    Sample,
    SynthesisRules,
    conflicts,
    select_abilities,
    select_items,
    select_moves,
    synthesize,
    with_item_variants,
)

DATA = Path(__file__).resolve().parents[3] / "data"


@pytest.fixture(scope="module")
def natures():
    with (DATA / "natures.json").open(encoding="utf-8") as file:
        return NatureCatalog.from_mapping(json.load(file)["natures"])


@pytest.fixture(scope="module")
def moves():
    with (DATA / "moves.json").open(encoding="utf-8") as file:
        return MoveDex.from_mapping(json.load(file)["moves"])


def opts(*pairs):
    return tuple(RatedOption(option_id, rate) for option_id, rate in pairs)


PHYSICAL = EffortSpread(hp=2, attack=32, speed=32)
SPECIAL = EffortSpread(hp=2, sp_attack=32, speed=32)
MIXED = EffortSpread(hp=2, attack=19, sp_attack=14, speed=31)
RULES = SynthesisRules()


class TestItems:
    """결정 테이블 — (메가 가능 여부) × (순위 안/밖) × (채용률 5% 이상/미만)."""

    ITEMS = opts(("a", 40), ("b", 20), ("c", 10), ("d", 8), ("e", 4), ("f", 3), ("g", 6))

    def test_mega_capable_top_three_plus_five_percent(self):
        chosen = [i.option_id for i in select_items(self.ITEMS, mega_capable=True, rules=RULES)]
        assert chosen == ["a", "b", "c", "d", "g"]

    def test_otherwise_top_five_plus_five_percent(self):
        chosen = [i.option_id for i in select_items(self.ITEMS, mega_capable=False, rules=RULES)]
        assert chosen == ["a", "b", "c", "d", "e", "g"]

    def test_rate_boundary_is_inclusive(self):
        """경계값 분석 — 정확히 5.0% 는 들어가고 4.9% 는 빠진다."""
        items = opts(("a", 50), ("b", 30), ("c", 10), ("d", 5.0), ("e", 4.9))
        chosen = [i.option_id for i in select_items(items, mega_capable=True, rules=RULES)]
        assert chosen == ["a", "b", "c", "d"]


class TestAbilities:
    """경계값 분석 — 1위는 항상, 2위부터는 20% 이상."""

    def test_split_abilities_become_variants(self):
        chosen = select_abilities(opts(("download", 55), ("adaptability", 44)), rules=RULES)
        assert [a.option_id for a in chosen] == ["download", "adaptability"]

    @pytest.mark.parametrize(("rate", "kept"), [(20.0, True), (19.9, False)])
    def test_second_ability_boundary(self, rate, kept):
        chosen = select_abilities(opts(("a", 80), ("b", rate)), rules=RULES)
        assert (len(chosen) == 2) is kept

    def test_top_ability_kept_even_if_rare(self):
        assert len(select_abilities(opts(("a", 3.0)), rules=RULES)) == 1


class TestNatureConflict:
    """결정 테이블 — 성격이 내리는 스탯 × 그 스탯의 포인트 (2026-12-10 사용자 결정)."""

    @pytest.mark.parametrize(
        ("spread", "nature", "expected"),
        [
            (SPECIAL, "adamant", True),  # 고집은 특공을 내린다 — C32 와 모순
            (PHYSICAL, "adamant", False),
            (PHYSICAL, "modest", True),  # 조심은 공격을 내린다 — A32 와 모순
            (MIXED, "adamant", True),  # 혼합 배분은 특공을 내리는 성격과 모순
            (MIXED, "naive", False),  # 천진난만은 특방을 내린다 — 공격 스탯이 아니다
            (SPECIAL, "hardy", False),  # 무보정
        ],
    )
    def test_conflicts(self, natures, spread, nature, expected):
        assert conflicts(spread, natures.get(nature).lowered) is expected


def distribution(spreads, natures, items, abilities):
    return MetaDistribution(
        spreads=tuple(RatedSpread(s, r) for s, r in spreads),
        natures=opts(*natures),
        items=opts(*items),
        abilities=opts(*abilities),
        moves=(),
    )


class TestSynthesize:
    def test_combines_and_drops_conflicts(self, natures):
        """보만다형 — 물리·특수 배분 × 고집·겁쟁이.

        고집은 특공을, 겁쟁이는 공격을 내린다. 그래서 대각선 두 조합만 남는다.
        """
        dist = distribution(
            [(PHYSICAL, 30), (SPECIAL, 5)],
            [("adamant", 40), ("timid", 30), ("modest", 5)],
            [("lifeorb", 50)],
            [("intimidate", 99)],
        )
        samples = synthesize(dist, natures, mega_capable=False)
        combos = {(s.spread.spread, s.nature.option_id) for s in samples}
        assert combos == {(PHYSICAL, "adamant"), (SPECIAL, "timid")}

    def test_natures_limited_to_top_two(self, natures):
        dist = distribution(
            [(PHYSICAL, 30)],
            [("adamant", 40), ("jolly", 30), ("brave", 20)],
            [("lifeorb", 50)],
            [("intimidate", 99)],
        )
        assert {s.nature.option_id for s in synthesize(dist, natures, mega_capable=False)} == {
            "adamant",
            "jolly",
        }

    def test_capped_at_fifty_by_rate_product(self, natures):
        """경계값 분석 — 10 배분 × 2 성격 × 5 도구 = 100 → 50 개, 곱이 큰 순."""
        spreads = [(EffortSpread(hp=i, attack=32, speed=32), 20 - i) for i in range(10)]
        items = [("i1", 30), ("i2", 25), ("i3", 20), ("i4", 15), ("i5", 6)]
        dist = distribution(spreads, [("adamant", 50), ("jolly", 40)], items, [("x", 99)])
        samples = synthesize(dist, natures, mega_capable=False)
        assert len(samples) == RULES.max_samples
        weights = [s.spread.rate * s.nature.rate * s.item.rate for s in samples]
        assert weights == sorted(weights, reverse=True)

    def test_deterministic(self, natures):
        """같은 입력이면 같은 순서 — 같은 곱이 여럿이어도 메타 순위가 앞선 쪽이 먼저다."""
        dist = distribution(
            [(PHYSICAL, 10), (EffortSpread(hp=1, attack=32, speed=32), 10)],
            [("adamant", 50)],
            [("a", 10), ("b", 10)],
            [("x", 99)],
        )
        first = synthesize(dist, natures, mega_capable=False)
        assert first == synthesize(dist, natures, mega_capable=False)
        assert first[0].spread.spread == PHYSICAL
        assert first[0].item.option_id == "a"

    def test_no_items_still_yields_samples(self, natures):
        dist = distribution([(PHYSICAL, 30)], [("adamant", 40)], [], [("x", 99)])
        (sample,) = synthesize(dist, natures, mega_capable=False)
        assert sample.item is None


def _sample(item, rate=10.0):
    return Sample(
        spread=RatedSpread(PHYSICAL, rate),
        nature=RatedOption("adamant", 50),
        item=RatedOption(item, rate) if item is not None else None,
        ability=RatedOption("x", 99),
    )


class TestWithItemVariants:
    """동등 분할 — (앞 head 개 안 / 밖) × (이미 본 도구 / 새 도구 / 도구 없음) 을 한 칸씩 본다."""

    def test_adds_first_sample_of_each_missing_item(self):
        samples = [
            _sample("scarf"),
            _sample("scarf"),
            _sample("balloon"),
            _sample("scarf"),
            _sample("balloon"),
            _sample("vest"),
        ]
        assert with_item_variants(samples, head=2) == (0, 1, 2, 5)

    def test_items_already_in_head_are_not_repeated(self):
        samples = [_sample("scarf"), _sample("balloon"), _sample("balloon"), _sample("scarf")]
        assert with_item_variants(samples, head=2) == (0, 1)

    def test_no_item_counts_as_its_own_item(self):
        samples = [_sample("scarf"), _sample(None), _sample(None)]
        assert with_item_variants(samples, head=1) == (0, 1)

    @pytest.mark.parametrize(("head", "expected"), [(0, (0, 2)), (3, (0, 1, 2)), (9, (0, 1, 2))])
    def test_head_boundaries(self, head, expected):
        """경계값 분석 — head 0 이면 도구별 대표만, 길이 이상이면 전부."""
        samples = [_sample("scarf"), _sample("scarf"), _sample("balloon")]
        assert with_item_variants(samples, head=head) == expected

    def test_empty(self):
        assert with_item_variants([], head=5) == ()


class TestSelectMoves:
    def test_opponent_moves_need_ten_percent(self, moves):
        """경계값 분석 — 상대 기술은 채용률 10% 이상 (2026-12-10 사용자 결정)."""
        chosen, _ = select_moves(
            opts(("earthquake", 90), ("dragonclaw", 10.0), ("firefang", 9.9)),
            moves,
            min_rate=10.0,
        )
        assert [m.move_id for m in chosen] == ["earthquake", "dragonclaw"]

    def test_status_moves_are_not_attacks(self, moves):
        chosen, skipped = select_moves(opts(("swordsdance", 90), ("earthquake", 80)), moves)
        assert [m.move_id for m in chosen] == ["earthquake"]
        assert skipped == ()

    def test_variable_power_moves_are_reported(self, moves):
        """자이로볼처럼 위력이 정해지지 않은 기술은 빠졌다고 알린다 — 조용히 사라지지 않는다."""
        variable = next(m for m in (moves.get(i) for i in moves.ids()) if m.has_variable_power)
        chosen, skipped = select_moves(opts((variable.move_id, 90), ("earthquake", 80)), moves)
        assert [m.move_id for m in chosen] == ["earthquake"]
        assert skipped == (variable.move_id,)

    def test_limit_four(self, moves):
        chosen, _ = select_moves(
            opts(
                ("earthquake", 90),
                ("dragonclaw", 80),
                ("closecombat", 70),
                ("knockoff", 60),
                ("playrough", 50),
            ),
            moves,
        )
        assert len(chosen) == 4

    def test_unknown_move_is_reported(self, moves):
        chosen, skipped = select_moves(opts(("notamove", 90)), moves)
        assert chosen == ()
        assert skipped == ("notamove",)
