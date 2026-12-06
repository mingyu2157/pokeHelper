"""도구 한영 명칭 매핑을 생성한다 (Phase 2-3c).

실행:
    docker compose exec backend uv run python -m scripts.generate_name_map_items

포켓몬·특성 매핑과 같은 원칙이다 — 교차검증을 통과한 것만 확정하고, 하나라도 못 넘기면
**파일을 쓰지 않는다** (ADR-005 fail-closed).

★ 출처 두 곳, 역할이 다르다 ★

| 출처 | 역할 |
|---|---|
| op.gg 포켓몬 챔피언스 도구 목록 | **범위** (챔피언스에 있는 도구) + 한글명 **대조** |
| PokéAPI `/item/{slug}` | 한글명·영문명 **본값**. 영문명이 사용률 API 의 도구 id 가 된다 |

도구에는 종족값 같은 숫자가 없다 (JOURNAL 2026-11-09). 그래서 **서로 독립인 두 출처의
한글명이 정확히 같아야** 확정한다.

★ 메가스톤 "주인 이름으로 시작하는가" 검사는 넣었다가 뺐다 (2026-12-07) ★
공식 표기가 그 규칙을 따르지 않는다 — 후딘의 메가스톤은 "후디나이트"다. 폼이 있는
포켓몬(싸리용)은 우리 쪽 이름에 폼 표기가 붙어 접두가 맞지 않는다. 맞는 이름을
틀렸다고 하는 검사는 예외 목록만 키운다. 두 출처 일치가 기준이다.

두 출처가 다르면 사람이 고른다. 고른 결과는 `REVIEWED_KO` 에 **어느 쪽이 무엇이었는지까지**
고정한다. 출처가 나중에 고쳐지면 그 항목은 낡은 것이 되고, 생성기가 멈춰서 알린다.

★ op.gg 사용 조건 (ADR-009 범위 확장, 2026-12-07) ★
op.gg 고객센터: 크롤링을 금지하지 않지만 **출처 미표기 상업적 활용**과 **과도한 요청**은
제한될 수 있다. → 실행당 페이지 1회, 런타임 호출 없음, 비영리.
https://help.op.gg/hc/ko/articles/31091405109401
**갱신되는 문서이므로 이 스크립트를 돌릴 때 정책 페이지를 같이 확인한다.**
(자동 요청은 403 으로 막혀 있다 — 사람이 브라우저로 본다.)

수집이 아니라 **시드 생성**이다. 서비스 런타임은 이 사이트들을 호출하지 않는다.
"""

from __future__ import annotations

import json
import re
import sys
import urllib.error
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from scripts.generate_moves import fetch_text_retrying
from scripts.generate_name_map_extras import (
    TransientFetchError,
    check_uniqueness,
    fetch_cached,
    korean_name,
    load,
    to_id,
)

OPGG_ITEMS_URL: Final[str] = "https://op.gg/ko/pokemon-champions/items"
POKEAPI_ITEM: Final[str] = "https://pokeapi.co/api/v2/item/{slug}"

BACKEND_DIR: Final[Path] = Path(__file__).resolve().parent.parent
DATA_DIR: Final[Path] = BACKEND_DIR / "data"
ITEMS_PATH: Final[Path] = DATA_DIR / "items.json"
OUT_PATH: Final[Path] = DATA_DIR / "name_map_items.json"

ENGLISH: Final[str] = "en"

# 지닐 수 있는 도구만 매핑한다. op.gg 의 `miscellaneous` 는 조우 티켓·쿠폰 같은
# 게임 내 재화라 배틀 데이터에 나오지 않는다.
HELD_CATEGORIES: Final[frozenset[str]] = frozenset({"hold-items", "berries", "mega-stones"})

# op.gg 키가 PokéAPI 슬러그와 다른 도구. **사람이 확인한 것만** 넣는다.
# 키 → PokéAPI 슬러그. 쓰이지 않는 항목이 생기면 생성기가 멈춘다.
SLUG_BRIDGE: Final[dict[str, str]] = {
    # op.gg 는 포켓몬 이름(Staraptor)을 그대로 붙였고, PokéAPI·배틀 데이터는 "Staraptite" 다.
    # 한글명은 둘 다 "찌르호크나이트"로 같다 (2026-12-06 조사, 사용자 계획 승인 2026-12-07).
    "staraptorite": "staraptite",
    # 아래 넷은 2026-12-07 생성기 첫 실행에서 404 로 드러났다. 한글명은 op.gg 와 PokéAPI 가
    # 정확히 같다 — 다리는 "어디서 찾을지"만 정하고, 이름 대조는 그대로 통과해야 한다.
    # PokéAPI 는 대파의 옛 슬러그(Gen 1~7 영문명 Stick)를 유지한다. 영문명은 "Leek" 이다.
    "leek": "stick",
    # Mega Dimension 메가스톤. op.gg 는 포켓몬 이름 전체를 붙였고 PokéAPI 는 줄인 이름이다.
    "barbaraclite": "barbaracite",
    "scolipedite": "scolipite",
    "scraftite": "scraftinite",
}


