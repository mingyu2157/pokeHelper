"use client";

import { useState } from "react";

import { Attributions } from "@/components/attribution";
import {
  BuildRejectedError,
  postThreatDetail,
  postThreats,
  type BuildDefault,
  type BuildIn,
  type OpponentThreat,
  type SampleThreat,
  type ThreatDetail,
  type ThreatList,
} from "@/lib/api/builder";

import { CandidatesPanel, GOAL_LIMIT } from "./candidates-panel";
import type { GoalDraft } from "./goals";
import { Assumptions, NatureProvider, optionName } from "./labels";
import { PARTY_LIMIT, useParty, type PartyMember } from "./party";
import { PartyPanel } from "./party-panel";
import { SampleEditor, SampleSummary, buildProblems, memberSummary } from "./sample-editor";
import { SampleLine, SampleThreatView, ThreatSummary } from "./threat-card";

/**
 * 파티 빌더 — 내 샘플 편집 + 단계 탭 (2026-12-11 사용자 결정):
 * 약점 분석(코드는 threat, ADR-029 B-1) / 후보 찾기 (B-2, ADR-032) / 파티 (B-3, ADR-033).
 *
 * 기본값은 메타 1위 조합이고, 메타에 없는 포켓몬은 무보정·노력치 0·기술 비움이다. 이 화면은 입력을 모아 백엔드에 보낼 뿐이고, 노력치 검증·데미지·
 * 스피드·판정은 전부 백엔드 엔진이 한다 (CLAUDE.md 1-1).
 */

type Tab = "threats" | "candidates" | "party";

type ListState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "ok"; data: ThreatList; build: BuildIn }
  | { kind: "error"; message: string };

type DetailState =
  | { kind: "loading"; opponentId: string }
  | { kind: "ok"; data: ThreatDetail }
  | { kind: "error"; opponentId: string; message: string };

function errorMessage(error: unknown): string {
  if (error instanceof BuildRejectedError) return error.message;
  return error instanceof Error ? `계산 실패: ${error.message}` : "알 수 없는 오류";
}

