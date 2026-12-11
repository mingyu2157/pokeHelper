"""내 샘플 후보 탐색 테스트 (ADR-029 B-2, ADR-032).

판정은 대면 엔진이 하므로, 여기서는 (1) 경계가 손 검산과 맞는지, (2) 탐색이 최소·파레토를
지키는지, (3) 돌려준 후보가 모두 대면 엔진 재판정을 통과하는지를 본다.
"""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from app.domain.abilities import AbilityCatalog
from app.domain.effort import EffortSpread
from app.domain.ev_solver import AllocationPriority
from app.domain.exceptions import InvalidGoal
from app.domain.items import ItemCatalog
from app.domain.matchup import THEM, BattleBuild, MatchupContext, ScenarioKind, evaluate
from app.domain.movedex import MoveDex
from app.domain.nature import NatureCatalog, StatKey
from app.domain.pokedex import Pokedex
from app.domain.tuning import (
    MAX_CANDIDATES,
    Goal,
    GoalKind,
    ItemOption,
    distinct_natures,
    judge,
    requirements_for,
    search,
)
from app.domain.typechart import TypeChart

DATA = Path(__file__).resolve().parents[3] / "data"


def _load(name):
    with (DATA / name).open(encoding="utf-8") as file:
        return json.load(file)


@pytest.fixture(scope="module")
def context():
    abilities = _load("abilities.json")
    return MatchupContext(
        chart=TypeChart.from_mapping(_load("typechart.json")["chart"]),
        abilities=AbilityCatalog.from_mapping(abilities["abilities"], abilities["terrains"]),
        pokedex=Pokedex.from_mapping(_load("pokemon.json")["pokemon"]),
    )


@pytest.fixture(scope="module")
def moves():
    return MoveDex.from_mapping(_load("moves.json")["moves"])


@pytest.fixture(scope="module")
def natures():
    return NatureCatalog.from_mapping(_load("natures.json")["natures"])


@pytest.fixture(scope="module")
def items():
    return ItemCatalog.from_mapping(_load("items.json")["items"])


@pytest.fixture(scope="module")
def build(context, moves, natures, items):
    def make(pokemon, nature, ability, move_ids, *, mega=None, item=None, spread=None):
        return BattleBuild(
            entry=context.pokedex.get(pokemon),
            spread=spread or EffortSpread(),
            nature=natures.get(nature),
            ability=ability,
            moves=tuple(moves.get(m) for m in move_ids),
            item=items.get(item) if item else None,
            mega=context.pokedex.get(mega) if mega else None,
        )

    return make


@pytest.fixture(scope="module")
def slow_salamence(build):
    """메가보만다 고집 무투자 — 스피드 120+20 = 140."""
    return build("salamence", "adamant", "intimidate", ["doubleedge"], mega="salamencemega")


@pytest.fixture(scope="module")
def strong_garchomp(build):
    """고집 A32 S32 한카리아스 — 공격 floor(182×1.1) = 200."""
    return build(
        "garchomp",
        "adamant",
        "roughskin",
        ["earthquake"],
        spread=EffortSpread(attack=32, speed=32),
    )


@pytest.fixture(scope="module")
def my_garchomp(build):
    return build("garchomp", "jolly", "roughskin", ["earthquake"])


def _points(requirement):
    return {stat: value for stat, value in requirement.points.items() if value}


# ---------------------------------------------------------------------------
# 목표 형태
# ---------------------------------------------------------------------------


