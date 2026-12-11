"""시드 데이터 로더.

`backend/data/*.json` 을 읽어 도메인 객체로 만든다.
**도메인은 파일을 읽지 않는다** (ADR-007) — 그 책임이 여기 있다.

프로세스당 한 번만 읽고 재사용한다. 레귤레이션 단위로 바뀌는 정적 데이터라
런타임에 다시 읽을 이유가 없다.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

from app.domain.abilities import AbilityCatalog
from app.domain.battle_forms import BattleForms
from app.domain.items import ItemCatalog
from app.domain.learnset import Learnset
from app.domain.movedex import MoveDex
from app.domain.names import NameMap
from app.domain.nature import NatureCatalog
from app.domain.pokedex import Pokedex
from app.domain.typechart import TypeChart

DATA_DIR: Final[Path] = Path(__file__).resolve().parent.parent.parent / "data"


def _load(filename: str) -> dict[str, Any]:
    with (DATA_DIR / filename).open(encoding="utf-8") as file:
        data: dict[str, Any] = json.load(file)
    return data


@lru_cache(maxsize=1)
def type_chart() -> TypeChart:
    return TypeChart.from_mapping(_load("typechart.json")["chart"])


#: 효과 시드에 없는 도구의 출처 표지. 수치가 없으니 "어디서 온 수치인가"가 아니라
#: "수치가 없다"를 적는다.
UNMODELED_SOURCE: Final[str] = "unmodeled"


@lru_cache(maxsize=1)
def item_records() -> dict[str, dict[str, Any]]:
    """도구 id → 효과 레코드. **이름이 있는 모든 도구**를 담는다.

    효과 시드(`items.json`)는 계산에 쓰는 도구만 담고, 이름 매핑(`name_map_items.json`)은
    챔피언스의 지닐 수 있는 도구 전부를 담는다. 효과 시드에 없는 도구는 `UNMODELED` 로
    채운다 — `NONE`("데미지와 무관")으로 채우면 메가스톤 같은 도구에 거짓말을 하게 된다.

    DB 적재(`scripts/load_seed_to_db.py`)와 계산 카탈로그가 **같은 합집합**을 쓰도록
    여기 한 곳에서 만든다.
    """
    effects: dict[str, dict[str, Any]] = _load("items.json")["items"]
    names: dict[str, dict[str, Any]] = _load("name_map_items.json")["items"]
    records = {item_id: dict(record) for item_id, record in effects.items()}
    for item_id, name in names.items():
        records.setdefault(
            item_id,
            {"name_en": name["en"], "kind": "UNMODELED", "source": UNMODELED_SOURCE},
        )
    return records


@lru_cache(maxsize=1)
def item_catalog() -> ItemCatalog:
    return ItemCatalog.from_mapping(item_records())


@lru_cache(maxsize=1)
def ability_records() -> dict[str, dict[str, Any]]:
    """특성 id → 효과 레코드. **이름이 있는 모든 특성**을 담는다 (도구와 같은 구조).

    효과 시드(`abilities.json`)는 상위 메타에 나오는 특성만 담는다. 나머지는 `UNMODELED`
    로 채운다 — 카탈로그에 없는 id 는 도메인이 실패시키므로(fail-closed), 이름만 있는
    특성도 "아직 계산에 넣지 않았다"는 표지를 달고 들어가야 한다 (ADR-030).
    """
    effects: dict[str, dict[str, Any]] = _load("abilities.json")["abilities"]
    names: dict[str, dict[str, Any]] = _load("name_map_abilities.json")["abilities"]
    records = {key: dict(record) for key, record in effects.items()}
    for key, name in names.items():
        records.setdefault(
            key,
            {"name_en": name["en"], "kind": "UNMODELED", "source": UNMODELED_SOURCE},
        )
    return records


@lru_cache(maxsize=1)
def ability_catalog() -> AbilityCatalog:
    return AbilityCatalog.from_mapping(ability_records(), _load("abilities.json")["terrains"])


@lru_cache(maxsize=1)
def nature_catalog() -> NatureCatalog:
    return NatureCatalog.from_mapping(_load("natures.json")["natures"])


@lru_cache(maxsize=1)
def pokedex() -> Pokedex:
    return Pokedex.from_mapping(_load("pokemon.json")["pokemon"])


@lru_cache(maxsize=1)
def battle_forms() -> BattleForms:
    return BattleForms.from_mapping(_load("battle_forms.json"))


@lru_cache(maxsize=1)
def move_dex() -> MoveDex:
    return MoveDex.from_mapping(_load("moves.json")["moves"])


@lru_cache(maxsize=1)
def learnset() -> Learnset:
    return Learnset.from_mapping(_load("learnsets.json")["learnsets"])


@lru_cache(maxsize=1)
def pokemon_name_map() -> NameMap:
    return NameMap.from_mapping(_load("name_map.json")["pokemon"])


@lru_cache(maxsize=1)
def nature_name_map() -> NameMap:
    return NameMap.from_mapping(_load("name_map_natures.json")["natures"])


@lru_cache(maxsize=1)
def ability_name_map() -> NameMap:
    return NameMap.from_mapping(_load("name_map_abilities.json")["abilities"])


@lru_cache(maxsize=1)
def move_name_map() -> NameMap:
    return NameMap.from_mapping(_load("name_map_moves.json")["moves"])


@lru_cache(maxsize=1)
def item_name_map() -> NameMap:
    return NameMap.from_mapping(_load("name_map_items.json")["items"])
