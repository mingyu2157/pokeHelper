"use client";

import { useState } from "react";

import {
  BuilderUnavailableError,
  fetchBuildDefaultInBrowser,
  fetchPokemonChoicesInBrowser,
  type BuildDefault,
  type BuildIn,
  type PokemonChoice,
} from "@/lib/api/builder";

import type { PartyMember } from "./party";
import { PokemonSearch } from "./pokemon-search";
import { SampleEditor, buildProblems, memberSummary } from "./sample-editor";

/**
 * 파티에 넣고 싶은 포켓몬을 직접 고르고 샘플을 짜서 넣는다 (2026-12-12 사용자 결정).
 *
 * 추천 동료와 나란히 둔다 — 사용자는 우리가 추천한 포켓몬과 자기가 넣고 싶은 포켓몬 중에서
 * 고른다. 파티가 6마리가 될 때까지만 보인다 (호출자가 정한다).
 */

type ChoicesState =
  | { kind: "closed" }
  | { kind: "loading" }
  | { kind: "ok"; choices: PokemonChoice[] }
  | { kind: "error"; message: string };

type DraftState =
  | { kind: "none" }
  | { kind: "loading"; name: string | null }
  | { kind: "ok"; defaults: BuildDefault; build: BuildIn }
  | { kind: "error"; message: string };

export function DirectAdd({
  has,
  onAdd,
}: {
  has: (pokemonId: string) => boolean;
  onAdd: (member: PartyMember) => void;
}) {
  const [choices, setChoices] = useState<ChoicesState>({ kind: "closed" });
  const [draft, setDraft] = useState<DraftState>({ kind: "none" });

  async function open() {
    setChoices({ kind: "loading" });
    try {
      setChoices({ kind: "ok", choices: await fetchPokemonChoicesInBrowser() });
    } catch (error) {
      setChoices({
        kind: "error",
        message: error instanceof Error ? `목록을 못 불러왔습니다: ${error.message}` : "오류",
      });
    }
  }

  async function pick(choice: PokemonChoice) {
    setDraft({ kind: "loading", name: choice.name_ko });
    try {
      const defaults = await fetchBuildDefaultInBrowser(choice.pokemon_id);
      setDraft({ kind: "ok", defaults, build: defaults.build });
    } catch (error) {
      setDraft({
        kind: "error",
        message:
          error instanceof BuilderUnavailableError
            ? "이 포켓몬은 고를 수 없습니다."
            : error instanceof Error
              ? `기본값을 못 불러왔습니다: ${error.message}`
              : "오류",
      });
    }
  }

  if (choices.kind === "closed") {
    return (
      <button
        type="button"
        className="rounded border border-violet-700 px-3 py-2 text-sm text-violet-200 hover:bg-violet-950"
        onClick={open}
      >
        넣고 싶은 포켓몬 직접 고르기
      </button>
    );
  }
  if (choices.kind === "loading") return <p className="text-sm text-slate-400">불러오는 중…</p>;
  if (choices.kind === "error") return <p className="text-sm text-rose-400">{choices.message}</p>;

  return (
    <div className="space-y-3">
      {draft.kind !== "ok" && (
        <PokemonSearch choices={choices.choices} onPick={pick} placeholder="넣을 포켓몬 찾기" />
      )}
      {draft.kind === "loading" && (
        <p className="text-sm text-slate-400">{draft.name ?? "포켓몬"} 기본값을 불러오는 중…</p>
      )}
      {draft.kind === "error" && <p className="text-sm text-rose-400">{draft.message}</p>}
      {draft.kind === "ok" && (
        <Draft
          defaults={draft.defaults}
          build={draft.build}
          replacing={has(draft.build.pokemon_id)}
          onChange={(patch) =>
            setDraft((current) =>
              current.kind === "ok"
                ? { ...current, build: { ...current.build, ...patch } }
                : current,
            )
          }
          onCancel={() => setDraft({ kind: "none" })}
          onAdd={() => {
            onAdd({
              build: draft.build,
              name: draft.defaults.name_ko,
              summary: memberSummary(draft.build, draft.defaults),
            });
            setDraft({ kind: "none" });
          }}
        />
      )}
    </div>
  );
}

function Draft({
  defaults,
  build,
  replacing,
  onChange,
  onCancel,
  onAdd,
}: {
  defaults: BuildDefault;
  build: BuildIn;
  replacing: boolean;
  onChange: (patch: Partial<BuildIn>) => void;
  onCancel: () => void;
  onAdd: () => void;
}) {
  const problems = buildProblems(build);
  return (
    <div className="space-y-4 rounded-lg border border-slate-800 bg-slate-950/40 p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="font-semibold text-slate-100">
          {defaults.name_ko ?? <span className="text-amber-400">이름 미매핑</span>}
          <span className="ml-2 text-xs font-normal text-slate-500">
            {defaults.has_meta ? "메타 1위 조합에서 시작" : "메타 순위에 없음"}
          </span>
        </p>
        <button
          type="button"
          className="text-xs text-slate-500 hover:text-slate-300"
          onClick={onCancel}
        >
          다른 포켓몬 고르기
        </button>
      </div>
      {defaults.assumptions.length > 0 && (
        <ul className="space-y-0.5 text-xs text-amber-300">
          {defaults.assumptions.map((sentence) => (
            <li key={sentence}>{sentence}</li>
          ))}
        </ul>
      )}
      <SampleEditor build={build} defaults={defaults} onChange={onChange} />
      {problems.length > 0 && (
        <ul className="space-y-0.5 text-sm text-rose-400">
          {problems.map((problem) => (
            <li key={problem}>{problem}</li>
          ))}
        </ul>
      )}
      <button
        type="button"
        className="rounded bg-violet-700 px-4 py-2 text-sm font-semibold text-white hover:bg-violet-600 disabled:opacity-40"
        disabled={problems.length > 0}
        onClick={onAdd}
      >
        {replacing ? "파티의 같은 포켓몬을 이 샘플로 바꾸기" : "파티에 넣기"}
      </button>
    </div>
  );
}
