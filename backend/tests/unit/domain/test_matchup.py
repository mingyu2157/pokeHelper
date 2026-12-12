"""대면 계산 테스트 (ADR-029 B-1b)."""

import json
import math
from pathlib import Path

import pytest

from app.domain.abilities import AbilityCatalog
from app.domain.damage import calculate
from app.domain.effort import EffortSpread
from app.domain.items import ItemCatalog
from app.domain.matchup import (
    ME,
    THEM,
    UNREACHABLE_HITS,
    BattleBuild,
    MatchupContext,
    ScenarioKind,
    best_hits,
    evaluate,
    evaluate_base,
    evaluate_switch_in,
    knockout,
    threat_key,
)
from app.domain.models import Attacker, Defender, MoveCategory, MoveSpec
from app.domain.movedex import MoveDex
from app.domain.nature import NatureCatalog
from app.domain.pokedex import Pokedex
from app.domain.speed import TurnOrder
from app.domain.typechart import PokemonType as T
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


PHYSICAL = EffortSpread(hp=2, attack=32, speed=32)


@pytest.fixture(scope="module")
def build(context, moves, natures, items):
    def make(pokemon, nature, ability, move_ids, *, mega=None, item=None, spread=PHYSICAL):
        return BattleBuild(
            entry=context.pokedex.get(pokemon),
            spread=spread,
            nature=natures.get(nature),
            ability=ability,
            moves=tuple(moves.get(m) for m in move_ids),
            item=items.get(item) if item else None,
            mega=context.pokedex.get(mega) if mega else None,
        )

    return make


@pytest.fixture(scope="module")
def mega_salamence(build):
    return build("salamence", "adamant", "intimidate", ["doubleedge"], mega="salamencemega")


@pytest.fixture(scope="module")
def garchomp(build):
    return build("garchomp", "jolly", "roughskin", ["earthquake", "dragonclaw"])


# ---------------------------------------------------------------------------
# 확정타
# ---------------------------------------------------------------------------


class TestKnockout:
    def test_matches_damage_summary_without_special_rules(self, context):
        """백투백 테스트 — 특수 규칙이 없으면 `damage.calculate()` 의 판정과 같다."""
        result = calculate(
            context.chart,
            Attacker(attack_stat=150, special_attack_stat=150, types=(T.NORMAL,)),
            Defender(defense_stat=100, special_defense_stat=100, hp_stat=150, types=(T.NORMAL,)),
            MoveSpec(power=90, move_type=T.NORMAL, category=MoveCategory.PHYSICAL),
        )
        ours = knockout(result.rolls, result.rolls, 150)
        assert ours.summary == result.ko_summary
        assert (ours.hits_min, ours.hits_max) == (result.hits_to_ko_min, result.hits_to_ko_max)
        assert ours.ohko_chance == result.ohko_chance

    def test_first_hit_reduction(self):
        """멀티스케일 — 첫 타 50, 이후 100. HP 100 이면 2타 (첫 타도 100 이면 1타)."""
        assert knockout((50,) * 16, (100,) * 16, 100).summary == "확정 2타"
        assert knockout((100,) * 16, (100,) * 16, 100).summary == "확정 1타"

    @pytest.mark.parametrize(("roll", "expected"), [(100, "확정 2타"), (99, "확정 2타")])
    def test_sturdy_boundary(self, roll, expected):
        """경계값 분석 — 옹골참은 HP 이상이든 HP−1 이든 첫 타를 버틴다."""
        outcome = knockout((roll,) * 16, (roll,) * 16, 100, survives_from_full=True)
        assert outcome.summary == expected
        assert outcome.ohko_chance == 0.0

    def test_disguise_chip(self):
        """탈 — 첫 공격은 1/8(20)만 깎이고 이후 70씩: 160 → 140 → 2타 더 = 3타."""
        outcome = knockout((150,) * 16, (70,) * 16, 160, first_hit_fixed=20)
        assert (outcome.hits_min, outcome.hits_max) == (3, 3)

    def test_min_and_max_roll(self):
        """최소·최대 roll 을 둘 다 본다 — 최고 roll 로 1타, 최저 roll 로 2타면 난수 1타.

        roll 85~100 중 HP 95 이상은 95·96·97·98·99·100 의 6개 → 6/16 = 37.5%.
        """
        rolls = tuple(range(85, 101))
        outcome = knockout(rolls, rolls, 95)
        assert (outcome.hits_min, outcome.hits_max) == (1, 2)
        assert outcome.summary == "난수 1타 (37.5%)"

    def test_immune(self):
        assert knockout((0,) * 16, (0,) * 16, 100).summary == "효과 없음"


