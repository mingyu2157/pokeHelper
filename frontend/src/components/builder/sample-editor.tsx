"use client";

import {
  notation,
  type BuildDefault,
  type BuildIn,
  type Choice,
  type MoveChoice,
  type SpreadIn,
} from "@/lib/api/builder";

import { NatureName, STATS, natureEffect, natureLabel, optionName } from "./labels";

/**
 * 내 샘플 편집 — 접으면 한 줄 요약, 펼치면 입력 폼.
 *
 * 총합 표시는 입력 보조일 뿐이고 최종 판정은 백엔드 `effort.validate()` 다 (CLAUDE.md 5-0).
 */

// 표시 보조용. 진실의 원천은 백엔드 도메인 상수다 (CLAUDE.md 5-0).
export const MAX_POINTS_PER_STAT = 32;
export const MAX_TOTAL_POINTS = 66;
const MAX_MOVES = 4;

const SELECT =
  "block w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-sky-500 focus:outline-none";

function choiceLabel(choice: Choice): string {
  const name = optionName(choice);
  return choice.rate === null ? name : `${name} · ${choice.rate.toFixed(1)}%`;
}

function moveLabel(choice: MoveChoice): string {
  const base = choiceLabel(choice);
  return choice.computed ? base : `${base} (계산 안 함)`;
}

export function totalPoints(spread: SpreadIn): number {
  return STATS.reduce((sum, { key }) => sum + (spread[key] ?? 0), 0);
}

export function buildProblems(build: BuildIn): string[] {
  const problems: string[] = [];
  if (totalPoints(build.spread) > MAX_TOTAL_POINTS) {
    problems.push(`노력치 총합이 ${MAX_TOTAL_POINTS}를 넘습니다.`);
  }
  if (build.moves.length === 0) problems.push("기술을 하나 이상 고르세요.");
  if (new Set(build.moves).size !== build.moves.length) problems.push("같은 기술을 두 번 골랐습니다.");
  return problems;
}

/** 파티 목록에 저장하는 한 줄 요약 (예: "A32S32 고집(공격+/특수공격−) @구애스카프"). */
export function memberSummary(build: BuildIn, defaults: BuildDefault): string {
  const nature = defaults.natures.find((c) => c.option_id === build.nature);
  const item = defaults.items.find((c) => c.option_id === build.item);
  return [
    notation(build.spread),
    nature ? `${optionName(nature)}(${natureEffect(nature)})` : build.nature,
    item ? `@${optionName(item)}` : build.item ? `@${build.item}` : "도구 없음",
  ].join(" ");
}

export function SampleSummary({ build, defaults }: { build: BuildIn; defaults: BuildDefault }) {
  const item = defaults.items.find((c) => c.option_id === build.item);
  const nature = defaults.natures.find((c) => c.option_id === build.nature);
  const ability = defaults.abilities.find((c) => c.option_id === build.ability);
  const moves = new Map(defaults.moves.map((c) => [c.option_id, c]));
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
      <span className="font-mono text-base text-sky-200">{notation(build.spread)}</span>
      <NatureName option={nature ?? { option_id: build.nature, name_ko: null }} />
      <span className="text-slate-300">
        @{item ? optionName(item) : build.item ? build.item : "도구 없음"}
      </span>
      <span className="text-slate-400">{ability ? optionName(ability) : build.ability}</span>
      <span className="text-slate-400">
        {build.moves
          .map((key) => {
            const move = moves.get(key);
            return move ? optionName(move) : key;
          })
          .join(" / ")}
      </span>
    </div>
  );
}