class TestGoalValidation:
    """동등 분할 — 성립할 수 없는 목표 형태마다 대표 하나."""

    def test_outspeed_takes_no_move(self, slow_salamence, moves):
        with pytest.raises(InvalidGoal):
            Goal("x", GoalKind.OUTSPEED, slow_salamence, moves.get("earthquake"))

    @pytest.mark.parametrize("kind", [GoalKind.SURVIVE, GoalKind.KNOCKOUT])
    def test_attack_goals_need_a_move(self, slow_salamence, kind):
        with pytest.raises(InvalidGoal):
            Goal("x", kind, slow_salamence)

    def test_zero_hits(self, slow_salamence, moves):
        with pytest.raises(InvalidGoal):
            Goal("x", GoalKind.SURVIVE, slow_salamence, moves.get("doubleedge"), hits=0)

    def test_duplicate_labels(self, context, my_garchomp, slow_salamence, natures):
        goal = Goal("같은 이름", GoalKind.OUTSPEED, slow_salamence)
        with pytest.raises(InvalidGoal):
            search(
                context,
                my_garchomp,
                [goal, goal],
                natures=[natures.get("jolly")],
                items=[ItemOption(None, None)],
            )


# ---------------------------------------------------------------------------
# 판정 경계 (손 검산)
# ---------------------------------------------------------------------------


class TestOutspeedBoundary:
    """경계값 분석 — 명랑 한카리아스 floor((102+20+p)×1.1) 가 140 을 넘는 첫 p.

    p=7: floor(129×1.1)=141 > 140. p=6: floor(128×1.1)=140 — 동속은 추월이 아니다.
    """

    @pytest.mark.parametrize(("points", "expected"), [(6, False), (7, True)])
    def test_judge(self, context, my_garchomp, slow_salamence, points, expected):
        goal = Goal("추월", GoalKind.OUTSPEED, slow_salamence)
        me = replace(my_garchomp, spread=EffortSpread(speed=points))
        ok, detail, _, _ = judge(context, me, goal)
        assert ok is expected
        assert detail.startswith(f"스피드 {141 if expected else 140} 대 140")

    def test_requirement(self, context, my_garchomp, slow_salamence):
        goal = Goal("추월", GoalKind.OUTSPEED, slow_salamence)
        (requirement,) = requirements_for(context, my_garchomp, goal)
        assert _points(requirement) == {StatKey.SPEED: 7}


class TestSurviveFrontier:
    """고집 A32 한카리아스 지진(자속, 강철에 2배) vs 고집 무보정 내구 저리더프.

    저리더프 HP 175+h, 방어 140+d. 공격 200.
    - d=15: floor(floor(22×100×200/155)/50)+2 = 58, 최대 58×3.0 = 174 < 175 → 버팀
    - d=14: 기초 59, 최대 177 ≥ 175 → 못 버팀
    - h=18: 방어 140 → 기초 64, 최대 192 < 193 → 버팀 (h=17 이면 192 ≥ 192)
    """

    @pytest.fixture(scope="class")
    def frontier(self, context, build, strong_garchomp, moves):
        me = build("kingambit", "adamant", "supremeoverlord", ["ironhead"])
        goal = Goal("지진 버팀", GoalKind.SURVIVE, strong_garchomp, moves.get("earthquake"))
        return me, goal, requirements_for(context, me, goal)

    def test_ends_match_hand_calculation(self, frontier):
        _, _, requirements = frontier
        assert _points(requirements[0]) == {StatKey.DEFENSE: 15}
        assert _points(requirements[-1]) == {StatKey.HP: 18}

    def test_is_pareto(self, frontier):
        """HP 가 늘면 방어는 줄어든다. 지배당한 안이 없다."""
        _, _, requirements = frontier
        pairs = [
            (r.points.get(StatKey.HP, 0), r.points.get(StatKey.DEFENSE, 0)) for r in requirements
        ]
        for (hp_a, def_a), (hp_b, def_b) in zip(pairs, pairs[1:], strict=False):
            assert hp_b > hp_a
            assert def_b < def_a

    def test_every_point_is_needed(self, context, frontier):
        """전선의 모든 안에 대해 — 버티고, 어느 축이든 1 을 빼면 못 버틴다 (최소성, 5-4 규칙 2)."""
        me, goal, requirements = frontier
        for requirement in requirements:
            hp = requirement.points.get(StatKey.HP, 0)
            defense = requirement.points.get(StatKey.DEFENSE, 0)

            def holds(h, d):
                spread = EffortSpread(hp=h, defense=d)
                return judge(context, replace(me, spread=spread), goal)[0]

            assert holds(hp, defense)
            if hp:
                assert not holds(hp - 1, defense)
            if defense:
                assert not holds(hp, defense - 1)


