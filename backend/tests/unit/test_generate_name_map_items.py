"""도구 매핑 생성기의 순수 부분 — op.gg 파싱과 한글명 확정 규칙.

네트워크를 부르지 않는다. op.gg 페이지 모양은 실제 페이지(2026-12-06)에서 본 구조를
줄여 옮긴 조각이다: Next.js 스트리밍 페이로드 안에 **따옴표가 이스케이프된 JSON** 으로
도구가 실려 있고, 객체마다 필드 순서가 다르다.
"""

import pytest

from scripts.generate_name_map_items import (
    REVIEWED_KO,
    ParseError,
    decide_korean,
    parse_opgg_items,
)


def _escaped(*objects: str) -> str:
    """페이지에 실린 모양 — JS 문자열 안의 JSON 이라 `"` 가 `\\"` 로 나온다."""
    body = ",".join(objects).replace('"', '\\"')
    return f'<script>self.__next_f.push([1,"[{body}]"])</script>'


LIFE_ORB = '{"id":270,"category":"hold-items","key":"life-orb","name":"생명의구슬","vp":1000}'
# id 가 없고 필드 순서가 다른 객체 — 실제 페이지에 섞여 있다.
GARCHOMPITE_Z = (
    '{"category":"mega-stones","key":"garchompite-z","name":"한카리아스나이트Z",'
    '"affectedPokemonKeys":["mega-garchomp-z"]}'
)
TICKET = '{"category":"miscellaneous","key":"training-ticket","name":"훈련 티켓"}'


class TestParse:
    """동등 분할 — 페이지 조각을 (지닐 수 있는 도구 / 그 밖의 분류 / 같은 도구의 반복 /
    모순된 반복 / 도구 없음) 클래스로 나눠 클래스마다 하나씩 본다."""

    def test_reads_held_items_with_any_field_order(self):
        items = parse_opgg_items(_escaped(LIFE_ORB, GARCHOMPITE_Z))
        assert items["life-orb"].name == "생명의구슬"
        assert items["garchompite-z"].category == "mega-stones"

    def test_skips_non_held_categories(self):
        """조우 티켓 같은 재화는 배틀 데이터에 나오지 않는다."""
        items = parse_opgg_items(_escaped(LIFE_ORB, TICKET))
        assert set(items) == {"life-orb"}

    def test_identical_repeats_are_merged(self):
        """페이지는 같은 도구를 표와 데이터에 여러 번 싣는다."""
        assert set(parse_opgg_items(_escaped(LIFE_ORB, LIFE_ORB))) == {"life-orb"}

    def test_contradicting_repeats_fail(self):
        """부정 테스트 — 같은 키에 다른 이름이면 어느 쪽이 맞는지 모른다. 고르지 않는다."""
        other = LIFE_ORB.replace("생명의구슬", "생명의 구슬")
        with pytest.raises(ParseError):
            parse_opgg_items(_escaped(LIFE_ORB, other))

    def test_page_without_items_fails(self):
        """페이지 구조가 바뀌면 '도구 0개'를 정상으로 받아들이지 않는다."""
        with pytest.raises(ParseError):
            parse_opgg_items("<html>점검 중</html>")


class TestDecideKorean:
    """결정 테이블 — (두 출처 일치 여부) × (검수 기록 유무·일치 여부) 조합별 확정 결과."""

    def test_agreement_confirms(self):
        assert decide_korean("life-orb", "생명의구슬", "생명의구슬") == (
            "생명의구슬",
            ["opgg_name"],
            "",
        )

    def test_disagreement_without_review_is_rejected(self):
        korean, verified, reason = decide_korean("life-orb", "생명의구슬", "생명의 구슬")
        assert korean is None
        assert verified == []
        assert "불일치" in reason

    def test_disagreement_with_matching_review_takes_the_human_choice(self):
        review = REVIEWED_KO["floettite"]
        korean, verified, _ = decide_korean("floettite", review.pokeapi, review.opgg)
        assert korean == "플라엣테나이트"
        assert verified == ["human_review"]

    def test_review_goes_stale_when_a_source_changes(self):
        """출처가 고쳐지면 기록은 낡은 것이다. 옛 선택을 계속 적용하지 않고 멈춘다."""
        review = REVIEWED_KO["floettite"]
        korean, _, reason = decide_korean("floettite", "플라엣테나이트A", review.opgg)
        assert korean is None
        assert "낡았다" in reason
