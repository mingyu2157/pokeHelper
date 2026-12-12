"use client";

import { createContext, useContext, type ReactNode } from "react";

import type { Attack, NatureChoice, Scenario, StatKey } from "@/lib/api/builder";

/**
 * 빌더 화면 공용 표시 — 능력치 이름, 성격 보정, 판정·행동 순서 색.
 *
 * 여기 있는 것은 **표시 문자열뿐**이다. 성격이 무엇을 올리고 내리는지는 백엔드 시드에서
 * 내려온 값(`NatureChoice.raised/lowered`)을 쓰고, 이 파일에 다시 적지 않는다.
 */

export const STATS: { key: StatKey; label: string; letter: string }[] = [
  { key: "hp", label: "체력", letter: "H" },
  { key: "attack", label: "공격", letter: "A" },
  { key: "defense", label: "방어", letter: "B" },
  { key: "sp_attack", label: "특수공격", letter: "C" },
  { key: "sp_defense", label: "특수방어", letter: "D" },
  { key: "speed", label: "스피드", letter: "S" },
];

const STAT_LABEL: Record<string, string> = Object.fromEntries(
  STATS.flatMap(({ key, label }) => [
    [key, label],
    [key.toUpperCase(), label], // 근거 응답은 HP / SP_ATTACK 처럼 대문자로 온다
  ]),
);

export function statLabel(key: string): string {
  return STAT_LABEL[key] ?? key;
}

export function optionName(option: { name_ko: string | null; option_id: string }): string {
  return option.name_ko ?? option.option_id;
}

export function rateText(rate: number | null | undefined): string {
  return rate === null || rate === undefined ? "메타 외" : `${rate.toFixed(1)}%`;
}

// ---------------------------------------------------------------------------
// 성격 — 화면 어디서든 id 로 보정을 찾는다
// ---------------------------------------------------------------------------

const NatureContext = createContext<ReadonlyMap<string, NatureChoice>>(new Map());

export function NatureProvider({
  natures,
  children,
}: {
  natures: NatureChoice[];
  children: ReactNode;
}) {
  return (
    <NatureContext.Provider value={new Map(natures.map((n) => [n.option_id, n]))}>
      {children}
    </NatureContext.Provider>
  );
}

export function natureEffect(nature: Pick<NatureChoice, "raised" | "lowered">): string {
  if (!nature.raised || !nature.lowered) return "무보정";
  return `${statLabel(nature.raised)}+ / ${statLabel(nature.lowered)}−`;
}

/** "고집 (공격+ / 특수공격−)" — 선택지 목록에 쓴다. */
export function natureLabel(nature: NatureChoice): string {
  return `${optionName(nature)} (${natureEffect(nature)})`;
}

/** 성격 이름 옆에 보정을 작게 붙인다. 보정을 모르는 id 면 이름만. */
export function NatureName({ option }: { option: { option_id: string; name_ko: string | null } }) {
  const known = useContext(NatureContext).get(option.option_id);
  return (
    <span>
      {optionName(option)}
      {known && <span className="ml-1 text-xs text-slate-500">({natureEffect(known)})</span>}
    </span>
  );
}

// ---------------------------------------------------------------------------
// 판정 · 행동 순서
// ---------------------------------------------------------------------------

export type Outcome = Scenario["outcome"];
export type Order = Scenario["order"];

export const OUTCOME_TEXT: Record<Outcome, string> = { win: "이김", lose: "짐", contested: "갈림" };
const OUTCOME_STYLE: Record<Outcome, string> = {
  win: "bg-emerald-950 text-emerald-300 ring-emerald-800",
  lose: "bg-rose-950 text-rose-300 ring-rose-800",
  contested: "bg-amber-950 text-amber-200 ring-amber-800",
};

export function OutcomeBadge({ outcome }: { outcome: Outcome }) {
  return (
    <span
      className={`inline-block rounded px-2 py-0.5 text-xs font-semibold ring-1 ${OUTCOME_STYLE[outcome]}`}
    >
      {OUTCOME_TEXT[outcome]}
    </span>
  );
}

export const ORDER_TEXT: Record<Order, string> = {
  faster: "내가 먼저",
  slower: "상대가 먼저",
  tie: "동속",
};
export const ORDER_STYLE: Record<Order, string> = {
  faster: "text-emerald-400",
  slower: "text-rose-400",
  tie: "text-amber-300",
};

/** 가장 빨리 쓰러뜨리는 기술 — 확정 타수, 최고 roll 타수, 데미지 순. 고르기만 하고 계산하지 않는다. */
export function fastestAttack(attacks: Attack[]): Attack | null {
  const reach = (value: number | null) => value ?? Number.POSITIVE_INFINITY;
  let best: Attack | null = null;
  for (const attack of attacks) {
    if (
      best === null ||
      reach(attack.hits_max) < reach(best.hits_max) ||
      (reach(attack.hits_max) === reach(best.hits_max) &&
        (reach(attack.hits_min) < reach(best.hits_min) ||
          (reach(attack.hits_min) === reach(best.hits_min) &&
            attack.max_percent > best.max_percent)))
    ) {
      best = attack;
    }
  }
  return best;
}

export function percentRange(attack: Attack): string {
  return `${attack.min_percent.toFixed(1)}~${attack.max_percent.toFixed(1)}%`;
}

/**
 * 기합의띠처럼 HP 1 로 버티게 한 도구 — 데미지가 100% 를 넘는데 확정 2타인 이유.
 * 판정은 백엔드가 이미 했고, 여기서는 그 이유만 적는다 (2026-12-12 사용자 질문).
 */
export function HeldNote({ attack }: { attack: Attack }) {
  if (!attack.held_by) return null;
  return (
    <span className="ml-1 text-xs whitespace-nowrap text-amber-300">
      ({optionName(attack.held_by)}로 1 HP 버팀)
    </span>
  );
}

/** "드래곤클로 45.2~53.6% 확정 2타" */
export function AttackSummary({ attack }: { attack: Attack | null }) {
  if (attack === null) return <span className="text-slate-500">계산할 공격 기술 없음</span>;
  return (
    <span>
      <span className="text-slate-100">{optionName(attack.move)}</span>{" "}
      <span className="font-mono text-slate-400">{percentRange(attack)}</span>{" "}
      <span className="text-slate-200">{attack.summary}</span>
      <HeldNote attack={attack} />
    </span>
  );
}

export function Assumptions({ items }: { items: string[] }) {
  return (
    <details className="rounded border border-slate-800 p-3 text-sm">
      <summary className="cursor-pointer text-slate-300">
        이 계산의 전제 {items.length}가지
      </summary>
      <ul className="mt-2 list-disc space-y-1 pl-5 text-xs leading-relaxed text-slate-400">
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </details>
  );
}