class TestKnockout:
    def test_impossible_returns_nothing(self, context, my_garchomp, slow_salamence, moves):
        """명랑 A32 드래곤클로도 위협 −1 이면 74~90 — 메가보만다 HP 170 을 2타에 못 잡는다."""
        goal = Goal("2타", GoalKind.KNOCKOUT, slow_salamence, moves.get("dragonclaw"), hits=2)
        assert requirements_for(context, my_garchomp, goal) == ()

    def test_minimal_points_is_a_boundary(self, context, build, moves):
        """경계값 분석 — 명랑 생명의구슬 한카리아스 지진 vs 무투자 저리더프(HP 175, 방어 140).

        본가식(ADR-034): 난수 → 자속 → 강철 2배 → 구슬 5324/4096, 단계마다 정수.
        - p=19: 공격 169 → 기초 floor(floor(22×100×169/140)/50)+2 = 55,
          최저 floor(55×0.85)=46 → 자속 69 → 138 → 구슬 179.4 → 179 ≥ 175
        - p=18: 공격 168 → 기초 54, 최저 45 → 67.5 → 67 → 134 → 174.2 → 174 < 175
          (A안에서는 기초 53 부터 175 가 닿아 p=13 이었다)
        """
        target = build("kingambit", "adamant", "supremeoverlord", ["ironhead"])
        goal = Goal("1타", GoalKind.KNOCKOUT, target, moves.get("earthquake"))
        me = build("garchomp", "jolly", "roughskin", ["earthquake"], item="lifeorb")
        (requirement,) = requirements_for(context, me, goal)
        points = requirement.points[StatKey.ATTACK]
        assert points == 19

        def holds(p):
            spread = EffortSpread(attack=p)
            return judge(context, replace(me, spread=spread), goal)[0]

        assert holds(points)
        assert not holds(points - 1)


# ---------------------------------------------------------------------------
# 성격 묶기
# ---------------------------------------------------------------------------


class TestDistinctNatures:
    def test_neutral_natures_collapse(self, natures):
        """무보정 5종은 어떤 관련 스탯에서도 같다. 먼저 온 것이 대표다."""
        neutral = [natures.get(n) for n in ("serious", "hardy", "docile", "bashful", "quirky")]
        kept = distinct_natures(neutral, frozenset(StatKey))
        assert [n.name for n in kept] == ["serious"]

    def test_speed_only_leaves_three(self, natures):
        """동등 분할 — 스피드만 보면 (올림, 내림, 무관) 세 갈래뿐이다."""
        everything = [natures.get(n) for n in natures.names()]
        assert len(distinct_natures(everything, frozenset({StatKey.SPEED}))) == 3


# ---------------------------------------------------------------------------
# 전체 탐색
# ---------------------------------------------------------------------------


