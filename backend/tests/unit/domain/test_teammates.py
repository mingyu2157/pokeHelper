"""파티 약점과 동료 후보 테스트 (ADR-029 B-3, ADR-033)."""

import json
from pathlib import Path

import pytest

from app.domain.abilities import AbilityCatalog, Terrain
from app.domain.damage import Weather
from app.domain.effort import EffortSpread
from app.domain.exceptions import InvalidParty
from app.domain.matchup import (
    UNREACHABLE_HITS,
    AttackLine,
    BattleBuild,
    Knockout,
    MatchupContext,
    Scenario,
    ScenarioKind,
    SwitchIn,
)
from app.domain.movedex import MoveDex
from app.domain.nature import NatureCatalog
from app.domain.pokedex import Pokedex
from app.domain.speed import TurnOrder
from app.domain.teammates import (
    WALL_HITS,
    Outcome,
    assess_opponent,
    best_fit,
    check_cover,
    duel_outcome,
    fastest_hits,
    is_walled,
    ranked_fits,
    switch_outcome,
)
from app.domain.typechart import PokemonType as T
from app.domain.typechart import TypeChart

DATA = Path(__file__).resolve().parents[3] / "data"
PHYSICAL = EffortSpread(hp=2, attack=32, speed=32)
BULKY = EffortSpread(hp=32, defense=32, sp_defense=2)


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
def build(context):
    moves = MoveDex.from_mapping(_load("moves.json")["moves"])
    natures = NatureCatalog.from_mapping(_load("natures.json")["natures"])

    def make(pokemon, nature, ability, move_ids, *, spread=PHYSICAL):
        return BattleBuild(
            entry=context.pokedex.get(pokemon),
            spread=spread,
            nature=natures.get(nature),
            ability=ability,
            moves=tuple(moves.get(m) for m in move_ids),
        )

    return make


@pytest.fixture(scope="module")
def garchomp(build):
    return build("garchomp", "jolly", "roughskin", ["earthquake", "dragonclaw"])


@pytest.fixture(scope="module")
def weavile(build):
    """A32 S32 명랑 위브 — 냉동펀치가 한카리아스에게 4배다."""
    return build("weavile", "jolly", "pressure", ["icepunch", "knockoff"])


@pytest.fixture(scope="module")
def weak_weavile(build):
    """악의 기술만 든 위브 — 한카리아스에게 덜 위협적인 샘플."""
    return build("weavile", "jolly", "pressure", ["knockoff"])


@pytest.fixture(scope="module")
def corviknight(build):
    """H32 B32 장난꾸러기 아머까오 — 얼음 반감, 땅 무효."""
    return build("corviknight", "impish", "pressure", ["bravebird", "bodypress"], spread=BULKY)


@pytest.fixture(scope="module")
def dragonite(build):
    return build("dragonite", "adamant", "multiscale", ["extremespeed", "earthquake"])


# ---------------------------------------------------------------------------
# 이김 / 짐 / 갈림
# ---------------------------------------------------------------------------


def _line(hits_min, hits_max):
    return AttackLine(
        move_id="tackle",
        move_type=T.NORMAL,
        min_percent=0.0,
        max_percent=0.0,
        knockout=Knockout("", 0.0, hits_min, hits_max),
        applied=(),
        unmodeled=(),
    )


def _scenario(mine, theirs, order):
    return Scenario(
        kind=ScenarioKind.BASE,
        side=None,
        ability=None,
        weather=Weather.CLEAR,
        terrain=Terrain.NONE,
        my_speed=100,
        their_speed=100,
        order=order,
        mine=(_line(*mine),),
        theirs=(_line(*theirs),),
        events=(),
    )


F, S, TIE = TurnOrder.FASTER, TurnOrder.SLOWER, TurnOrder.SPEED_TIE


class TestDuelOutcome:
    """결정 테이블 — (내 타수 최고/최저 roll, 상대 타수 최고/최저 roll, 스피드) → 이김/짐/갈림.

    내 타수는 최저 roll(확정), 상대 타수는 최고 roll(가장 빠른 경우)로 센다.
    """

    @pytest.mark.parametrize(
        ("mine", "theirs", "order", "expected"),
        [
            ((1, 1), (2, 2), S, Outcome.WIN),  # 타수가 적으면 느려도 이긴다
            ((2, 2), (2, 2), F, Outcome.WIN),  # 같으면 빠른 쪽
            ((2, 2), (2, 2), S, Outcome.LOSE),
            ((2, 2), (2, 2), TIE, Outcome.CONTESTED),  # 동속은 운
            ((1, 2), (2, 3), S, Outcome.CONTESTED),  # 확정 2타 = 상대 최고 roll 2타, 느리다
            ((1, 2), (1, 2), F, Outcome.CONTESTED),  # 난수끼리 — 이긴다고 하지 않는다
            ((None, None), (None, None), F, Outcome.CONTESTED),  # 서로 못 잡는다
            ((None, None), (3, 3), F, Outcome.LOSE),
            ((3, 3), (None, None), S, Outcome.WIN),
            ((2, None), (3, 3), F, Outcome.CONTESTED),  # 최저 roll 로는 못 잡는다
        ],
    )
    def test_table(self, mine, theirs, order, expected):
        assert duel_outcome(_scenario(mine, theirs, order)) is expected

    def test_fastest_hits_without_any_knockout(self):
        assert fastest_hits((_line(None, None),)) == UNREACHABLE_HITS