export function BuilderClient({ defaults }: { defaults: BuildDefault }) {
  const [build, setBuild] = useState<BuildIn>(defaults.build);
  const [editorOpen, setEditorOpen] = useState(true);
  const [tab, setTab] = useState<Tab>("threats");
  const [list, setList] = useState<ListState>({ kind: "idle" });
  const [detail, setDetail] = useState<DetailState | null>(null);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [goals, setGoals] = useState<GoalDraft[]>([]);
  const party = useParty();

  function update(patch: Partial<BuildIn>) {
    setBuild((current) => ({ ...current, ...patch }));
  }

  function addGoal(draft: GoalDraft) {
    setGoals((current) =>
      current.some((d) => d.key === draft.key) || current.length >= GOAL_LIMIT
        ? current
        : [...current, draft],
    );
  }

  async function calculate() {
    setList({ kind: "loading" });
    setTab("threats");
    setEditorOpen(false);
    setDetail(null);
    setExpanded(new Set());
    const sent = build;
    try {
      setList({ kind: "ok", data: await postThreats(sent), build: sent });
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

  const problems = buildProblems(build);
  const current: PartyMember = {
    build,
    name: defaults.name_ko,
    summary: memberSummary(build, defaults),
  };

  // 화면 이름은 '약점 분석'이고 코드 식별자는 threat 그대로다 (2026-12-12 사용자 결정).
  const tabs: { key: Tab; label: string }[] = [
    {
      key: "threats",
      label: list.kind === "ok" ? `약점 분석 ${list.data.opponents.length}종` : "약점 분석",
    },
    { key: "candidates", label: `후보 찾기 · 목표 ${goals.length}` },
    { key: "party", label: `파티 ${party.members.length}/${PARTY_LIMIT}` },
  ];

  return (
    <NatureProvider natures={defaults.natures}>
      <div className="flex flex-col gap-6">
        <section className="space-y-4 rounded-xl border border-slate-800 bg-slate-900 p-5">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="space-y-2">
              <h2 className="text-base font-semibold text-slate-100">내 샘플</h2>
              <SampleSummary build={build} defaults={defaults} />
            </div>
            <button
              type="button"
              className="rounded-md border border-slate-700 px-3 py-1.5 text-sm text-slate-300 hover:bg-slate-800"
              onClick={() => setEditorOpen((open) => !open)}
            >
              {editorOpen ? "편집 접기" : "편집"}
            </button>
          </div>

          {editorOpen && (
            <div className="border-t border-slate-800 pt-4">
              <SampleEditor build={build} defaults={defaults} onChange={update} />
            </div>
          )}

          {defaults.assumptions.length > 0 && (
            <ul className="space-y-0.5 text-xs text-amber-300">
              {defaults.assumptions.map((sentence) => (
                <li key={sentence}>{sentence}</li>
              ))}
            </ul>
          )}

          {problems.length > 0 && (
            <ul className="space-y-0.5 text-sm text-rose-400">
              {problems.map((problem) => (
                <li key={problem}>{problem}</li>
              ))}
            </ul>
          )}

          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              className="rounded-md bg-sky-600 px-5 py-2 text-sm font-semibold text-white hover:bg-sky-500 disabled:opacity-40"
              disabled={problems.length > 0 || list.kind === "loading"}
              onClick={calculate}
            >
              {list.kind === "loading" ? "분석 중…" : "약점 분석"}
            </button>
            <button
              type="button"
              className="text-sm text-slate-500 hover:text-slate-300"
              onClick={() => setBuild(defaults.build)}
            >
              {defaults.has_meta ? "메타 1위 조합으로 되돌리기" : "처음 값으로 되돌리기"}
            </button>
            <span className="text-xs text-slate-500">
              % 는 그 항목 하나의 채용률입니다. 조합의 확률이 아닙니다.
            </span>
          </div>
        </section>

        <nav className="flex gap-1 border-b border-slate-800" role="tablist">
          {tabs.map(({ key, label }) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={tab === key}
              className={`-mb-px rounded-t-md border px-4 py-2 text-sm ${
                tab === key
                  ? "border-slate-700 border-b-slate-950 bg-slate-950 font-semibold text-slate-100"
                  : "border-transparent text-slate-400 hover:text-slate-200"
              }`}
              onClick={() => setTab(key)}
            >
              {label}
            </button>
          ))}
        </nav>

        {tab === "threats" && (
          <ThreatsTab
            list={list}
            detail={detail}
            expanded={expanded}
            onToggle={toggle}
            onDetail={openDetail}
            onGoal={addGoal}
            goalCount={goals.length}
            onShowGoals={() => setTab("candidates")}
          />
        )}

        {tab === "candidates" &&
          (list.kind === "ok" ? (
            <CandidatesPanel
              goals={goals}
              build={list.build}
              onChange={setGoals}
              onApply={(patch) => {
                update(patch);
                setEditorOpen(true);
              }}
            />
          ) : (
            <p className="text-sm text-slate-400">
              먼저 &lsquo;약점 분석&rsquo;을 하고, 상대 카드의 &lsquo;자세히&rsquo;에서
              버티기·확정타·추월 목표를 고르세요.
            </p>
          ))}

        {tab === "party" && <PartyPanel current={current} />}

        <Attributions
          attributions={defaults.attributions}
          collectedAt={defaults.snapshot.collected_at}
          className="border-t border-slate-800 pt-4"
        />
      </div>
    </NatureProvider>
  );
}

function ThreatsTab({
  list,
  detail,
  expanded,
  onToggle,
  onDetail,
  onGoal,
  goalCount,
  onShowGoals,
}: {
  list: ListState;
  detail: DetailState | null;
  expanded: Set<string>;
  onToggle: (opponentId: string) => void;
  onDetail: (opponentId: string, sent: BuildIn) => void;
  onGoal: (draft: GoalDraft) => void;
  goalCount: number;
  onShowGoals: () => void;
}) {
  if (list.kind === "idle") {
    return (
      <p className="text-sm text-slate-400">
        내 샘플을 정한 뒤 &lsquo;약점 분석&rsquo;을 누르면 메타 상위 포켓몬과의 첫 턴 대면을
        위협적인 순서로 보여줍니다.
      </p>
    );
  }
  if (list.kind === "loading") return <p className="text-sm text-slate-400">계산 중…</p>;
  if (list.kind === "error") return <p className="text-sm text-rose-400">{list.message}</p>;

  const { data, build } = list;
  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-slate-400">
          내 첫 턴 폼 {optionName(data.my_build.form)} · 체력 {data.my_build.hp} · 스피드{" "}
          {data.my_build.speed} <span className="text-slate-500">(도구·특성 반영 전)</span>
        </p>
        {goalCount > 0 && (
          <button
            type="button"
            className="rounded-md border border-sky-800 px-3 py-1 text-sm text-sky-300 hover:bg-sky-950"
            onClick={onShowGoals}
          >
            고른 목표 {goalCount}개 → 후보 찾기
          </button>
        )}
      </div>
      <p className="text-xs text-slate-500">
        정렬: 상대가 나를 쓰러뜨리는 최소 타수 → 행동 순서 → 내가 상대를 쓰러뜨리는 타수. 판정의
        &lsquo;갈림&rsquo;은 난수·동속에 달린 대면입니다.
      </p>

      <ol className="space-y-3">
        {data.opponents.map((opponent) => (
          <OpponentCard
            key={opponent.pokemon_id}
            opponent={opponent}
            open={expanded.has(opponent.pokemon_id)}
            onToggle={() => onToggle(opponent.pokemon_id)}
            onDetail={() => onDetail(opponent.pokemon_id, build)}
            detail={
              detail !== null &&
              (detail.kind === "ok"
                ? detail.data.pokemon_id === opponent.pokemon_id
                : detail.opponentId === opponent.pokemon_id)
                ? detail
                : null
            }
            onGoal={onGoal}
          />
        ))}
      </ol>

      <Assumptions items={data.assumptions} />
      <Attributions
        attributions={data.attributions}
        collectedAt={data.snapshot.collected_at}
        className="border-t border-slate-800 pt-4"
      />
    </section>
  );
}

