"use client";

import Link from "next/link";
import { useState } from "react";

import type { PokemonChoice } from "@/lib/api/builder";

/**
 * 포켓몬 찾기 — 메타 순위에 없는 포켓몬도 고른다 (2026-12-12 사용자 결정).
 *
 * 한글명에 입력한 글자가 들어 있는 포켓몬만 화면에서 걸러 보여주는 필터다. 영문 ↔ 한글
 * 명칭 매핑(CLAUDE.md 8-4)이 아니다 — 고른 결과는 언제나 목록에 있던 id 그대로다.
 */

const RESULT_LIMIT = 24;

export function PokemonSearch({
  choices,
  hrefPrefix,
  onPick,
  placeholder = "포켓몬 이름으로 찾기",
}: {
  choices: PokemonChoice[];
  /**
   * 주면 결과가 `${hrefPrefix}${id}` 링크가 된다. 서버 컴포넌트에서도 넘길 수 있게 함수가
   * 아니라 문자열이다 (함수는 서버 → 클라이언트 경계를 넘지 못한다).
   */
  hrefPrefix?: string;
  /** 주면 결과가 버튼이 된다. */
  onPick?: (choice: PokemonChoice) => void;
  placeholder?: string;
}) {
  const [query, setQuery] = useState("");
  const needle = query.replace(/\s+/g, "");
  const matches =
    needle === ""
      ? []
      : choices.filter((choice) => choice.name_ko?.replace(/\s+/g, "").includes(needle));
  const shown = matches.slice(0, RESULT_LIMIT);

  return (
    <div className="space-y-2">
      <input
        type="search"
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        placeholder={placeholder}
        className="block w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-sky-500 focus:outline-none"
      />
      {needle !== "" &&
        (shown.length === 0 ? (
          <p className="text-xs text-slate-500">일치하는 포켓몬이 없습니다.</p>
        ) : (
          <ul className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            {shown.map((choice) => (
              <li key={choice.pokemon_id}>
                {hrefPrefix !== undefined ? (
                  <Link
                    href={`${hrefPrefix}${encodeURIComponent(choice.pokemon_id)}`}
                    className="block rounded border border-slate-800 px-3 py-2 text-sm hover:border-slate-500 hover:bg-slate-900"
                  >
                    {choice.name_ko}
                  </Link>
                ) : (
                  <button
                    type="button"
                    className="block w-full rounded border border-slate-800 px-3 py-2 text-left text-sm hover:border-slate-500 hover:bg-slate-900"
                    onClick={() => {
                      onPick?.(choice);
                      setQuery("");
                    }}
                  >
                    {choice.name_ko}
                  </button>
                )}
              </li>
            ))}
          </ul>
        ))}
      {matches.length > RESULT_LIMIT && (
        <p className="text-xs text-slate-500">
          {matches.length}종 중 {RESULT_LIMIT}종만 보여줍니다. 이름을 더 입력하세요.
        </p>
      )}
    </div>
  );
}
