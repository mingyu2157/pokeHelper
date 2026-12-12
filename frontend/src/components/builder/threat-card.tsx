"use client";

import type { Attack, Sample, SampleThreat, Scenario } from "@/lib/api/builder";

import { draftGoal, type GoalDraft } from "./goals";
import {
  AttackSummary,
  NatureName,
  ORDER_STYLE,
  ORDER_TEXT,
  OutcomeBadge,
  fastestAttack,
  optionName,
  HeldNote,
  percentRange,
  rateText,
} from "./labels";

/**
 * 상대 샘플 하나와 그 대면 줄들 (ADR-030: 기본 줄 + 반대 상태 줄).
 *
 * 접힌 상태는 판정과 서로의 가장 빠른 확정타 한 줄, 펼치면 기술별 표 (2026-12-11 사용자 결정).
 * 수치·판정은 전부 백엔드 엔진이 계산한 값을 그대로 띄운다. 이 컴포넌트는 숫자를 만들지 않는다
 * (CLAUDE.md 1-1).
 */

/** `speciesId` 는 상대의 기본 폼 id. 첫 턴 폼이 다르면(메가) 따로 적는다. */
export function SampleLine({ sample, speciesId }: { sample: Sample; speciesId: string }) {
  return (
    <p className="flex flex-wrap items-baseline gap-x-2 gap-y-1 text-sm text-slate-300">
      <span className="font-mono text-sky-200">{sample.notation}</span>
      <span className="text-xs text-slate-500">{rateText(sample.spread_rate)}</span>
      <span className="text-slate-600">·</span>
      <NatureName option={sample.nature} />
      <span className="text-xs text-slate-500">{rateText(sample.nature.rate)}</span>
      <span className="text-slate-600">·</span>
      {sample.item ? (
        <>
          <span>@{optionName(sample.item)}</span>
          <span className="text-xs text-slate-500">{rateText(sample.item.rate)}</span>
        </>
      ) : (
        <span>도구 없음</span>
      )}
      <span className="text-slate-600">·</span>
      <span>{optionName(sample.ability)}</span>
      <span className="text-xs text-slate-500">{rateText(sample.ability.rate)}</span>
      {sample.form.option_id !== speciesId && (
        <span className="text-xs text-slate-400">첫 턴 폼 {optionName(sample.form)}</span>
      )}
    </p>
  );
}

/** 접힌 상태 — 판정, 행동 순서, 서로의 가장 빠른 확정타. */
export function ThreatSummary({ scenario }: { scenario: Scenario }) {
  return (
    <div className="space-y-1 text-sm">
      <div className="flex flex-wrap items-center gap-3">
        <OutcomeBadge outcome={scenario.outcome} />
        <span className={ORDER_STYLE[scenario.order]}>
          {ORDER_TEXT[scenario.order]}
          <span className="ml-1 text-xs text-slate-500">
            (나 {scenario.my_speed} / 상대 {scenario.their_speed})
          </span>
        </span>
      </div>
      <p>
        <span className="mr-2 inline-block w-8 text-xs text-slate-500">상대</span>
        <AttackSummary attack={fastestAttack(scenario.theirs)} />
      </p>
      <p>
        <span className="mr-2 inline-block w-8 text-xs text-slate-500">나</span>
        <AttackSummary attack={fastestAttack(scenario.mine)} />
      </p>
    </div>
  );
}

/** 목표로 고르기 버튼 — 기본 줄에서만 보인다 (목표는 기본 줄에서만 만족시킨다, ADR-032). */
type GoalAction = { label: string; pick: (attack: Attack) => void };

function GoalButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      className="whitespace-nowrap rounded border border-sky-800 px-2 py-0.5 text-xs text-sky-300 hover:bg-sky-950"
      onClick={onClick}
    >
      {label}
    </button>
  );
}

