"use client";

import { useState } from "react";

import { Attributions } from "@/components/attribution";
import {
  BuildRejectedError,
  postCandidates,
  type BuildIn,
  type Candidate,
  type Candidates,
  type Priority,
} from "@/lib/api/builder";

import type { GoalDraft } from "./goals";

/**
 * 목표 → 내 샘플 후보 (ADR-029 B-2, ADR-032).
 *
 * 목표는 위협 목록의 기본 줄에서 고른다. 후보·근거·판정은 전부 백엔드 엔진이 만든 값을
 * 그대로 띄운다 (CLAUDE.md 1-1). 이 화면은 숫자를 만들지 않는다.
 */

// 표시 보조용. 백엔드 스키마의 상한(MAX_GOALS, MAX_GOAL_HITS)과 같다 — 넘기면 백엔드가 422 로 막는다.
const MAX_GOALS = 6;
const HIT_CHOICES = [1, 2, 3, 4];

const PRIORITIES: { value: Priority | ""; label: string }[] = [
  { value: "", label: "남김 (목표에 필요한 만큼만)" },
  { value: "physical_offense", label: "물리 결정력" },
  { value: "special_offense", label: "특수 결정력" },
  { value: "physical_bulk", label: "물리내구" },
  { value: "special_bulk", label: "특수내구" },
  { value: "speed", label: "스피드" },
];

const STAT_LETTER: Record<string, string> = {
  HP: "H",
  ATTACK: "A",
  DEFENSE: "B",
  SP_ATTACK: "C",
  SP_DEFENSE: "D",
  SPEED: "S",
};

type State =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "ok"; data: Candidates }
  | { kind: "error"; message: string };

function rateText(rate: number | null): string {
  return rate === null ? "메타 외" : `${rate.toFixed(1)}%`;
}

export const GOAL_LIMIT = MAX_GOALS;