class TestWalled:
    """경계값 분석 — 확정 2타는 돌파, 확정 3타부터 돌파 불가 (WALL_HITS = 3)."""

    @pytest.mark.parametrize(
        ("hits", "walled"),
        [(WALL_HITS - 1, False), (WALL_HITS, True), (None, True)],
    )
    def test_boundary(self, hits, walled):
        assert is_walled(_scenario((hits, hits), (1, 1), F)) is walled


def test_knocked_out_on_switch_is_a_loss():
    """받는 한 방에 쓰러지면 다음 턴 줄이 이기는 모양이어도 짐이다."""
    winning_duel = _scenario((1, 1), (2, 2), F)
    switch = SwitchIn(hit=None, hp=100, remaining=0, duel=winning_duel)
    assert switch_outcome(switch) is Outcome.LOSE
    assert switch_outcome(SwitchIn(hit=None, hp=100, remaining=1, duel=winning_duel)) is (
        Outcome.WIN
    )


# ---------------------------------------------------------------------------
# 파티 약점
# ---------------------------------------------------------------------------


class TestAssessOpponent:
    def test_picks_the_most_threatening_sample(self, context, garchomp, weak_weavile, weavile):
        """냉동펀치를 든 샘플(1번)이 대표다. 한카리아스는 확정 1타를 맞고 진다."""
        result = assess_opponent(context, [garchomp], [weak_weavile, weavile])
        (check,) = result.checks
        assert (check.sample, check.outcome) == (1, Outcome.LOSE)
        assert result.sample == 1
        assert result.face_weakness and not result.break_weakness
        assert result.is_weakness

    def test_one_winner_removes_the_face_weakness(self, context, garchomp, corviknight, weavile):
        result = assess_opponent(context, [garchomp, corviknight], [weavile])
        assert [c.outcome for c in result.checks] == [Outcome.LOSE, Outcome.WIN]
        assert not result.is_weakness

    def test_break_weakness(self, context, garchomp, corviknight):
        """지진 무효, 드래곤클로 확정 3타 이상 — 한카리아스로는 아머까오를 뚫지 못한다."""
        result = assess_opponent(context, [garchomp], [corviknight])
        assert result.break_weakness
        assert result.checks[0].walled

    @pytest.mark.parametrize("party_empty", [True, False])
    def test_empty_input(self, context, garchomp, weavile, party_empty):
        """부정 테스트 — 비어 있으면 '약점 없음'으로 넘기지 않는다."""
        with pytest.raises(InvalidParty):
            if party_empty:
                assess_opponent(context, [], [weavile])
            else:
                assess_opponent(context, [garchomp], [])


# ---------------------------------------------------------------------------
# 동료 후보
# ---------------------------------------------------------------------------


class TestCover:
    def test_corviknight_covers_weavile_both_ways(self, context, corviknight, weavile):
        check = check_cover(context, corviknight, weavile)
        assert (check.face, check.switch_in) == (Outcome.WIN, Outcome.WIN)
        assert check.covers

    def test_multiscale_survives_but_still_loses(self, context, dragonite, weavile):
        """망나뇽은 멀티스케일로 한 방은 버티지만, 남은 HP 로 냉동펀치를 또 맞는다."""
        check = check_cover(context, dragonite, weavile)
        assert check.switch.remaining > 0
        assert check.switch_in is Outcome.LOSE
        assert not check.covers


class TestBestFit:
    def test_picks_the_sample_that_covers(self, context, dragonite, corviknight, weavile):
        fit = best_fit(context, [dragonite, corviknight], [weavile])
        assert fit.sample == 1
        assert (fit.covered, fit.switch_wins, fit.face_wins) == (1, 1, 1)

    def test_tie_keeps_the_first(self, context, corviknight, weavile):
        """같은 결과면 앞의 샘플(채용률 곱 순)."""
        assert best_fit(context, [corviknight, corviknight], [weavile]).sample == 0

    def test_no_samples(self, context, weavile):
        with pytest.raises(InvalidParty):
            best_fit(context, [], [weavile])


class TestRankedFits:
    """동등 분할 — 받아주는 샘플 / 못 받는 샘플 / 같은 결과 샘플이 섞였을 때의 순서."""

    def test_all_samples_in_cover_order(self, context, dragonite, corviknight, weavile):
        fits = ranked_fits(context, [dragonite, corviknight], [weavile])
        assert [fit.sample for fit in fits] == [1, 0]
        assert [fit.covered for fit in fits] == [1, 0]

    def test_ties_keep_input_order(self, context, corviknight, dragonite, weavile):
        """같은 결과면 앞의 샘플(채용률 곱 순)이 앞선다 — 안정 정렬."""
        fits = ranked_fits(context, [dragonite, corviknight, corviknight], [weavile])
        assert [fit.sample for fit in fits] == [1, 2, 0]

    def test_best_fit_is_the_first(self, context, dragonite, corviknight, weavile):
        samples = [dragonite, corviknight]
        assert best_fit(context, samples, [weavile]) == ranked_fits(context, samples, [weavile])[0]

    def test_no_samples(self, context, weavile):
        with pytest.raises(InvalidParty):
            ranked_fits(context, [], [weavile])