# ---------------------------------------------------------------------------
# 대면
# ---------------------------------------------------------------------------


class TestMegaSalamenceVsGarchomp:
    """손으로 검산한 대면. 기댓값의 근거를 독스트링에 남긴다.

    데미지는 ADR-034 본가식: 난수(내림) → 자속(.5 내림 반올림) → 상성 순서로 정수를 만든다.

    - 메가보만다 고집 A32: 공격 floor((145+20+32)×1.1)=216, 스피드 120+20+32=172, 방어 150, HP 172
    - 한카리아스 명랑 A32 S32: 공격 182, 스피드 floor(154×1.1)=169, 방어 115, HP 185
    """

    @pytest.fixture(scope="class")
    def result(self, context, mega_salamence, garchomp):
        return evaluate(context, mega_salamence, garchomp)

    def test_speed(self, result):
        assert (result.base.my_speed, result.base.their_speed) == (172, 169)
        assert result.base.order is TurnOrder.FASTER

    def test_aerilate_double_edge(self, result):
        """스카이스킨은 위력 단계다: 위력 120 × 4915/4096 = 144.0 → 144.

        기초 floor(floor(22×144×216/115)/50)+2 = 121.
        최저 floor(121×0.85)=102 → 자속 153, 최고 121 → 181.5 → 181. HP 185 에 확정 2타.
        """
        (line,) = result.base.mine
        assert line.move_type is T.FLYING
        assert "aerilate" in line.applied
        assert (round(line.min_percent * 185 / 100), round(line.max_percent * 185 / 100)) == (
            153,
            181,
        )
        assert line.knockout.summary == "확정 2타"

    def test_intimidate_lowers_garchomp(self, result):
        """위협 −1: 공격 182 → 121. 기초 floor(floor(22×80×121/150)/50)+2 = 30.

        최저 floor(30×0.85)=25 → 자속 37.5 → 37 → 약점 74, 최고 30 → 45 → 90.
        """
        earthquake, dragon_claw = result.base.theirs
        assert earthquake.knockout.summary == "효과 없음"  # 메가보만다는 비행타입
        assert (
            round(dragon_claw.min_percent * 172 / 100),
            round(dragon_claw.max_percent * 172 / 100),
        ) == (74, 90)

    def test_entry_off_row(self, result):
        """위협이 꺼진 줄 — 공격 182, 기초 44.

        최저 floor(44×0.85)=37 → 55.5 → 55 → 110, 최고 132.
        """
        (off,) = [s for s in result.scenarios if s.kind is ScenarioKind.ENTRY_OFF]
        _, dragon_claw = off.theirs
        assert round(dragon_claw.max_percent * 172 / 100) == 132
        assert round(dragon_claw.min_percent * 172 / 100) == 110

    def test_base_row_first(self, result):
        assert result.scenarios[0].kind is ScenarioKind.BASE


class TestEvaluateBase:
    """백투백 테스트 — 기본 줄만 계산하는 경로가 전체 계산의 첫 줄과 같다."""

    @pytest.mark.parametrize(
        "mine",
        [
            # 위협·스카이스킨·메가진화
            ("salamence", "adamant", "intimidate", ["doubleedge"], "salamencemega"),
            # 반대 상태 줄(블레이드폼)이 생기는 대면
            ("aegislash", "quiet", "stancechange", ["shadowball"], None),
        ],
    )
    def test_matches_full_evaluation(self, context, build, garchomp, mine):
        pokemon, nature, ability, move_ids, mega = mine
        me = build(pokemon, nature, ability, move_ids, mega=mega)
        assert evaluate_base(context, me, garchomp) == evaluate(context, me, garchomp).base