export function CandidatesPanel({
  goals,
  build,
  onChange,
  onApply,
}: {
  goals: GoalDraft[];
  /** 위협 목록을 계산한 그 샘플. 목표가 그 화면에서 나왔으므로 같은 샘플로 찾는다. */
  build: BuildIn;
  onChange: (next: GoalDraft[]) => void;
  onApply: (patch: Pick<BuildIn, "nature" | "item" | "spread">) => void;
}) {
  const [priority, setPriority] = useState<Priority | "">("");
  const [state, setState] = useState<State>({ kind: "idle" });

  function setHits(key: string, hits: number) {
    onChange(goals.map((d) => (d.key === key ? { ...d, goal: { ...d.goal, hits } } : d)));
  }

  async function find() {
    setState({ kind: "loading" });
    try {
      const data = await postCandidates({
        build,
        goals: goals.map((d) => d.goal),
        priority: priority || null,
        format: "Singles",
      });
      setState({ kind: "ok", data });
    } catch (error) {
      const message =
        error instanceof BuildRejectedError
          ? error.message
          : error instanceof Error
            ? `계산 실패: ${error.message}`
            : "알 수 없는 오류";
      setState({ kind: "error", message });
    }
  }

  return (
    <section className="space-y-4 rounded-lg border border-sky-900 bg-slate-900 p-5">
      <div className="space-y-1">
        <h2 className="text-sm font-semibold text-slate-200">
          목표 {goals.length}/{MAX_GOALS}
        </h2>
        <p className="text-xs text-slate-500">
          위협 목록 기본 줄의 &lsquo;버티기 목표&rsquo;·&lsquo;확정타 목표&rsquo;·&lsquo;추월 목표&rsquo;로
          고릅니다. 목표를 모두 만족하는 성격·도구·노력치를 찾습니다.
        </p>
      </div>

      {goals.length === 0 ? (
        <p className="text-xs text-slate-500">아직 고른 목표가 없습니다.</p>
      ) : (
        <ul className="space-y-1">
          {goals.map((draft) => (
            <li key={draft.key} className="flex flex-wrap items-center gap-2 text-xs">
              <span className="text-slate-200">{draft.label}</span>
              {draft.goal.kind !== "outspeed" && (
                <select
                  className="rounded border border-slate-700 bg-slate-950 px-1 text-xs"
                  value={draft.goal.hits}
                  onChange={(event) => setHits(draft.key, Number(event.target.value))}
                >
                  {HIT_CHOICES.map((hits) => (
                    <option key={hits} value={hits}>
                      {draft.goal.kind === "survive" ? `${hits}회 버팀` : `확정 ${hits}타`}
                    </option>
                  ))}
                </select>
              )}
              <button
                type="button"
                className="text-slate-500 hover:text-rose-300"
                onClick={() => onChange(goals.filter((d) => d.key !== draft.key))}
              >
                빼기
              </button>
            </li>
          ))}
        </ul>
      )}

      <div className="flex flex-wrap items-center gap-3 text-xs text-slate-400">
        남는 포인트
        <select
          className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100"
          value={priority}
          onChange={(event) => setPriority(event.target.value as Priority | "")}
        >
          {PRIORITIES.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
        <button
          type="button"
          className="rounded bg-sky-700 px-4 py-2 text-sm font-semibold text-white hover:bg-sky-600 disabled:opacity-40"
          disabled={goals.length === 0 || state.kind === "loading"}
          onClick={find}
        >
          {state.kind === "loading" ? "찾는 중…" : "후보 찾기"}
        </button>
      </div>

      {state.kind === "error" && <p className="text-sm text-rose-400">{state.message}</p>}
      {state.kind === "ok" && <Result data={state.data} onApply={onApply} />}
    </section>
  );
}

function Result({
  data,
  onApply,
}: {
  data: Candidates;
  onApply: (patch: Pick<BuildIn, "nature" | "item" | "spread">) => void;
}) {
  return (
    <div className="space-y-4 border-t border-slate-800 pt-4">
      {data.impossible.length > 0 && (
        <div className="text-xs text-rose-300">
          <p className="font-semibold">어떤 성격·도구로도 혼자서조차 만족할 수 없는 목표</p>
          <ul className="list-disc pl-4">
            {data.impossible.map((label) => (
              <li key={label}>{label}</li>
            ))}
          </ul>
        </div>
      )}

      {data.candidates.length === 0 ? (
        <Closest data={data} />
      ) : (
        <ol className="space-y-3">
          {data.candidates.map((candidate, index) => (
            <CandidateCard
              key={`${candidate.nature.option_id}-${candidate.notation}-${index}`}
              candidate={candidate}
              onApply={onApply}
            />
          ))}
        </ol>
      )}

      {data.rejected_by_verification > 0 && (
        <p className="text-xs text-amber-300">
          목표별 계산은 통과했지만 최종 배분으로 다시 판정했을 때 떨어진 조합이{" "}
          {data.rejected_by_verification}개 있어 뺐습니다.
        </p>
      )}

      <div className="space-y-1 rounded border border-slate-800 p-3">
        <p className="text-xs font-semibold text-slate-300">이 계산의 전제</p>
        <ul className="list-disc space-y-0.5 pl-4 text-xs text-slate-400">
          {data.assumptions.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </div>
      <Attributions
        attributions={data.attributions}
        collectedAt={data.snapshot.collected_at}
        className="border-t border-slate-800 pt-4"
      />
    </div>
  );
}

function CandidateCard({
  candidate,
  onApply,
}: {
  candidate: Candidate;
  onApply: (patch: Pick<BuildIn, "nature" | "item" | "spread">) => void;
}) {
  const failing = candidate.rows.filter((row) => !row.satisfied);
  return (
    <li className="space-y-2 rounded border border-slate-800 p-3">
      <div className="flex flex-wrap items-baseline gap-x-3 text-sm">
        <span className="font-mono text-slate-100">{candidate.notation}</span>
        <span>
          {candidate.nature.name_ko ?? candidate.nature.option_id}{" "}
          <span className="text-xs text-slate-500">({rateText(candidate.nature.rate)})</span>
        </span>
        <span className="text-xs text-slate-400">
          목표에 {candidate.required_points}포인트 · 남은 포인트 {candidate.remaining_points}
        </span>
      </div>

      <ul className="space-y-0.5 text-xs">
        {candidate.checks.map((check) => (
          <li key={check.goal}>
            <span className="text-emerald-400">✓</span> {check.goal}{" "}
            <span className="text-slate-400">— {check.detail}</span>
          </li>
        ))}
      </ul>

      {failing.length > 0 && (
        <ul className="space-y-0.5 text-xs text-amber-300">
          {failing.map((row) => (
            <li key={`${row.goal}-${row.label}`}>
              ⚠ {row.label}에는 성립하지 않음: {row.goal}
            </li>
          ))}
        </ul>
      )}

      <details className="text-xs text-slate-400">
        <summary className="cursor-pointer text-slate-500">포인트 근거</summary>
        <ul className="mt-1 space-y-0.5">
          {candidate.justifications.map((j, index) => (
            <li key={index}>
              <span className="font-mono">
                {STAT_LETTER[j.stat] ?? j.stat}
                {j.points}
              </span>{" "}
              {j.constraint} — {j.detail}
            </li>
          ))}
        </ul>
      </details>

      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="text-slate-400">도구</span>
        {candidate.items.map((item) => (
          <button
            key={item?.option_id ?? "none"}
            type="button"
            className="rounded border border-slate-700 px-2 py-1 hover:border-sky-600 hover:bg-sky-950"
            onClick={() =>
              onApply({
                nature: candidate.nature.option_id,
                item: item?.option_id ?? null,
                spread: candidate.spread,
              })
            }
          >
            적용: {item ? `${item.name_ko ?? item.option_id} (${rateText(item.rate)})` : "도구 없음"}
          </button>
        ))}
      </div>
    </li>
  );
}

function Closest({ data }: { data: Candidates }) {
  if (data.closest.length === 0) {
    return <p className="text-sm text-slate-400">목표를 만족하는 후보가 없습니다.</p>;
  }
  return (
    <div className="space-y-2 text-xs">
      <p className="text-sm text-slate-300">
        모든 목표를 함께 만족하는 후보는 없습니다. 가장 많이 만족하는 안:
      </p>
      <ul className="space-y-2">
        {data.closest.map((closest, index) => (
          <li key={index} className="rounded border border-slate-800 p-2">
            <p>
              <span className="font-mono text-slate-100">{closest.notation}</span>{" "}
              {closest.nature.name_ko ?? closest.nature.option_id} ·{" "}
              {closest.item ? (closest.item.name_ko ?? closest.item.option_id) : "도구 없음"}
            </p>
            <p className="text-emerald-400">만족: {closest.satisfied.join(" / ")}</p>
            <p className="text-rose-300">포기: {closest.dropped.join(" / ")}</p>
          </li>
        ))}
      </ul>
    </div>
  );
}
