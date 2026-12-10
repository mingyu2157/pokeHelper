"use client";

import { useState } from "react";

import { Attributions } from "@/components/attribution";
import {
  BuildRejectedError,
  notation,
  postThreatDetail,
  postThreats,
  type BuildDefault,
  type BuildIn,
  type Choice,
  type SpreadIn,
  type ThreatDetail,
  type ThreatList,
} from "@/lib/api/builder";

import { CandidatesPanel, GOAL_LIMIT } from "./candidates-panel";
import type { GoalDraft } from "./goals";
import type { PartyMember } from "./party";
import { PartyPanel } from "./party-panel";
import { SampleThreatView } from "./threat-card";

/**
 * 파티 빌더 — 내 샘플 편집 + 위협 목록 (ADR-029 B-1d) + 목표 → 후보 (B-2, ADR-032)
 * + 파티 약점 → 동료 후보 (B-3, ADR-033).
 *
 * 기본값은 메타 1위 조합이다 (2026-12-10 사용자 결정). 이 화면은 입력을 모아 백엔드에
 * 보낼 뿐이고, 노력치 검증·데미지·스피드는 전부 백엔드 엔진이 한다 (CLAUDE.md 1-1).
 * 총합 표시는 입력 보조일 뿐이고 최종 판정은 백엔드 `effort.validate()` 다.
 */

// 표시 보조용. 진실의 원천은 백엔드 도메인 상수다 (CLAUDE.md 5-0).
const MAX_POINTS_PER_STAT = 32;
const MAX_TOTAL_POINTS = 66;
const MAX_MOVES = 4;

const STATS: { key: keyof SpreadIn; label: string }[] = [
  { key: "hp", label: "H" },
  { key: "attack", label: "A" },
  { key: "defense", label: "B" },
  { key: "sp_attack", label: "C" },
  { key: "sp_defense", label: "D" },
  { key: "speed", label: "S" },
];

type ListState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "ok"; data: ThreatList; build: BuildIn }
  | { kind: "error"; message: string };

type DetailState =
  | { kind: "loading"; opponentId: string }
  | { kind: "ok"; data: ThreatDetail }
  | { kind: "error"; opponentId: string; message: string };

function label(choice: Choice): string {
  const name = choice.name_ko ?? choice.option_id;
  return choice.rate === null ? name : `${name} (${choice.rate.toFixed(1)}%)`;
}

function errorMessage(error: unknown): string {
  if (error instanceof BuildRejectedError) return error.message;
  return error instanceof Error ? `계산 실패: ${error.message}` : "알 수 없는 오류";
}