class TestStatItems:
    """도구의 실수치 배율 (구애머리띠·돌격조끼). 손으로 검산한 값.

    특성·날씨와 같은 실수치 단계라 랭크 다음에 곱하고 내림한다 (ADR-007, items.STAT).
    """

    def test_choice_band_after_intimidate(self, context, build, mega_salamence):
        """구애머리띠 한카리아스 vs 메가보만다(위협).

        공격 182 → 위협 −1 floor(182×2/3)=121 → 머리띠 floor(121×1.5)=181.
        기초 floor(floor(22×80×181/150)/50)+2 = 44 → 110~132 (위협이 꺼진 줄과 같은 기초).
        (도구 없으면 74~90 — TestMegaSalamenceVsGarchomp)
        """
        banded = build("garchomp", "jolly", "roughskin", ["dragonclaw"], item="choiceband")
        result = evaluate(context, banded, mega_salamence)
        (claw,) = result.base.mine
        assert (round(claw.min_percent * 172 / 100), round(claw.max_percent * 172 / 100)) == (
            110,
            132,
        )

    @pytest.mark.parametrize(
        ("item", "low", "high", "summary_prefix"),
        [
            # 특방 85+20=105. 기초 floor(floor(22×130×126/105)/50)+2=70
            # 최저 floor(70×0.85)=59 → 자속 88.5 → 88 → 약점 176, 최고 70 → 105 → 210
            (None, 176, 210, "난수 1타"),
            # 조끼 157. 기초 floor(floor(22×130×126/157)/50)+2=47
            # 최저 floor(47×0.85)=39 → 58.5 → 58 → 116, 최고 47 → 70.5 → 70 → 140
            ("assaultvest", 116, 140, "확정 2타"),
        ],
    )
    def test_assault_vest(self, context, build, item, low, high, summary_prefix):
        """메가보만다(고집, 특공 floor(140×0.9)=126) 용성군 vs 한카리아스 HP 185."""
        salamence = build(
            "salamence", "adamant", "intimidate", ["dracometeor"], mega="salamencemega"
        )
        garchomp = build("garchomp", "jolly", "roughskin", ["dragonclaw"], item=item)
        (meteor,) = evaluate(context, salamence, garchomp).base.mine
        assert (round(meteor.min_percent * 185 / 100), round(meteor.max_percent * 185 / 100)) == (
            low,
            high,
        )
        assert meteor.knockout.summary.startswith(summary_prefix)

    def test_assault_vest_ignores_physical(self, context, build, mega_salamence):
        """동등 분할 — 조끼는 특방에만. 물리 기술(이판사판태클) 결과는 도구 없을 때와 같다."""
        plain = build("garchomp", "jolly", "roughskin", ["dragonclaw"])
        vest = build("garchomp", "jolly", "roughskin", ["dragonclaw"], item="assaultvest")
        (a,) = evaluate(context, mega_salamence, plain).base.mine
        (b,) = evaluate(context, mega_salamence, vest).base.mine
        assert (a.min_percent, a.max_percent) == (b.min_percent, b.max_percent)


class TestAlternateRows:
    def test_toxic_boost_later_row(self, context, build, garchomp):
        """메타모픽 관계 — 독폭주를 켠 줄의 데미지는 기본 줄보다 크다."""
        zangoose = build("zangoose", "jolly", "toxicboost", ["facade"])
        result = evaluate(context, garchomp, zangoose)
        (later,) = [s for s in result.scenarios if s.kind is ScenarioKind.LATER_ON]
        assert (later.side, later.ability) == (THEM, "toxicboost")
        assert later.theirs[0].max_percent > result.base.theirs[0].max_percent * 1.9

    def test_blade_defense_row(self, context, build, garchomp):
        """킬가르도가 블레이드폼(방어 50)으로 맞으면 실드폼(방어 140)보다 많이 들어간다."""
        aegislash = build(
            "aegislash",
            "quiet",
            "stancechange",
            ["shadowball"],
            spread=EffortSpread(hp=32, sp_attack=32),
        )
        result = evaluate(context, garchomp, aegislash)
        (blade,) = [s for s in result.scenarios if s.kind is ScenarioKind.BLADE_DEFENSE]
        assert blade.side == THEM
        assert blade.mine[0].max_percent > result.base.mine[0].max_percent * 2

    def test_no_alternate_rows_without_triggers(self, context, build, garchomp):
        other = build("garchomp", "adamant", "roughskin", ["dragonclaw"])
        result = evaluate(context, garchomp, other)
        assert [s.kind for s in result.scenarios] == [ScenarioKind.BASE]