function OpponentCard({
  opponent,
  open,
  onToggle,
  onDetail,
  detail,
  onGoal,
}: {
  opponent: OpponentThreat;
  open: boolean;
  onToggle: () => void;
  onDetail: () => void;
  detail: DetailState | null;
  onGoal: (draft: GoalDraft) => void;
}) {
  const base = opponent.top.scenarios[0];
  return (
    <li className="space-y-3 rounded-xl border border-slate-800 bg-slate-900/60 p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-base font-semibold text-slate-100">
          {opponent.name_ko ?? <span className="text-amber-400">이름 미매핑</span>}
          <span className="ml-2 text-xs font-normal text-slate-500">
            메타 {opponent.rank ?? "-"}위 · 샘플 {opponent.sample_count}개 중 가장 위협적인 것
          </span>
        </h3>
        <button
          type="button"
          className="rounded-md border border-slate-700 px-3 py-1 text-sm text-slate-300 hover:bg-slate-800"
          onClick={onToggle}
        >
          {open ? "접기" : "자세히"}
        </button>
      </div>
      {base && <ThreatSummary scenario={base} />}
      {open && (
        <div className="space-y-3 border-t border-slate-800 pt-3">
          <SampleThreatView threat={opponent.top} speciesId={opponent.pokemon_id} onGoal={onGoal} />
          <button
            type="button"
            className="text-sm text-sky-400 hover:text-sky-300"
            onClick={onDetail}
          >
            이 포켓몬의 샘플 전체 보기
          </button>
          {detail && <DetailPanel detail={detail} speciesId={opponent.pokemon_id} onGoal={onGoal} />}
        </div>
      )}
    </li>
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
    return <p className="text-sm text-slate-400">샘플 전체 계산 중…</p>;
  }
  if (detail.kind === "error") {
    return <p className="text-sm text-rose-400">{detail.message}</p>;
  }
  return (
    <div className="space-y-3 border-t border-slate-800 pt-3">
      <p className="text-sm text-slate-400">합성 샘플 {detail.data.samples.length}개 (위협 순)</p>
      <ol className="space-y-2">
        {detail.data.samples.map((threat, index) => (
          <DetailSample key={index} threat={threat} speciesId={speciesId} onGoal={onGoal} />
        ))}
      </ol>
      <Assumptions items={detail.data.assumptions} />
    </div>
  );
}

function DetailSample({
  threat,
  speciesId,
  onGoal,
}: {
  threat: SampleThreat;
  speciesId: string;
  onGoal: (draft: GoalDraft) => void;
}) {
  const [open, setOpen] = useState(false);
  const base = threat.scenarios[0];
  return (
    <li className="space-y-2 rounded-md border border-slate-800 p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <SampleLine sample={threat.sample} speciesId={speciesId} />
        <button
          type="button"
          className="text-sm text-slate-400 hover:text-slate-200"
          onClick={() => setOpen((value) => !value)}
        >
          {open ? "접기" : "자세히"}
        </button>
      </div>
      {open ? (
        <SampleThreatView threat={threat} speciesId={speciesId} onGoal={onGoal} />
      ) : (
        base && <ThreatSummary scenario={base} />
      )}
    </li>
  );
}