class TestSearch:
    @pytest.fixture(scope="class")
    def goals(self, build, slow_salamence, strong_garchomp, moves):
        return [
            Goal("추월", GoalKind.OUTSPEED, slow_salamence),
            Goal("지진 버팀", GoalKind.SURVIVE, strong_garchomp, moves.get("earthquake")),
            Goal(
                "저리더프 1타",
                GoalKind.KNOCKOUT,
                build("kingambit", "adamant", "supremeoverlord", ["ironhead"]),
                moves.get("earthquake"),
            ),
        ]

    @pytest.fixture(scope="class")
    def item_options(self, items):
        return [
            ItemOption(None, None),
            ItemOption("choicescarf", items.get("choicescarf")),
            ItemOption("leftovers", items.get("leftovers")),
            ItemOption("choiceband", items.get("choiceband")),
            ItemOption("lifeorb", items.get("lifeorb")),
        ]

    @pytest.fixture(scope="class")
    def result(self, context, my_garchomp, goals, natures, item_options):
        return search(
            context,
            my_garchomp,
            goals,
            natures=[natures.get(n) for n in natures.names()],
            items=item_options,
        )

    def test_every_candidate_passes_reverification(self, result):
        """돌려준 후보 전부에 대해 — 최종 배분으로 다시 판정해도 목표를 만족한다."""
        assert result.candidates
        for candidate in result.candidates:
            assert all(check.satisfied for check in candidate.checks)
            assert candidate.spread.total <= 66

    def test_sorted_by_required_points(self, result):
        required = [candidate.required_points for candidate in result.candidates]
        assert required == sorted(required)
        assert len(result.candidates) <= MAX_CANDIDATES

    def test_nothing_impossible_or_rejected(self, result):
        assert result.impossible == ()
        assert result.rejected_by_verification == 0

    def test_priority_spends_the_rest(self, context, my_garchomp, goals, natures, item_options):
        """규칙 4 — 우선순위를 주면 목표 뒤 남은 포인트를 그 스탯에 붓는다."""
        result = search(
            context,
            my_garchomp,
            goals,
            natures=[natures.get("jolly")],
            items=item_options,
            priority=AllocationPriority.PHYSICAL_OFFENSE,
        )
        assert result.candidates
        assert all(c.spread.attack == 32 for c in result.candidates)

    def test_same_outcome_items_are_grouped(
        self, context, my_garchomp, slow_salamence, natures, items
    ):
        """먹다남은음식은 판정에 닿지 않는다 — 도구 없음과 같은 후보로 묶인다."""
        result = search(
            context,
            my_garchomp,
            [Goal("추월", GoalKind.OUTSPEED, slow_salamence)],
            natures=[natures.get("jolly")],
            items=[ItemOption(None, None), ItemOption("leftovers", items.get("leftovers"))],
        )
        (candidate,) = result.candidates
        assert [item.item_id for item in candidate.items] == [None, "leftovers"]


class TestNoCandidate:
    def test_reports_impossible_goal_and_closest(
        self, context, build, my_garchomp, slow_salamence, moves, natures
    ):
        """고집 S32 메가보만다(172)는 명랑 S32 한카리아스(169)로도 못 넘는다.

        나머지 목표 하나는 되므로, 가장 가까운 안이 그 목표만 만족한다고 알린다.
        """
        fast = build(
            "salamence",
            "adamant",
            "intimidate",
            ["doubleedge"],
            mega="salamencemega",
            spread=EffortSpread(attack=32, speed=32),
        )
        result = search(
            context,
            my_garchomp,
            [
                Goal("빠른 보만다 추월", GoalKind.OUTSPEED, fast),
                Goal("느린 보만다 추월", GoalKind.OUTSPEED, slow_salamence),
            ],
            natures=[natures.get("jolly")],
            items=[ItemOption(None, None)],
        )
        assert result.candidates == ()
        assert result.impossible == ("빠른 보만다 추월",)
        assert [c.option.satisfied for c in result.closest] == [("느린 보만다 추월",)]


class TestRows:
    def test_later_row_matches_full_evaluation(self, context, build, my_garchomp, moves, natures):
        """백투백 — 후보의 '발동 시' 줄 판정이 대면 엔진 전체 계산과 같다."""
        zangoose = build(
            "zangoose", "jolly", "toxicboost", ["facade"], spread=EffortSpread(attack=32)
        )
        goal = Goal("객기 버팀", GoalKind.SURVIVE, zangoose, moves.get("facade"))
        result = search(
            context,
            my_garchomp,
            [goal],
            natures=[natures.get("jolly")],
            items=[ItemOption(None, None)],
        )
        (candidate,) = result.candidates
        (row,) = [r for r in candidate.rows if r.kind is ScenarioKind.LATER_ON]
        assert (row.side, row.ability) == (THEM, "toxicboost")

        me = replace(my_garchomp, spread=candidate.spread, moves=())
        full = evaluate(context, me, zangoose)
        (later,) = [s for s in full.scenarios if s.kind is ScenarioKind.LATER_ON]
        fastest = later.theirs[0].knockout.hits_min
        assert row.satisfied == (fastest is None or fastest > 1)
