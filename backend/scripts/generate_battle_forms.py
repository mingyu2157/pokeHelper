"""배틀 폼(메가진화·블레이드폼)과 기본 폼의 관계, 메가스톤 연결표를 생성한다 (ADR-031).

실행:
    docker compose exec backend uv run python -m scripts.generate_battle_forms

`pokemon.json` 을 먼저 만든다 (`generate_pokemon`). 이 파일 다음에 `generate_learnsets` 를 돌린다 —
배틀 폼의 learnset 은 여기서 정한 기본 폼에서 물려받는다.

★ 왜 championsbattledata 가 아니라 Showdown 인가 ★

championsbattledata 의 `summary.forms` 는 같은 종의 형제 폼을 엔트리마다 똑같이 싣는다.
라이츄와 알로라 라이츄의 목록이 같아서, 거기서 기본 폼을 추론하면 "알로라 라이츄 -> 메가라이츄X"
같은 틀린 사실이 생긴다 (실제로 한 번 그렇게 만들었다, JOURNAL 2026-12-10).
Showdown 은 메가스톤마다 `megaStone: {기본 폼: 메가 폼}` 을 짝으로 적는다.

| 무엇 | 출처 필드 |
|---|---|
| 메가진화: 어느 기본 폼이 어느 돌로 무엇이 되는가 | `items.js` 의 `megaStone` |
| 그 밖의 배틀 폼(블레이드폼): 어느 기본 폼에서 되는가 | `pokedex.json` 의 `battleOnly` |

ADR-009 가 Showdown 을 막은 이유는 기술 *수치*가 챔피언스와 다르기 때문이다. 이건 신원
정보라 그 이유가 해당하지 않는다. 그래도 **종족값·타입·특성을 우리 시드와 대조**해서
id 가 우연히 같은 다른 폼을 잇지 않게 한다.

★ 조인은 id 정확 일치뿐이다 (CLAUDE.md 8-4) ★

예외는 `SHOWDOWN_FORM_ALIASES` 하나다. championsbattledata 가 싸리용 세 모습의 메가를
하나(`megatatsugiri`)로 묶었고 Showdown 은 셋으로 나눈다. 별칭은 사람이 지정하고, 대조를
통과할 때만 잇는다.

연결하지 못한 쌍은 `unresolved` 에 남긴다. 도메인은 그 쌍을 조회하면 예외를 낸다.

요청은 2회(1초 간격)다. 런타임에 호출하지 않는다.
"""

from __future__ import annotations

import json
import re
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Final

SHOWDOWN_ITEMS: Final[str] = "https://play.pokemonshowdown.com/data/items.js"
SHOWDOWN_POKEDEX: Final[str] = "https://play.pokemonshowdown.com/data/pokedex.json"
USER_AGENT: Final[str] = "pokehelper-dev/0.1 (battle form generator)"
REQUEST_DELAY_SECONDS: Final[float] = 1.0  # CLAUDE.md 8-6

DATA_DIR: Final[Path] = Path(__file__).resolve().parent.parent / "data"
POKEMON_PATH: Final[Path] = DATA_DIR / "pokemon.json"
OUTPUT_PATH: Final[Path] = DATA_DIR / "battle_forms.json"

MEGA_PREFIX: Final[str] = "Mega"

# Showdown 폼 id -> 우리 폼 id. 사람이 지정하고, 종족값·타입·특성 대조를 통과해야 잇는다.
SHOWDOWN_FORM_ALIASES: Final[dict[str, str]] = {
    # championsbattledata 는 세 모습의 메가를 'Mega Tatsugiri' 하나로 싣는다 (2026-12-10).
    "tatsugiricurlymega": "megatatsugiri",
    "tatsugiridroopymega": "megatatsugiri",
    "tatsugiristretchymega": "megatatsugiri",
}

SHOWDOWN_STAT_KEYS: Final[dict[str, str]] = {
    "hp": "hp",
    "atk": "attack",
    "def": "defense",
    "spa": "sp_attack",
    "spd": "sp_defense",
    "spe": "speed",
}

