"""시드 로더 테스트.

도메인이 파일을 읽지 않으므로(ADR-007) 여기가 JSON → 도메인 객체 경계다.
데이터가 깨지면 앱이 뜨는 순간이 아니라 **첫 요청에서** 터지므로,
모든 카탈로그가 로드되는지 미리 확인한다.
"""

from app.core.seed import (
    ability_catalog,
    ability_name_map,
    ability_records,
    battle_forms,
    item_catalog,
    item_name_map,
    item_records,
    learnset,
    move_dex,
    nature_catalog,
    nature_name_map,
    pokedex,
    pokemon_name_map,
    type_chart,
)
from app.domain.abilities import AbilityEffectKind, Terrain, ability_id
from app.domain.items import ItemEffectKind
from app.domain.nature import StatKey
from app.domain.typechart import PokemonType, effectiveness


class TestLoaders:
    def test_type_chart_loads(self):
        chart = type_chart()
        assert effectiveness(chart, PokemonType.WATER, (PokemonType.FIRE,)) == 2.0

    def test_item_catalog_loads(self):
        catalog = item_catalog()
        life_orb = catalog.get("lifeorb")
        assert life_orb is not None
        assert life_orb.kind is ItemEffectKind.DAMAGE_FLAT
        assert life_orb.multiplier == 1.3

    def test_nature_catalog_loads(self):
        catalog = nature_catalog()
        assert catalog.get("jolly").raised is StatKey.SPEED
        assert len(catalog.names()) == 25

    def test_pokedex_loads(self):
        dex = pokedex()
        assert dex.get("garchomp").base_stats.speed == 102
        assert len(dex.ids()) > 200

    def test_battle_forms_load(self):
        assert battle_forms().mega_form("salamence", "salamencite") == "salamencemega"

    def test_move_dex_loads(self):
        dex = move_dex()
        earthquake = dex.get("earthquake")
        assert earthquake.power == 100
        assert earthquake.move_type is PokemonType.GROUND
        assert len(dex.ids()) > 500

    def test_pokemon_name_map_loads(self):
        names = pokemon_name_map()
        assert names.ko("garchomp") == "한카리아스"
        assert names.id_of("한카리아스") == "garchomp"

    def test_learnset_loads(self):
        assert learnset().can_learn("garchomp", "earthquake") is True
        assert len(learnset().ids()) > 200

    def test_nature_name_map_loads(self):
        assert nature_name_map().ko("jolly") == "명랑"

    def test_ability_name_map_loads(self):
        assert ability_name_map().ko("roughskin") == "까칠한피부"

    def test_item_name_map_loads(self):
        assert item_name_map().ko("lifeorb") == "생명의구슬"
        assert item_name_map().id_of("한카리아스나이트Z") == "garchompitez"


class TestItemRecordsMerge:
    """효과 시드(22종)와 이름 매핑(전체)의 합집합 — 계산과 DB 적재가 같은 것을 본다."""

    def test_effect_items_keep_their_effect(self):
        """이름 매핑이 효과 시드를 덮어쓰지 않는다."""
        assert item_catalog().get("lifeorb").kind is ItemEffectKind.DAMAGE_FLAT

    def test_named_items_without_effect_are_unmodeled(self):
        """효과 시드에 없는 도구는 NONE 이 아니라 UNMODELED 다."""
        effect = item_catalog().get("garchompite")
        assert effect is not None
        assert effect.kind is ItemEffectKind.UNMODELED

    def test_every_named_item_is_in_the_catalog(self):
        """이름이 있는데 카탈로그에 없으면, 그 도구를 고른 계산 요청이
        '알 수 없는 도구'로 거부된다."""
        missing = [i for i in item_name_map().ids() if item_catalog().get(i) is None]
        assert not missing, missing

    def test_records_and_catalog_have_the_same_ids(self):
        assert all(item_catalog().get(i) is not None for i in item_records())


class TestAbilityRecordsMerge:
    """효과 시드(상위 메타)와 이름 매핑(전체)의 합집합. 도구와 같은 구조다 (ADR-030)."""

    def test_catalog_loads_with_terrains(self):
        assert ability_catalog().require("intimidate").kind is AbilityEffectKind.ENTRY_LOWER_ATTACK
        terrain = ability_catalog().terrain(Terrain.GRASSY)
        assert terrain is not None
        assert terrain.multiplier == 1.3

    def test_named_abilities_without_effect_are_unmodeled(self):
        """동등 분할 — 효과 시드 밖의 특성은 NONE 이 아니라 UNMODELED 다."""
        assert ability_catalog().require("chlorophyll").kind is AbilityEffectKind.UNMODELED

    def test_every_pokemon_ability_is_in_the_catalog(self):
        """전수 조합 — 375종의 특성이 전부 카탈로그에 있다.

        카탈로그에 없는 id 는 도메인이 UnknownAbility 로 실패시킨다(fail-closed).
        여기서 빠진 것이 있으면 그 포켓몬이 나오는 계산이 전부 거부된다.
        """
        dex = pokedex()
        missing = sorted(
            {
                name
                for pokemon_id in dex.ids()
                for name in dex.get(pokemon_id).abilities
                if ability_catalog().get(ability_id(name)) is None
            }
        )
        assert not missing, missing

    def test_every_effect_ability_has_a_korean_name(self):
        """효과 시드의 키가 이름 매핑의 키와 같은 체계다 — 오타 키는 한글명이 없다."""
        names = ability_name_map()
        missing = [key for key in ability_records() if not names.has(key)]
        assert not missing, missing


class TestCaching:
    """정적 데이터라 프로세스당 한 번만 읽는다."""

    def test_same_instance_is_reused(self):
        assert type_chart() is type_chart()
        assert item_catalog() is item_catalog()
        assert nature_catalog() is nature_catalog()
        assert pokedex() is pokedex()
        assert move_dex() is move_dex()
        assert learnset() is learnset()
        assert pokemon_name_map() is pokemon_name_map()
        assert nature_name_map() is nature_name_map()
        assert item_name_map() is item_name_map()
        assert ability_name_map() is ability_name_map()