function AttackTable({
  title,
  attacks,
  action,
}: {
  title: string;
  attacks: Attack[];
  action?: GoalAction;
}) {
  return (
    <div className="space-y-1">
      <p className="text-xs font-semibold text-slate-400">{title}</p>
      {attacks.length === 0 ? (
        <p className="text-sm text-slate-500">계산할 공격 기술 없음</p>
      ) : (
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-slate-800 text-left text-xs text-slate-500">
              <th className="py-1 font-normal">기술</th>
              <th className="py-1 font-normal">데미지</th>
              <th className="py-1 font-normal">판정</th>
              {action && <th className="py-1" />}
            </tr>
          </thead>
          <tbody>
            {attacks.map((attack) => (
              <tr key={attack.move.option_id} className="border-b border-slate-900 align-top">
                <td className="py-1.5 pr-2">
                  <span className="text-slate-100">{optionName(attack.move)}</span>
                  {attack.abilities.length > 0 && (
                    <span className="block text-xs text-slate-500">
                      {attack.abilities.map(optionName).join(", ")} 반영
                    </span>
                  )}
                </td>
                <td className="py-1.5 pr-2 font-mono text-slate-300">{percentRange(attack)}</td>
                <td className="py-1.5 pr-2 text-slate-200">
                  {attack.summary}
                  <HeldNote attack={attack} />
                </td>
                {action && (
                  <td className="py-1.5 text-right">
                    {attack.hits_min !== null && (
                      <GoalButton label={action.label} onClick={() => action.pick(attack)} />
                    )}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function ScenarioBlock({
  scenario,
  emphasized,
  goals,
}: {
  scenario: Scenario;
  emphasized: boolean;
  goals?: { theirs: GoalAction; mine: GoalAction; outspeed: () => void };
}) {
  const field = [
    scenario.weather !== "없음" ? `날씨 ${scenario.weather}` : null,
    scenario.terrain !== "없음" ? `필드 ${scenario.terrain}` : null,
  ].filter(Boolean);
  return (
    <div
      className={`space-y-3 rounded-md border p-3 ${
        emphasized ? "border-amber-500/60 bg-amber-950/20" : "border-slate-800 bg-slate-950/40"
      }`}
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
        <span className="font-semibold text-slate-100">{scenario.label}</span>
        <OutcomeBadge outcome={scenario.outcome} />
        <span className={ORDER_STYLE[scenario.order]}>
          {ORDER_TEXT[scenario.order]}{" "}
          <span className="text-xs text-slate-500">
            (나 {scenario.my_speed} / 상대 {scenario.their_speed})
          </span>
        </span>
        {field.length > 0 && <span className="text-xs text-slate-400">{field.join(" · ")}</span>}
        {emphasized && <span className="text-xs text-amber-300">실전에서 거의 항상 발동</span>}
        {goals && <GoalButton label="추월 목표" onClick={goals.outspeed} />}
      </div>
      <div className="grid gap-4 md:grid-cols-2">
        <AttackTable title="상대 → 나" attacks={scenario.theirs} action={goals?.theirs} />
        <AttackTable title="나 → 상대" attacks={scenario.mine} action={goals?.mine} />
      </div>
    </div>
  );
}

/** 펼친 상태 — 샘플 한 줄과 기본 줄 표, 반대 상태 줄 표. */
export function SampleThreatView({
  threat,
  speciesId,
  onGoal,
}: {
  threat: SampleThreat;
  speciesId: string;
  /** 주면 기본 줄에 '목표로 고르기' 버튼이 생긴다. */
  onGoal?: (draft: GoalDraft) => void;
}) {
  const commonly = new Set(threat.commonly_active.map((option) => option.option_id));
  const [base, ...others] = threat.scenarios;
  const sample = threat.sample;
  const goals = onGoal && {
    theirs: {
      label: "버티기 목표",
      pick: (attack: Attack) => onGoal(draftGoal("survive", sample, speciesId, attack.move)),
    },
    mine: {
      label: "확정타 목표",
      pick: (attack: Attack) => onGoal(draftGoal("knockout", sample, speciesId, attack.move)),
    },
    outspeed: () => onGoal(draftGoal("outspeed", sample, speciesId, null)),
  };
  return (
    <div className="space-y-3">
      <SampleLine sample={sample} speciesId={speciesId} />
      {base && <ScenarioBlock scenario={base} emphasized={false} goals={goals} />}
      {others.map((scenario) => (
        <ScenarioBlock
          key={`${scenario.kind}-${scenario.side ?? ""}-${scenario.ability?.option_id ?? ""}`}
          scenario={scenario}
          emphasized={
            scenario.kind === "later_on" &&
            scenario.ability !== null &&
            commonly.has(scenario.ability.option_id)
          }
        />
      ))}
    </div>
  );
}