@dataclass(frozen=True)
class Review:
    """두 출처가 다를 때 사람이 고른 결과. 무엇과 무엇 사이에서 골랐는지 같이 남긴다."""

    pokeapi: str
    opgg: str
    chosen: str
    reviewed_by: str


REVIEWED_KO: Final[dict[str, Review]] = {
    # PokéAPI 가 플라엣테의 메가스톤에 진화 전 이름(플라베베)을 붙였다. 주인은
    # 영원의 꽃 플라엣테이고, op.gg 와 게임 내 표기 모두 "플라엣테나이트"다.
    "floettite": Review(
        pokeapi="플라베베나이트",
        opgg="플라엣테나이트",
        chosen="플라엣테나이트",
        reviewed_by="사용자 (2026-12-06)",
    ),
}

# op.gg 페이지는 Next.js 스트리밍 페이로드에 도구 목록을 **이스케이프된 JSON** 으로 싣는다.
# 중첩 객체가 없는 평평한 객체만 집는다 (affectedPokemonKeys 는 배열이라 괜찮다).
_FLAT_OBJECT: Final[re.Pattern[str]] = re.compile(r'\{[^{}]*"key":"[^"]+"[^{}]*\}')


class ParseError(Exception):
    """op.gg 페이지 구조가 예상과 다르다. 조용히 넘어가지 않는다."""


@dataclass(frozen=True)
class OpggItem:
    key: str
    category: str
    name: str