class TestDefenderRules:
    def test_disguise_takes_an_extra_hit(self, context, build, garchomp):
        mimikyu = build("mimikyu", "jolly", "disguise", ["playrough"])
        result = evaluate(context, garchomp, mimikyu)
        earthquake, dragon_claw = result.base.mine
        assert dragon_claw.knockout.summary == "효과 없음"  # 페어리타입
        assert earthquake.knockout.hits_min >= 2
        assert earthquake.knockout.ohko_chance == 0.0

    def test_multiscale_first_hit_only(self, context, build, garchomp):
        """멀티스케일은 첫 타만 반감 — 퍼센트는 첫 타 기준이라 반감된 값이 보인다."""
        dragonite = build("dragonite", "adamant", "multiscale", ["extremespeed"])
        with_scale = evaluate(context, garchomp, dragonite).base.mine[1]
        without = evaluate(
            context, garchomp, build("dragonite", "adamant", "innerfocus", ["extremespeed"])
        ).base.mine[1]
        assert with_scale.max_percent < without.max_percent * 0.51


class TestThreatKey:
    def test_threat_order(self, context, mega_salamence, garchomp, build):
        """한카리아스의 지진은 메가보만다에 무효지만 드래곤클로는 들어간다 — 타수는 유한하다."""
        scenario = evaluate(context, mega_salamence, garchomp).base
        their_hits, order_rank, my_hits = threat_key(scenario)
        assert their_hits == best_hits(scenario.theirs) < UNREACHABLE_HITS
        assert order_rank == 2  # 내가 빠르다
        assert my_hits == -2

    def test_unreachable_when_every_move_is_immune(self, context, build):
        me = build(
            "rotomwash", "modest", "levitate", ["thunderbolt"], spread=EffortSpread(sp_attack=32)
        )
        them = build("garchomp", "jolly", "roughskin", ["earthquake"])
        scenario = evaluate(context, me, them).base
        assert best_hits(scenario.theirs) == UNREACHABLE_HITS
        assert scenario.mine[0].knockout.summary == "효과 없음"  # 전기 → 땅 무효


def test_sides_are_indexed(context, mega_salamence, garchomp):
    scenario = evaluate(context, mega_salamence, garchomp).base
    assert ME == 0 and THEM == 1
    assert len(scenario.mine) == 1 and len(scenario.theirs) == 2


# ---------------------------------------------------------------------------
# 교체로 들어오는 장면 (B-3)
# ---------------------------------------------------------------------------


def _damage(line, hp):
    """퍼센트를 데미지로 되돌린다. 퍼센트는 roll / hp × 100 이라 정수로 돌아온다."""
    return round(line.max_percent * hp / 100), round(line.min_percent * hp / 100)


@pytest.fixture(scope="module")
def weavile(build):
    return build("weavile", "jolly", "pressure", ["knockoff", "icepunch"])