export function SampleEditor({
  build,
  defaults,
  onChange,
}: {
  build: BuildIn;
  defaults: BuildDefault;
  onChange: (patch: Partial<BuildIn>) => void;
}) {
  const spread = build.spread;
  const total = totalPoints(spread);
  const moves = build.moves;
  const moveChoices = defaults.moves;
  const computed = moveChoices.filter((c) => c.computed);
  const uncomputed = moveChoices.filter((c) => !c.computed);

  function setStat(key: keyof SpreadIn, raw: string) {
    const parsed = Number.parseInt(raw, 10);
    const value = Number.isNaN(parsed) ? 0 : Math.max(0, Math.min(MAX_POINTS_PER_STAT, parsed));
    onChange({ spread: { ...spread, [key]: value } });
  }

  function setMove(index: number, value: string) {
    const next = [...moves];
    if (value === "") next.splice(index, 1);
    else if (index < next.length) next[index] = value;
    else next.push(value);
    onChange({ moves: next });
  }

  return (
    <div className="space-y-5">
      <div className="grid gap-4 sm:grid-cols-3">
        <label className="space-y-1.5 text-sm text-slate-300">
          <span>특성</span>
          <select
            className={SELECT}
            value={build.ability}
            onChange={(event) => onChange({ ability: event.target.value })}
          >
            {defaults.abilities.map((choice) => (
              <option key={choice.option_id} value={choice.option_id}>
                {choiceLabel(choice)}
              </option>
            ))}
          </select>
        </label>
        <label className="space-y-1.5 text-sm text-slate-300">
          <span>도구</span>
          <select
            className={SELECT}
            value={build.item ?? ""}
            onChange={(event) => onChange({ item: event.target.value || null })}
          >
            <option value="">없음</option>
            {defaults.items.map((choice) => (
              <option key={choice.option_id} value={choice.option_id}>
                {choiceLabel(choice)}
              </option>
            ))}
          </select>
        </label>
        <label className="space-y-1.5 text-sm text-slate-300">
          <span>성격</span>
          <select
            className={SELECT}
            value={build.nature}
            onChange={(event) => onChange({ nature: event.target.value })}
          >
            {defaults.natures.map((choice) => (
              <option key={choice.option_id} value={choice.option_id}>
                {natureLabel(choice)}
                {choice.rate === null ? "" : ` · ${choice.rate.toFixed(1)}%`}
              </option>
            ))}
          </select>
        </label>
      </div>

      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-3 text-sm text-slate-300">
          <span>노력치</span>
          <span className="font-mono text-sky-200">{notation(spread)}</span>
          <span className={total > MAX_TOTAL_POINTS ? "text-rose-400" : "text-slate-500"}>
            총합 {total} / {MAX_TOTAL_POINTS}
          </span>
          {defaults.spreads.length > 0 && (
            <select
              className="rounded-md border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-100"
              value=""
              onChange={(event) => {
                const picked = defaults.spreads[Number(event.target.value)];
                if (picked) onChange({ spread: { ...picked.points } });
              }}
            >
              <option value="">메타 배분 불러오기</option>
              {defaults.spreads.map((choice, index) => (
                <option key={choice.notation} value={index}>
                  {choice.notation}
                  {choice.rate === null ? "" : ` · ${choice.rate.toFixed(1)}%`}
                </option>
              ))}
            </select>
          )}
        </div>
        <div className="grid grid-cols-3 gap-3 sm:grid-cols-6">
          {STATS.map(({ key, label }) => (
            <label key={key} className="space-y-1 text-center text-sm text-slate-400">
              <span>{label}</span>
              <input
                type="number"
                min={0}
                max={MAX_POINTS_PER_STAT}
                className="block w-full rounded-md border border-slate-700 bg-slate-950 px-2 py-2 text-center font-mono text-base text-slate-100 focus:border-sky-500 focus:outline-none"
                value={spread[key] ?? 0}
                onChange={(event) => setStat(key, event.target.value)}
              />
            </label>
          ))}
        </div>
      </div>

      <div className="space-y-2">
        <p className="text-sm text-slate-300">
          기술 <span className="text-slate-500">(최대 {MAX_MOVES}개)</span>
        </p>
        <div className="grid gap-3 sm:grid-cols-2">
          {Array.from({ length: Math.min(moves.length + 1, MAX_MOVES) }, (_, index) => (
            <select
              key={index}
              className={SELECT}
              value={moves[index] ?? ""}
              onChange={(event) => setMove(index, event.target.value)}
            >
              <option value="">{index < moves.length ? "(빼기)" : "(기술 추가)"}</option>
              <optgroup label="공격 기술">
                {computed.map((choice) => (
                  <option key={choice.option_id} value={choice.option_id}>
                    {moveLabel(choice)}
                  </option>
                ))}
              </optgroup>
              {uncomputed.length > 0 && (
                <optgroup label="변화 기술 · 위력이 바뀌는 기술 (데미지 계산 안 함)">
                  {uncomputed.map((choice) => (
                    <option key={choice.option_id} value={choice.option_id}>
                      {moveLabel(choice)}
                    </option>
                  ))}
                </optgroup>
              )}
            </select>
          ))}
        </div>
        <p className="text-xs text-slate-500">
          변화 기술과 위력이 바뀌는 기술은 파티 구성에 담기지만 데미지는 계산하지 않습니다.
        </p>
      </div>
    </div>
  );
}
