"use client";

import {
  notation,
  type BuildDefault,
  type BuildIn,
  type Choice,
  type MoveChoice,
  type SpreadIn,
} from "@/lib/api/builder";

import { ChoicePicker, type PickerOption } from "./choice-picker";
import { NatureName, STATS, natureEffect, optionName } from "./labels";
import { NatureTable } from "./nature-table";

/**
 * 내 샘플 편집 — 접으면 한 줄 요약, 펼치면 입력 폼.
 *
 * 총합 표시는 입력 보조일 뿐이고 최종 판정은 백엔드 `effort.validate()` 다 (CLAUDE.md 5-0).
 */

// 표시 보조용. 진실의 원천은 백엔드 도메인 상수다 (CLAUDE.md 5-0).
export const MAX_POINTS_PER_STAT = 32;
export const MAX_TOTAL_POINTS = 66;
const MAX_MOVES = 4;

function choiceOption(choice: Choice, group?: string): PickerOption {
  return {
    value: choice.option_id,
    label: optionName(choice),
    hint: choice.rate === null ? undefined : `${choice.rate.toFixed(1)}%`,
    group,
  };
}

function moveOption(choice: MoveChoice): PickerOption {
  const option = choiceOption(
    choice,
    choice.computed ? "공격 기술" : "변화 기술 · 위력이 바뀌는 기술 (데미지 계산 안 함)",
  );
  if (choice.computed) return option;
  return { ...option, hint: [option.hint, "계산 안 함"].filter(Boolean).join(" · ") };
}

const STAT_BUTTON =
  "rounded border border-slate-700 px-1.5 py-0.5 text-[11px] text-slate-400 hover:bg-slate-800 hover:text-slate-200 disabled:opacity-30";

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
  // 공격 기술을 먼저, 그 안에서는 백엔드가 준 순서(채용률 순) 그대로.
  const moveOptions = [
    ...defaults.moves.filter((c) => c.computed),
    ...defaults.moves.filter((c) => !c.computed),
  ].map(moveOption);
  const abilityOptions = defaults.abilities.map((c) => choiceOption(c));
  const itemOptions = defaults.items.map((c) => choiceOption(c));

  function putStat(key: keyof SpreadIn, value: number) {
    const clamped = Math.max(0, Math.min(MAX_POINTS_PER_STAT, value));
    onChange({ spread: { ...spread, [key]: clamped } });
  }

  function setStat(key: keyof SpreadIn, raw: string) {
    const parsed = Number.parseInt(raw, 10);
    putStat(key, Number.isNaN(parsed) ? 0 : parsed);
  }

  /**
   * max 는 32 와 "지금 값 + 남은 포인트" 중 작은 값이다 (2026-12-12 사용자 결정).
   * 총합 66 을 넘기지 않으므로 32·32·2 기본형이 버튼 세 번으로 끝난다.
   * 이미 66 을 넘긴 상태면 지금 값보다 내려가지 않는다 — 누른다고 값이 줄면 놀란다.
   */
  function maxFor(key: keyof SpreadIn): number {
    const current = spread[key] ?? 0;
    const remaining = MAX_TOTAL_POINTS - total;
    return Math.max(current, Math.min(MAX_POINTS_PER_STAT, current + remaining));
  }

  function setMove(index: number, value: string | null) {
    const next = [...moves];
    if (value === null) next.splice(index, 1);
    else if (index < next.length) next[index] = value;
    else next.push(value);
    onChange({ moves: next });
  }

  return (
    <div className="space-y-5">
      <div className="grid gap-4 sm:grid-cols-2">
        <div className="space-y-1.5 text-sm text-slate-300">
          <span>특성</span>
          <ChoicePicker
            ariaLabel="특성"
            options={abilityOptions}
            value={build.ability}
            onChange={(value) => {
              if (value !== null) onChange({ ability: value });
            }}
          />
        </div>
        <div className="space-y-1.5 text-sm text-slate-300">
          <span>도구</span>
          <ChoicePicker
            ariaLabel="도구"
            options={itemOptions}
            value={build.item ?? null}
            emptyLabel="없음"
            placeholder="이름 일부를 입력하세요"
            onChange={(value) => onChange({ item: value })}
          />
        </div>
      </div>

      <div className="space-y-1.5 text-sm text-slate-300">
        <span>성격</span>
        <NatureTable
          natures={defaults.natures}
          value={build.nature}
          onChange={(value) => onChange({ nature: value })}
        />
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
            <div key={key} className="space-y-1 text-center text-sm text-slate-400">
              <label htmlFor={`stat-${key}`}>{label}</label>
              <input
                id={`stat-${key}`}
                type="number"
                min={0}
                max={MAX_POINTS_PER_STAT}
                className="block w-full rounded-md border border-slate-700 bg-slate-950 px-2 py-2 text-center font-mono text-base text-slate-100 focus:border-sky-500 focus:outline-none"
                value={spread[key] ?? 0}
                onChange={(event) => setStat(key, event.target.value)}
              />
              <div className="flex justify-center gap-1">
                <button
                  type="button"
                  className={STAT_BUTTON}
                  aria-label={`${label} 0`}
                  disabled={(spread[key] ?? 0) === 0}
                  onClick={() => putStat(key, 0)}
                >
                  0
                </button>
                <button
                  type="button"
                  className={STAT_BUTTON}
                  aria-label={`${label} 최대`}
                  disabled={maxFor(key) === (spread[key] ?? 0)}
                  onClick={() => putStat(key, maxFor(key))}
                >
                  max
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>

      <div className="space-y-2">
        <p className="text-sm text-slate-300">
          기술 <span className="text-slate-500">(최대 {MAX_MOVES}개)</span>
        </p>
        <div className="grid gap-3 sm:grid-cols-2">
          {Array.from({ length: Math.min(moves.length + 1, MAX_MOVES) }, (_, index) => (
            <ChoicePicker
              key={index}
              ariaLabel={`기술 ${index + 1}`}
              options={moveOptions}
              value={moves[index] ?? null}
              emptyLabel={index < moves.length ? "(빼기)" : "(기술 추가)"}
              placeholder="기술 이름 일부를 입력하세요"
              onChange={(value) => setMove(index, value)}
            />
          ))}
        </div>
        <p className="text-xs text-slate-500">
          변화 기술과 위력이 바뀌는 기술은 파티 구성에 담기지만 데미지는 계산하지 않습니다.
        </p>
      </div>
    </div>
  );
}
