"""특성·성격 매핑 생성기의 PokéAPI 슬러그 정규화.

슬러그가 틀리면 PokéAPI 가 404 를 돌려주고 생성기가 파일을 쓰지 않는다(fail-closed).
그래서 틀린 슬러그가 **틀린 매핑**이 되지는 않지만, 새 시즌 데이터를 반영하지 못하게
막는다. 2026-12-05 "Dragon's Maw" 가 `dragon-s-maw` 로 바뀌어 막힌 것이 이 테스트의 출발점이다.
"""

import pytest

from scripts.generate_name_map_extras import to_slug


class TestToSlugPartitions:
    """동등 분할 — 특성 영문명을 구두점 종류별 클래스로 나눠 클래스마다 대표값 하나를 본다."""

    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            # 공백만 있는 이름
            ("Water Veil", "water-veil"),
            # 공백 없는 한 단어
            ("Download", "download"),
            # 곧은 아포스트로피 — 삭제한다 (하이픈이 아니다)
            ("Dragon's Maw", "dragons-maw"),
            # 둥근 아포스트로피 — 곧은 것과 같은 클래스로 취급한다
            ("Dragon’s Maw", "dragons-maw"),
            # 하이픈이 이미 있는 이름
            ("Soul-Heart", "soul-heart"),
        ],
    )
    def test_slug(self, name: str, expected: str) -> None:
        assert to_slug(name) == expected