# items.js 는 JSON 이 아니라 JS 객체 리터럴이다. 도구 하나는 `id:{name:"...", ...}` 이고
# 안에 한 단계 중첩 객체(fling:{...}, megaStone:{...})가 있다. 파싱 누락은 개수로 검증한다.
_ITEM: Final[re.Pattern[str]] = re.compile(
    r'(?:^|[{,])([a-z0-9]+):\{name:"[^"]*",((?:[^{}]|\{[^{}]*\})*)\}'
)
_MEGA_STONE: Final[re.Pattern[str]] = re.compile(r"megaStone:\{([^{}]*)\}")
_PAIR: Final[re.Pattern[str]] = re.compile(r'"?([^":,{}]+)"?:"([^"]+)"')


def to_id(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def fetch_text(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response:
        return str(response.read().decode("utf-8"))


def parse_mega_stones(items_js: str) -> dict[str, dict[str, str]]:
    """stone id -> {기본 폼 id: 메가 폼 id}. 정의 개수와 파싱 개수가 다르면 실패시킨다."""
    stones: dict[str, dict[str, str]] = {}
    for match in _ITEM.finditer(items_js):
        found = _MEGA_STONE.search(match.group(2))
        if found:
            pairs = _PAIR.findall(found.group(1))
            stones[match.group(1)] = {to_id(base): to_id(form) for base, form in pairs}
    expected = items_js.count("megaStone:")
    if len(stones) != expected:
        raise SystemExit(
            f"megaStone 정의 {expected}개 중 {len(stones)}개만 파싱했다 — 형식이 변했다"
        )
    return stones


def identity_problems(ours: dict[str, Any], theirs: dict[str, Any]) -> list[str]:
    """종족값·타입·특성이 같은가. 다르면 id 가 같아도 다른 폼이다."""
    problems: list[str] = []
    their_stats = {SHOWDOWN_STAT_KEYS[k]: int(v) for k, v in theirs["baseStats"].items()}
    if their_stats != ours["base_stats"]:
        problems.append(f"종족값 우리 {ours['base_stats']} / Showdown {their_stats}")
    their_types = [str(t).lower() for t in theirs["types"]]
    if their_types != ours["types"]:
        problems.append(f"타입 우리 {ours['types']} / Showdown {their_types}")
    their_abilities = sorted(str(a) for a in theirs["abilities"].values())
    if their_abilities != sorted(ours["abilities"]):
        problems.append(f"특성 우리 {ours['abilities']} / Showdown {their_abilities}")
    return problems


def build(
    ours: dict[str, dict[str, Any]],
    stones: dict[str, dict[str, str]],
    dex: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], list[str]]:
    battle = {k for k, v in ours.items() if v.get("battle_only")}
    selectable = set(ours) - battle

    links: dict[str, dict[str, str]] = {}
    unresolved: dict[str, dict[str, Any]] = {}
    bases: dict[str, set[str]] = {form: set() for form in battle}
    kinds: dict[str, str] = {}
    errors: list[str] = []

    # 1) 메가진화 — items.js 의 megaStone 짝
    for stone, pairs in sorted(stones.items()):
        for base, showdown_form in sorted(pairs.items()):
            if base not in selectable:
                continue  # 우리 로스터에 없는 기본 폼
            target = showdown_form if showdown_form in battle else None
            alias = SHOWDOWN_FORM_ALIASES.get(showdown_form)
            if target is None and alias in battle:
                target = alias
            if target is None:
                unresolved[f"{base}|{stone}"] = {
                    "base": base,
                    "stone": stone,
                    "showdown_form": showdown_form,
                    "reason": (
                        "Showdown 의 메가 폼이 우리 시드에 없다 (같은 id 도, 지정한 별칭도 없다)"
                    ),
                }
                continue
            theirs = dex.get(showdown_form)
            problems = (
                identity_problems(ours[target], theirs)
                if theirs
                else ["Showdown pokedex 에 항목이 없다"]
            )
            if problems:
                if target == showdown_form:
                    errors.append(f"{target}: id 는 같은데 다른 폼이다 — {problems}")
                else:
                    unresolved[f"{base}|{stone}"] = {
                        "base": base,
                        "stone": stone,
                        "showdown_form": showdown_form,
                        "reason": f"별칭 {target!r} 대조 실패: {problems}",
                    }
                continue
            links.setdefault(stone, {})[base] = target
            bases[target].add(base)
            kinds[target] = "mega"

    # 2) 그 밖의 배틀 폼 — pokedex.json 의 battleOnly
    for form in sorted(battle):
        if str(ours[form]["form_kind"]).startswith(MEGA_PREFIX):
            continue
        theirs = dex.get(form)
        if theirs is None or not theirs.get("battleOnly"):
            errors.append(f"{form}: Showdown pokedex 에 battleOnly 가 없다")
            continue
        problems = identity_problems(ours[form], theirs)
        if problems:
            errors.append(f"{form}: {problems}")
            continue
        raw = theirs["battleOnly"]
        found = {to_id(str(name)) for name in (raw if isinstance(raw, list) else [raw])}
        bases[form] |= found & selectable
        kinds[form] = "form_change"

    for form, found in sorted(bases.items()):
        if not found:
            errors.append(f"{form}: 어느 기본 폼에서 되는지 찾지 못했다")

    payload = {
        "forms": {
            form: {"bases": sorted(found), "kind": kinds.get(form)}
            for form, found in sorted(bases.items())
        },
        "mega_stones": {stone: dict(sorted(by.items())) for stone, by in sorted(links.items())},
        "unresolved": dict(sorted(unresolved.items())),
    }
    return payload, errors


def main() -> None:
    ours = json.loads(POKEMON_PATH.read_text(encoding="utf-8"))["pokemon"]
    print(f"수집: {SHOWDOWN_ITEMS}")
    stones = parse_mega_stones(fetch_text(SHOWDOWN_ITEMS))
    time.sleep(REQUEST_DELAY_SECONDS)
    print(f"수집: {SHOWDOWN_POKEDEX}")
    dex = json.loads(fetch_text(SHOWDOWN_POKEDEX))

    payload, errors = build(ours, stones, dex)
    if errors:
        print(f"\n검증 실패 {len(errors)}건 — 파일을 쓰지 않는다.", file=sys.stderr)
        for line in errors:
            print(f"  {line}", file=sys.stderr)
        raise SystemExit(1)

    pairs = sum(len(by) for by in payload["mega_stones"].values())
    output = {
        "_meta": {
            "source": [SHOWDOWN_ITEMS, SHOWDOWN_POKEDEX],
            "generated_by": "backend/scripts/generate_battle_forms.py",
            "keys": {
                "forms": "배틀 폼 id -> 기본 폼 id 목록",
                "mega_stones": "메가스톤 id -> {기본 폼 id: 메가 폼 id}",
                "unresolved": "'기본 폼|메가스톤' -> 연결을 보류한 사유",
            },
            "note": (
                "id 정확 일치로만 조인하고 종족값·타입·특성을 대조했다 (CLAUDE.md 8-4). "
                "championsbattledata 는 기본 폼 관계를 구분하지 않아 Showdown 을 쓴다 (ADR-031). "
                "unresolved 쌍을 조회하면 도메인이 예외를 낸다 — '메가진화 안 함'으로 계산하면 "
                "조용히 틀린다."
            ),
            "forms": len(payload["forms"]),
            "stones": len(payload["mega_stones"]),
            "pairs": pairs,
            "unresolved": len(payload["unresolved"]),
        },
        **payload,
    }
    with OUTPUT_PATH.open("w", encoding="utf-8", newline="\n") as file:
        json.dump(output, file, ensure_ascii=False, indent=2)
        file.write("\n")

    meta = output["_meta"]
    print(
        f"\n배틀 폼 {meta['forms']} / 메가스톤 {meta['stones']} / 연결 {meta['pairs']}쌍"
        f" / 보류 {meta['unresolved']}쌍"
    )
    for key, entry in payload["unresolved"].items():
        print(f"  보류 {key}: {entry['reason']}")


if __name__ == "__main__":
    main()