class TestSwitchIn:
    """교체로 받는 한 방과 그 뒤의 대면 (2026-12-10 사용자 확인)."""

    def test_takes_the_hardest_move(self, context, garchomp, weavile):
        """백투백 테스트 — 특성이 끼지 않는 대면에서 받는 한 방은 첫 턴 줄의 같은 기술과 같다.

        위브의 기술 중 한카리아스에게 가장 아픈 냉동펀치(4배)를 맞고 쓰러진다.
        """
        switch = evaluate_switch_in(context, garchomp, weavile)
        base = evaluate_base(context, garchomp, weavile)
        assert switch.hit is not None and switch.hit.move_id == "icepunch"
        assert switch.hit.max_percent == base.theirs[1].max_percent
        assert switch.remaining == 0

    def test_remaining_hp_uses_the_highest_roll(self, context, build, weavile):
        """멀티스케일은 교체로 받는 한 방에만 걸린다 — 다음 턴부터는 남은 HP 를 그대로 센다."""
        dragonite = build("dragonite", "adamant", "multiscale", ["extremespeed"])
        switch = evaluate_switch_in(context, dragonite, weavile)
        assert switch.hit is not None
        highest, _ = _damage(switch.hit, switch.hp)
        assert 0 < switch.remaining == switch.hp - highest
        punch = switch.duel.theirs[1]
        _, lowest = _damage(punch, switch.hp)
        assert punch.knockout.hits_max == math.ceil(switch.remaining / lowest)
        assert punch.max_percent > switch.hit.max_percent * 1.9  # 반감이 풀렸다

    def test_without_multiscale_the_same_hit_knocks_out(self, context, build, weavile):
        """차등 단정 — 같은 망나뇽이 정신력이면 교체로 받지 못한다."""
        dragonite = build("dragonite", "adamant", "innerfocus", ["extremespeed"])
        assert evaluate_switch_in(context, dragonite, weavile).remaining == 0

    def test_focus_sash_leaves_one_hp(self, context, build, weavile):
        chomp = build("garchomp", "jolly", "roughskin", ["earthquake"], item="focussash")
        switch = evaluate_switch_in(context, chomp, weavile)
        assert switch.remaining == 1
        assert switch.duel.theirs[1].knockout.summary == "확정 1타"  # 띠는 이미 썼다
        assert switch.duel.theirs[1].held_by is None


class TestHeldBy:
    """차등 단정 — 기합의띠를 든 한카리아스와 안 든 한카리아스의 같은 기술 줄을 비교한다."""

    def test_sash_is_named_when_it_actually_holds(self, context, build, weavile):
        sash = build("garchomp", "jolly", "roughskin", ["earthquake"], item="focussash")
        punch = evaluate_base(context, sash, weavile).theirs[1]
        assert punch.move_id == "icepunch" and punch.max_percent >= 100
        assert punch.held_by == "focussash"
        assert punch.knockout.summary == "확정 2타"

    def test_not_named_without_the_item(self, context, build, weavile):
        plain = build("garchomp", "jolly", "roughskin", ["earthquake"])
        punch = evaluate_base(context, plain, weavile).theirs[1]
        assert punch.held_by is None
        assert punch.knockout.hits_min == 1

    def test_not_named_when_the_hit_would_not_knock_out(self, context, build, weavile):
        """경계값 분석 — 최고 roll 도 HP 에 못 미치는 기술이면 띠가 일하지 않는다."""
        sash = build("garchomp", "jolly", "roughskin", ["earthquake"], item="focussash")
        lines = evaluate_base(context, sash, weavile).theirs
        assert any(line.max_percent < 100 for line in lines)  # 깨트리기 — 띠가 일하지 않는 줄
        for line in lines:
            assert (line.held_by == "focussash") == (line.max_percent >= 100)

    def test_mega_takes_the_hit_in_base_form(self, context, mega_salamence, garchomp):
        """교체 턴은 기본 폼(방어 80)으로, 다음 턴은 메가 폼(방어 130)으로 맞는다.

        백투백 테스트 — 다음 턴 줄의 퍼센트는 첫 턴 줄(메가 폼, 위협 −1)과 같다.
        """
        switch = evaluate_switch_in(context, mega_salamence, garchomp)
        base = evaluate_base(context, mega_salamence, garchomp)
        assert switch.hit is not None and switch.hit.move_id == "dragonclaw"
        assert switch.hit.max_percent > base.theirs[1].max_percent
        assert switch.duel.theirs[1].max_percent == base.theirs[1].max_percent
        assert switch.duel.kind is ScenarioKind.SWITCH_IN

    def test_standing_intimidate_does_not_weaken_incoming(self, context, garchomp, mega_salamence):
        """첫 턴엔 메가보만다의 위협에 공격 −1, 교체로 들어오면 위협을 맞지 않는다."""
        switch = evaluate_switch_in(context, garchomp, mega_salamence)
        base = evaluate_base(context, garchomp, mega_salamence)
        assert switch.duel.mine[1].max_percent > base.mine[1].max_percent

    def test_no_damaging_move(self, context, garchomp, build):
        idle = build("weavile", "jolly", "pressure", [])
        switch = evaluate_switch_in(context, garchomp, idle)
        assert switch.hit is None
        assert switch.remaining == switch.hp