export function BuilderClient({ defaults }: { defaults: BuildDefault }) {
  const [build, setBuild] = useState<BuildIn>(defaults.build);
  const [list, setList] = useState<ListState>({ kind: "idle" });
  const [detail, setDetail] = useState<DetailState | null>(null);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [goals, setGoals] = useState<GoalDraft[]>([]);

  function addGoal(draft: GoalDraft) {
    setGoals((current) =>
      current.some((d) => d.key === draft.key) || current.length >= GOAL_LIMIT
        ? current
        : [...current, draft],
    );
  }

  const spread = build.spread;
  const total = STATS.reduce((sum, { key }) => sum + (spread[key] ?? 0), 0);
  const moves = build.moves;

  function update(patch: Partial<BuildIn>) {
    setBuild((current) => ({ ...current, ...patch }));
  }

  function setStat(key: keyof SpreadIn, raw: string) {
    const parsed = Number.parseInt(raw, 10);
    const value = Number.isNaN(parsed) ? 0 : Math.max(0, Math.min(MAX_POINTS_PER_STAT, parsed));
    update({ spread: { ...spread, [key]: value } });
  }

  function setMove(index: number, value: string) {
    const next = [...moves];
    if (value === "") {
      next.splice(index, 1);
    } else if (index < next.length) {
      next[index] = value;
    } else {
      next.push(value);
    }
    update({ moves: next });
  }

  async function calculate() {
    setList({ kind: "loading" });
    setDetail(null);
    setExpanded(new Set());
    const sent = build;
    try {
      const data = await postThreats(sent);
      setList({ kind: "ok", data, build: sent });
    } catch (error) {
      setList({ kind: "error", message: errorMessage(error) });
    }
  }

  async function openDetail(opponentId: string, sent: BuildIn) {
    setDetail({ kind: "loading", opponentId });
    try {
      setDetail({ kind: "ok", data: await postThreatDetail(sent, opponentId) });
    } catch (error) {
      setDetail({ kind: "error", opponentId, message: errorMessage(error) });
    }
  }

  function toggle(opponentId: string) {
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(opponentId)) next.delete(opponentId);
      else next.add(opponentId);
      return next;
    });
  }

  function choiceName(choices: Choice[], key: string | null | undefined): string | null {
    if (!key) return null;
    const found = choices.find((choice) => choice.option_id === key);
    return found?.name_ko ?? key;
  }

  const itemName = choiceName(defaults.items, build.item);
  const current: PartyMember = {
    build,
    name: defaults.name_ko,
    summary: `${notation(spread)} ${choiceName(defaults.natures, build.nature) ?? ""}${
      itemName ? ` @${itemName}` : ""
    }`,
  };

  const duplicateMoves = new Set(moves).size !== moves.length;
  const invalid = total > MAX_TOTAL_POINTS || moves.length === 0 || duplicateMoves;

  return (
    <div className="flex flex-col gap-6">
      <section className="space-y-4 rounded-lg border border-slate-800 bg-slate-900 p-5">
        <h2 className="text-sm font-semibold text-slate-300">내 샘플</h2>

        <div className="grid gap-3 sm:grid-cols-3">
          <label className="space-y-1 text-xs text-slate-400">
            특성
            <select
              className="block w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-sm text-slate-100"
              value={build.ability}
              onChange={(event) => update({ ability: event.target.value })}
            >
              {defaults.abilities.map((choice) => (
                <option key={choice.option_id} value={choice.option_id}>
                  {label(choice)}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1 text-xs text-slate-400">
            도구
            <select
              className="block w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-sm text-slate-100"
              value={build.item ?? ""}
              onChange={(event) => update({ item: event.target.value || null })}
            >
              <option value="">없음</option>
              {defaults.items.map((choice) => (
                <option key={choice.option_id} value={choice.option_id}>
                  {label(choice)}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1 text-xs text-slate-400">
            성격
            <select
              className="block w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-sm text-slate-100"
              value={build.nature}
              onChange={(event) => update({ nature: event.target.value })}
            >
              {defaults.natures.map((choice) => (
                <option key={choice.option_id} value={choice.option_id}>
                  {label(choice)}
                </option>
              ))}
            </select>
          </label>
        </div>

        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400">
            노력치
            <span className="font-mono text-slate-200">{notation(spread)}</span>
            <span className={total > MAX_TOTAL_POINTS ? "text-rose-400" : "text-slate-500"}>
              총합 {total}/{MAX_TOTAL_POINTS}
            </span>
            {defaults.spreads.length > 0 && (
              <select
                className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-100"
                value=""
                onChange={(event) => {
                  const picked = defaults.spreads[Number(event.target.value)];
                  if (picked) update({ spread: { ...picked.points } });
                }}
              >
                <option value="">메타 배분 불러오기</option>
                {defaults.spreads.map((choice, index) => (
                  <option key={choice.notation} value={index}>
                    {choice.notation}
                    {choice.rate === null ? "" : ` (${choice.rate.toFixed(1)}%)`}
                  </option>
                ))}
              </select>
            )}
          </div>
          <div className="grid grid-cols-6 gap-2">
            {STATS.map(({ key, label: statLabel }) => (
              <label key={key} className="space-y-1 text-center text-xs text-slate-400">
                {statLabel}
                <input
                  type="number"
                  min={0}
                  max={MAX_POINTS_PER_STAT}
                  className="block w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-center font-mono text-sm text-slate-100"
                  value={spread[key] ?? 0}
                  onChange={(event) => setStat(key, event.target.value)}
                />
              </label>
            ))}
          </div>
        </div>

        <div className="space-y-1">
          <p className="text-xs text-slate-400">
            공격 기술 (최대 {MAX_MOVES}개 · 변화 기술과 위력이 바뀌는 기술은 계산 대상이 아니라 목록에
            없습니다)
          </p>
          <div className="grid gap-2 sm:grid-cols-2">
            {Array.from({ length: Math.min(moves.length + 1, MAX_MOVES) }, (_, index) => (
              <select
                key={index}
                className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-sm text-slate-100"
                value={moves[index] ?? ""}
                onChange={(event) => setMove(index, event.target.value)}
              >
                <option value="">{index < moves.length ? "(빼기)" : "(기술 추가)"}</option>
                {defaults.moves.map((choice) => (
                  <option key={choice.option_id} value={choice.option_id}>
                    {label(choice)}
                  </option>
                ))}
              </select>
            ))}
          </div>
          {duplicateMoves && <p className="text-xs text-rose-400">같은 기술을 두 번 골랐습니다.</p>}
        </div>

        <div className="flex items-center gap-3">
          <button
            type="button"
            className="rounded bg-sky-700 px-4 py-2 text-sm font-semibold text-white hover:bg-sky-600 disabled:opacity-40"
            disabled={invalid || list.kind === "loading"}
            onClick={calculate}
          >
            {list.kind === "loading" ? "계산 중…" : "위협 계산"}
          </button>
          <button
            type="button"
            className="text-xs text-slate-500 hover:text-slate-300"
            onClick={() => setBuild(defaults.build)}
          >
            메타 1위 조합으로 되돌리기
          </button>
        </div>
        <p className="text-xs text-slate-500">
          괄호 안 % 는 그 항목 하나의 채용률입니다. 조합의 확률이 아닙니다.
        </p>
      </section>

      <PartyPanel current={current} />

      {list.kind === "error" && <p className="text-sm text-rose-400">{list.message}</p>}

      {list.kind === "ok" && (
        <CandidatesPanel
          goals={goals}
          build={list.build}
          onChange={setGoals}
          onApply={(patch) => update(patch)}
        />
      )}

      {list.kind === "ok" && (
        <section className="space-y-4">
          <div className="space-y-1">
            <h2 className="text-lg font-semibold">
              위협 순 상대 {list.data.opponents.length}종
            </h2>
            <p className="text-xs text-slate-400">
              내 첫 턴 폼 {list.data.my_build.form.name_ko ?? list.data.my_build.form.option_id} ·
              HP {list.data.my_build.hp} · 스피드 {list.data.my_build.speed} (도구·특성 반영 전)
            </p>
            <p className="text-xs text-slate-500">
              정렬 기준: 상대가 나를 쓰러뜨리는 최소 타수 → 행동 순서 → 내가 상대를 쓰러뜨리는 타수.
            </p>
          </div>

          <ol className="space-y-3">
            {list.data.opponents.map((opponent) => {
              const isOpen = expanded.has(opponent.pokemon_id);
              const showingDetail =
                detail !== null &&
                (detail.kind === "ok"
                  ? detail.data.pokemon_id === opponent.pokemon_id
                  : detail.opponentId === opponent.pokemon_id);
              return (
                <li
                  key={opponent.pokemon_id}
                  className="space-y-2 rounded-lg border border-slate-800 p-4"
                >
                  <div className="flex flex-wrap items-baseline justify-between gap-2">
                    <h3 className="font-semibold">
                      {opponent.name_ko ?? (
                        <span className="text-amber-400">이름 미매핑</span>
                      )}{" "}
                      <span className="text-xs font-normal text-slate-500">
                        메타 {opponent.rank ?? "-"}위 · 샘플 {opponent.sample_count}개 중 가장
                        위협적인 것
                      </span>
                    </h3>
                    <div className="flex gap-3 text-xs">
                      <button
                        type="button"
                        className="text-slate-400 hover:text-slate-200"
                        onClick={() => toggle(opponent.pokemon_id)}
                      >
                        {isOpen ? "다른 상황 접기" : "다른 상황 펼치기"}
                      </button>
                      <button
                        type="button"
                        className="text-sky-400 hover:text-sky-300"
                        onClick={() => openDetail(opponent.pokemon_id, list.build)}
                      >
                        샘플 전체 보기
                      </button>
                    </div>
                  </div>
                  <SampleThreatView
                    threat={opponent.top}
                    speciesId={opponent.pokemon_id}
                    expanded={isOpen}
                    onGoal={addGoal}
                  />
                  {showingDetail && (
                    <DetailPanel
                      detail={detail}
                      speciesId={opponent.pokemon_id}
                      onGoal={addGoal}
                    />
                  )}
                </li>
              );
            })}
          </ol>

          <Assumptions items={list.data.assumptions} />
          <Attributions
            attributions={list.data.attributions}
            collectedAt={list.data.snapshot.collected_at}
            className="border-t border-slate-800 pt-4"
          />
        </section>
      )}

      {list.kind !== "ok" && (
        <Attributions
          attributions={defaults.attributions}
          collectedAt={defaults.snapshot.collected_at}
          className="border-t border-slate-800 pt-4"
        />
      )}
    </div>
  );
}

function DetailPanel({
  detail,
  speciesId,
  onGoal,
}: {
  detail: DetailState;
  speciesId: string;
  onGoal: (draft: GoalDraft) => void;
}) {
  if (detail.kind === "loading") {
    return <p className="text-xs text-slate-400">샘플 전체 계산 중…</p>;
  }
  if (detail.kind === "error") {
    return <p className="text-xs text-rose-400">{detail.message}</p>;
  }
  return (
    <div className="space-y-4 border-t border-slate-800 pt-3">
      <p className="text-xs text-slate-400">
        합성 샘플 {detail.data.samples.length}개 (위협 순)
      </p>
      {detail.data.samples.map((threat, index) => (
        <SampleThreatView
          key={index}
          threat={threat}
          speciesId={speciesId}
          expanded
          onGoal={onGoal}
        />
      ))}
      <Assumptions items={detail.data.assumptions} />
    </div>
  );
}

function Assumptions({ items }: { items: string[] }) {
  return (
    <div className="space-y-1 rounded border border-slate-800 p-3">
      <p className="text-xs font-semibold text-slate-300">이 계산의 전제</p>
      <ul className="list-disc space-y-0.5 pl-4 text-xs text-slate-400">
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </div>
  );
}
