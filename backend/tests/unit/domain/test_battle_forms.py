"""배틀 폼과 기본 폼의 관계, 메가스톤 연결 테스트 (ADR-031).

데이터는 `backend/data/battle_forms.json` (Showdown items.js·pokedex.json 에서 생성).
domain 은 파일을 읽지 않으므로 테스트가 읽어 주입한다 (ADR-007).
"""

import json
from pathlib import Path

import pytest

from app.domain.battle_forms import BattleForms
from app.domain.exceptions import UnknownPokemon, UnresolvedBattleForm
from app.domain.pokedex import Pokedex

DATA_DIR = Path(__file__).resolve().parents[3] / "data"


@pytest.fixture(scope="module")
def raw_data():
    with (DATA_DIR / "battle_forms.json").open(encoding="utf-8") as file:
        return json.load(file)


@pytest.fixture(scope="module")
def forms(raw_data):
    return BattleForms.from_mapping(raw_data)


@pytest.fixture(scope="module")
def pokedex():
    with (DATA_DIR / "pokemon.json").open(encoding="utf-8") as file:
        return Pokedex.from_mapping(json.load(file)["pokemon"])


class TestMegaFormLookup:
    """동등 분할 — mega_form 의 세 가지 답(메가 폼 / None / 예외)을 클래스마다 집는다."""

    def test_links_base_and_stone_to_mega(self, forms):
        assert forms.mega_form("salamence", "salamencite") == "salamencemega"
        assert forms.mega_form("garchomp", "garchompitez") == "garchompmegaz"
        assert forms.mega_form("garchomp", "garchompite") == "garchompmega"

    def test_one_species_two_stones(self, forms):
        assert forms.mega_form("charizard", "charizarditex") == "charizardmegax"
        assert forms.mega_form("charizard", "charizarditey") == "charizardmegay"

    def test_two_bases_one_mega(self, forms):
        """유대변화 개굴닌자도 같은 메가가 된다 (Showdown megaStone 정의)."""
        assert forms.mega_form("greninja", "greninjite") == "greninjamega"
        assert forms.mega_form("greninjabond", "greninjite") == "greninjamega"

    def test_alias_joins_three_tatsugiri_to_one_mega(self, forms):
        """championsbattledata 는 세 모습의 메가를 하나로 묶는다. 대조를 통과한 별칭."""
        for base in ("tatsugiri", "tatsugiridroopy", "tatsugiristretchy"):
            assert forms.mega_form(base, "tatsugirinite") == "megatatsugiri"

    def test_ordinary_item_is_not_a_mega(self, forms):
        assert forms.mega_form("salamence", "lifeorb") is None

    def test_other_species_stone_does_nothing(self, forms):
        assert forms.mega_form("salamence", "charizarditex") is None

    def test_unresolved_pair_raises(self, forms):
        """냐오닉스 암컷은 Showdown 이 따로 둔 메가가 우리 시드에 없다. 모른다고 말한다."""
        with pytest.raises(UnresolvedBattleForm):
            forms.mega_form("meowsticf", "meowsticite")


class TestRegressionSiblingInference:
    """회귀 — 첫 구현이 형제 폼 목록에서 기본 폼을 추론해 만든 틀린 연결 (JOURNAL 2026-12-10).

    championsbattledata 는 라이츄와 알로라 라이츄에 같은 형제 폼 목록을 싣는다.
    """

    @pytest.mark.parametrize(
        ("base", "stone"),
        [
            ("raichualola", "raichunitex"),
            ("raichualola", "raichunitey"),
            ("slowbrogalar", "slowbronite"),
        ],
    )
    def test_regional_forms_do_not_mega_evolve(self, forms, base, stone):
        assert forms.mega_form(base, stone) is None

    def test_mega_raichu_comes_only_from_raichu(self, forms):
        assert forms.bases_of("raichumegax") == ("raichu",)


class TestBasesAndForms:
    def test_blade_forme_comes_from_aegislash(self, forms):
        assert forms.bases_of("aegislashblade") == ("aegislash",)

    def test_forms_of_lists_every_battle_form(self, forms):
        assert forms.forms_of("charizard") == ("charizardmegax", "charizardmegay")
        assert forms.forms_of("garchomp") == ("garchompmega", "garchompmegaz")
        assert forms.forms_of("pikachu") == ()

    def test_mega_capable(self, forms):
        """동등 분할 — 메가스톤 연결 있음 / 블레이드폼만 있음 / 지역 폼 / 보류 쌍만 있음."""
        assert forms.is_mega_capable("salamence")
        assert not forms.is_mega_capable("aegislash")
        assert not forms.is_mega_capable("raichualola")
        assert not forms.is_mega_capable("meowsticf")

    def test_bases_of_non_battle_form_fails_closed(self, forms):
        with pytest.raises(UnknownPokemon):
            forms.bases_of("salamence")


class TestDataFile:
    """데이터 불변식 — 시드 두 파일이 서로 맞물리는지 본다. 깨지면 출처가 변한 것이다."""

    def test_every_battle_only_form_has_a_base(self, raw_data, pokedex):
        battle = {k for k in pokedex.ids() if pokedex.get(k).battle_only}
        assert set(raw_data["forms"]) == battle
        for form, entry in raw_data["forms"].items():
            assert entry["bases"], form

    def test_bases_are_selectable_forms(self, raw_data, pokedex):
        for form, entry in raw_data["forms"].items():
            for base in entry["bases"]:
                assert not pokedex.get(base).battle_only, f"{form} <- {base}"

    def test_links_point_to_mega_forms(self, raw_data, pokedex):
        for stone, by_base in raw_data["mega_stones"].items():
            for base, form in by_base.items():
                assert pokedex.get(form).form_kind.startswith("Mega"), f"{base}+{stone}"
                assert base in raw_data["forms"][form]["bases"], f"{base}+{stone}"

    def test_mega_stats_total_is_base_plus_100(self, raw_data, pokedex):
        """메가진화는 종족값 합이 정확히 100 오른다. 다른 폼의 값을 집으면 깨진다.

        주의: 알로라 라이츄는 라이츄와 합이 같아 이 검사로는 잘못된 연결을 못 잡았다.
        그래서 `TestRegressionSiblingInference` 를 따로 둔다.
        """
        for by_base in raw_data["mega_stones"].values():
            for base, form in by_base.items():
                assert _total(pokedex, form) == _total(pokedex, base) + 100, f"{form} vs {base}"

    def test_unresolved_is_exactly_the_known_set(self, raw_data):
        """보류가 늘면 새 출처 불일치다. 조용히 늘지 않게 목록째로 고정한다."""
        assert set(raw_data["unresolved"]) == {"meowsticf|meowsticite"}


def _total(pokedex: Pokedex, showdown_id: str) -> int:
    s = pokedex.get(showdown_id).base_stats
    return s.hp + s.attack + s.defense + s.sp_attack + s.sp_defense + s.speed