@dataclass
class Outcome:
    confirmed: dict[str, dict[str, Any]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


def parse_opgg_items(html: str) -> dict[str, OpggItem]:
    """op.gg 도구 페이지 → 키별 도구. 지닐 수 있는 분류만 남긴다.

    같은 도구가 페이지에 여러 번 나온다 (탭·표). 내용이 다르면 어느 쪽이 맞는지
    알 수 없으니 실패한다.
    """
    text = html.replace('\\"', '"')
    found: dict[str, OpggItem] = {}
    for match in _FLAT_OBJECT.finditer(text):
        try:
            raw = json.loads(match.group(0))
        except json.JSONDecodeError as error:
            # 도구가 아닌 조각이면 건너뛴다. 도구 조각인데 못 읽었다면 그 도구가
            # 목록에서 조용히 빠진다 — 실패한다.
            fragment = match.group(0)
            if any(f'"category":"{c}"' in fragment for c in HELD_CATEGORIES):
                raise ParseError(f"도구 조각을 JSON 으로 읽지 못했다: {fragment[:120]}") from error
            continue
        category = raw.get("category")
        name = raw.get("name")
        if category not in HELD_CATEGORIES or not isinstance(name, str):
            continue
        item = OpggItem(
            key=str(raw["key"]),
            category=str(category),
            name=name.strip(),
        )
        previous = found.get(item.key)
        if previous is not None and previous != item:
            raise ParseError(f"{item.key}: 페이지 안에서 내용이 다르다 — {previous} / {item}")
        found[item.key] = item
    if not found:
        raise ParseError("지닐 수 있는 도구를 하나도 찾지 못했다. 페이지 구조가 바뀌었다")
    return found


def english_name(names: list[dict[str, Any]]) -> str | None:
    for entry in names:
        if entry["language"]["name"] == ENGLISH:
            value = str(entry["name"]).strip()
            return value or None
    return None


def decide_korean(key: str, pokeapi_ko: str, opgg_ko: str) -> tuple[str | None, list[str], str]:
    """두 출처의 한글명으로 확정값을 정한다.

    반환: (확정 한글명 또는 None, verified 표지, 실패 사유).
    """
    if pokeapi_ko == opgg_ko:
        return pokeapi_ko, ["opgg_name"], ""
    review = REVIEWED_KO.get(key)
    if review is None:
        return (
            None,
            [],
            f"한글명 불일치 — PokéAPI {pokeapi_ko!r} / op.gg {opgg_ko!r}. "
            "사람이 골라 REVIEWED_KO 에 넣는다",
        )
    if (review.pokeapi, review.opgg) != (pokeapi_ko, opgg_ko):
        return (
            None,
            [],
            f"검수 기록이 낡았다 — 기록 PokéAPI {review.pokeapi!r}/op.gg {review.opgg!r}, "
            f"지금 PokéAPI {pokeapi_ko!r}/op.gg {opgg_ko!r}. 다시 검수한다",
        )
    return review.chosen, ["human_review"], ""


def build(opgg: dict[str, OpggItem]) -> Outcome:
    outcome = Outcome()
    used_bridges: set[str] = set()
    used_reviews: set[str] = set()

    for key, item in sorted(opgg.items()):
        slug = SLUG_BRIDGE.get(key, key)
        if key in SLUG_BRIDGE:
            used_bridges.add(key)
        try:
            payload = fetch_cached(POKEAPI_ITEM.format(slug=slug))
        except urllib.error.HTTPError as error:
            outcome.errors.append(
                f"{key}: PokéAPI 에 없다 (HTTP {error.code}, slug={slug}). "
                "키가 다르면 확인 후 SLUG_BRIDGE 에 넣는다"
            )
            continue
        except TransientFetchError as error:
            outcome.errors.append(f"{key}: 조회 실패 — {error}")
            continue

        pokeapi_ko = korean_name(payload["names"])
        english = english_name(payload["names"])
        if pokeapi_ko is None or english is None:
            outcome.errors.append(f"{key}: PokéAPI 에 한국어명 또는 영어명이 없다")
            continue

        korean, verified, reason = decide_korean(key, pokeapi_ko, item.name)
        if korean is None:
            outcome.errors.append(f"{key}: {reason}")
            continue
        # 검수 기록이 "실제로 쓰였을 때"만 센다. 출처가 고쳐져 두 출처가 일치하게 되면
        # 기록은 할 일이 없어진 것이고, 아래에서 낡은 항목으로 알린다.
        if "human_review" in verified:
            used_reviews.add(key)

        item_id = to_id(english)
        if item_id in outcome.confirmed:
            outcome.errors.append(f"{key}: id {item_id!r} 가 이미 다른 도구에 쓰였다")
            continue
        outcome.confirmed[item_id] = {
            "ko": korean,
            "en": english,
            "pokeapi_slug": slug,
            "opgg_key": key,
            "category": item.category,
            "verified": verified,
        }

    for key in sorted(set(SLUG_BRIDGE) - used_bridges):
        outcome.errors.append(f"SLUG_BRIDGE 의 {key!r} 가 op.gg 목록에 없다. 낡은 항목이면 지운다")
    for key in sorted(set(REVIEWED_KO) - used_reviews):
        outcome.errors.append(f"REVIEWED_KO 의 {key!r} 가 쓰이지 않았다. 출처가 고쳐졌으면 지운다")
    return outcome


def check_effect_items_covered(
    confirmed: dict[str, dict[str, Any]], effect_items: dict[str, Any]
) -> list[str]:
    """효과 시드(`items.json`)의 도구는 전부 이름이 있어야 한다. 영문명도 같아야 한다."""
    errors: list[str] = []
    for item_id, record in sorted(effect_items.items()):
        entry = confirmed.get(item_id)
        if entry is None:
            errors.append(f"효과 시드의 {item_id!r} 가 도구 목록에 없다")
        elif entry["en"] != record["name_en"]:
            errors.append(
                f"{item_id}: 영문명이 다르다 — "
                f"items.json {record['name_en']!r} / PokéAPI {entry['en']!r}"
            )
    return errors


def write(confirmed: dict[str, dict[str, Any]]) -> None:
    payload = {
        "_meta": {
            "sources": {
                "names": "https://pokeapi.co/api/v2/item/",
                "scope_and_cross_check": OPGG_ITEMS_URL,
            },
            "generated_by": "backend/scripts/generate_name_map_items.py",
            "key": (
                "showdown 식 도구 id (PokéAPI 영문명에서 영숫자만 남긴 소문자). "
                "사용률 API 의 도구 id 와 같다."
            ),
            "note": (
                "도구 한영 매핑. PokéAPI 와 op.gg 의 한글명이 정확히 같거나(opgg_name), "
                "사람이 고른 것(human_review)만 들어 있다. "
                "퍼지 매칭 금지 — 정확 일치 조회만 한다 (ADR-005)."
            ),
            "count": len(confirmed),
        },
        "items": dict(sorted(confirmed.items())),
    }
    with OUT_PATH.open("w", encoding="utf-8", newline="\n") as file:
        json.dump(payload, file, ensure_ascii=False, indent=2)
        file.write("\n")


def main() -> None:
    print(f"op.gg 도구 목록 수집: {OPGG_ITEMS_URL}")
    opgg = parse_opgg_items(fetch_text_retrying(OPGG_ITEMS_URL))
    print(f"  지닐 수 있는 도구 {len(opgg)}개")

    print("PokéAPI 대조...")
    outcome = build(opgg)
    errors = outcome.errors
    errors += check_uniqueness("도구", outcome.confirmed)
    errors += check_effect_items_covered(outcome.confirmed, load(ITEMS_PATH)["items"])

    if errors:
        print(f"\n검증 실패 {len(errors)}건 — 파일을 쓰지 않는다.", file=sys.stderr)
        for line in errors[:40]:
            print(f"  {line}", file=sys.stderr)
        raise SystemExit(1)

    write(outcome.confirmed)
    reviewed = sum(1 for e in outcome.confirmed.values() if "human_review" in e["verified"])
    print(f"\n검증 통과. 도구 {len(outcome.confirmed)} (사람 검수 {reviewed})")
    print(f"  {OUT_PATH}")


if __name__ == "__main__":
    main()
