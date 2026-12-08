"""도구 한영 매핑 테스트 (Phase 2-3c).

포켓몬·성격·특성과 같은 커버리지 게이트다 — 효과 시드의 도구가 하나라도 이름이 없으면
빌드를 깬다. 검증 재료는 **서로 독립인 두 출처의 한글명 일치**다 (PokéAPI ↔ op.gg).
도구에는 종족값 같은 숫자가 없다 (JOURNAL 2026-11-09).
"""

import json
import re
from pathlib import Path

import pytest

from app.domain.exceptions import NameNotMapped
from app.domain.names import NameMap

BACKEND_DIR = Path(__file__).resolve().parents[3]
ITEMS_MAP_PATH = BACKEND_DIR / "data" / "name_map_items.json"
ITEMS_PATH = BACKEND_DIR / "data" / "items.json"

#: 사람이 고른 항목. 생성기의 `REVIEWED_KO` 와 같아야 한다 — 여기 없는 human_review 는
#: 누가 데이터 파일을 손으로 고쳤다는 뜻이다.
REVIEWED = {"floettite": "플라엣테나이트"}

#: 메가스톤 X·Y·Z 접미. 공식 표기에 들어가는 유일한 알파벳이다.
MEGA_SUFFIX = re.compile(r"나이트[XYZ]$")


def _read(path: Path):
    with path.open(encoding="utf-8") as file:
        return json.load(file)


@pytest.fixture(scope="module")
def raw():
    return _read(ITEMS_MAP_PATH)


@pytest.fixture(scope="module")
def names(raw):
    return NameMap.from_mapping(raw["items"])


class TestCoverage:
    """★ 효과 시드의 도구가 이름 없이 남으면 빌드를 깬다."""

    def test_every_effect_item_is_named(self, names):
        effect_items = _read(ITEMS_PATH)["items"]
        unmapped = sorted(i for i in effect_items if not names.has(i))
        assert not unmapped, f"한글명이 없는 도구: {unmapped}"

    def test_effect_items_agree_on_english_name(self, raw):
        """id 가 같은데 영문명이 다르면 다른 도구를 같은 id 로 묶은 것이다."""
        effect_items = _read(ITEMS_PATH)["items"]
        for item_id, record in effect_items.items():
            assert raw["items"][item_id]["en"] == record["name_en"], item_id

    def test_count_matches_meta(self, raw):
        assert raw["_meta"]["count"] == len(raw["items"])


class TestEvidence:
    """근거를 데이터가 말해야 한다. 확정 경로는 두 출처 일치, 또는 사람 검수뿐이다."""

    def test_every_entry_has_a_known_verification(self, raw):
        for item_id, record in raw["items"].items():
            assert record["verified"] in (["opgg_name"], ["human_review"]), item_id

    def test_human_review_is_exactly_the_reviewed_list(self, raw):
        """부정 테스트 — 검수 기록 없이 들어온 human_review 를 잡는다."""
        reviewed = {
            item_id: record["ko"]
            for item_id, record in raw["items"].items()
            if record["verified"] == ["human_review"]
        }
        assert reviewed == REVIEWED

    def test_id_is_the_english_name_reduced(self, raw):
        """id 는 PokéAPI 영문명에서 영숫자만 남긴 것이다. 사용률 API 의 도구 id 와 같은 규칙이다."""
        for item_id, record in raw["items"].items():
            assert re.sub(r"[^a-z0-9]", "", record["en"].lower()) == item_id, item_id


class TestKoreanNames:
    def test_names_are_korean(self, raw):
        for item_id, record in raw["items"].items():
            korean = record["ko"]
            assert korean.strip() == korean, item_id
            assert any("가" <= ch <= "힣" for ch in korean), f"{item_id}: {korean!r}"

    def test_alphabet_only_as_mega_suffix(self, raw):
        """영문이 새어 들어오면 fail-closed 가 뚫린 것이다. 메가스톤 X·Y·Z 만 예외다."""
        suspicious = {
            item_id: record["ko"]
            for item_id, record in raw["items"].items()
            if any(ch.isascii() and ch.isalpha() for ch in record["ko"])
            and not (record["category"] == "mega-stones" and MEGA_SUFFIX.search(record["ko"]))
        }
        assert not suspicious, f"알파벳이 섞인 한글명: {suspicious}"

    def test_round_trip(self, names):
        for item_id in names.ids():
            assert names.id_of(names.ko(item_id)) == item_id

    def test_unknown_item_fails_closed(self, names):
        with pytest.raises(NameNotMapped):
            names.ko("mysteryorb")
