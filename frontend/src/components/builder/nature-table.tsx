"use client";

import type { NatureChoice, StatKey } from "@/lib/api/builder";

import { STATS, optionName } from "./labels";

/**
 * 성격 표 — 행은 올리는 능력치, 열은 내리는 능력치 (2026-12-12 사용자 요청).
 *
 * 칸의 배치는 백엔드 시드가 내려준 `raised/lowered` 로만 정한다. 이 파일에 성격 이름과
 * 보정을 다시 적지 않는다. 무보정 성격은 올리고 내리는 능력치가 없어 표 위치가 없으므로
 * 표 아래 한 줄에 둔다 (2026-12-12 사용자 결정). 다섯 개 모두 효과가 같다.
 */

// 체력은 성격 보정을 받지 않는다 (CLAUDE.md 5-1).
const AXES = STATS.filter(({ key }) => key !== "hp");

function cellKey(raised: StatKey, lowered: StatKey): string {
  return `${raised}|${lowered}`;
}

function rateHint(nature: NatureChoice): string | null {
  return nature.rate === null ? null : `${nature.rate.toFixed(1)}%`;
}

export function NatureTable({
  natures,
  value,
  onChange,
}: {
  natures: NatureChoice[];
  value: string;
  onChange: (value: string) => void;
}) {
  const byCell = new Map<string, NatureChoice>();
  const neutral: NatureChoice[] = [];
  for (const nature of natures) {
    if (nature.raised && nature.lowered) byCell.set(cellKey(nature.raised, nature.lowered), nature);
    else neutral.push(nature);
  }
  // localeCompare 는 쓰지 않는다 — 서버와 브라우저의 ICU 가 달라 하이드레이션이 어긋날 수 있다
  // (attribution.tsx 의 수집 시각과 같은 문제). 한글 음절은 코드 포인트 순이 곧 가나다순이다.
  neutral.sort((a, b) => (optionName(a) < optionName(b) ? -1 : optionName(a) > optionName(b) ? 1 : 0));

  function cellClass(selected: boolean): string {
    return `w-full rounded px-1.5 py-1.5 text-center text-xs leading-tight transition-colors ${
      selected
        ? "bg-sky-600 font-semibold text-white"
        : "bg-slate-950 text-slate-300 hover:bg-slate-800"
    }`;
  }

  return (
    <div className="space-y-2">
      <div className="overflow-x-auto">
        <table className="w-full min-w-[28rem] border-separate border-spacing-1 text-xs">
          <thead>
            <tr>
              <th className="text-left font-normal text-slate-500">올림 ↓ / 내림 →</th>
              {AXES.map(({ key, label }) => (
                <th key={key} scope="col" className="font-normal text-rose-300">
                  {label}−
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {AXES.map((row) => (
              <tr key={row.key}>
                <th scope="row" className="pr-1 text-left font-normal text-emerald-300">
                  {row.label}+
                </th>
                {AXES.map((column) => {
                  if (row.key === column.key) {
                    return (
                      <td key={column.key} className="text-center text-slate-700">
                        —
                      </td>
                    );
                  }
                  const nature = byCell.get(cellKey(row.key, column.key));
                  if (!nature) return <td key={column.key} />;
                  const hint = rateHint(nature);
                  return (
                    <td key={column.key}>
                      <button
                        type="button"
                        aria-pressed={nature.option_id === value}
                        className={cellClass(nature.option_id === value)}
                        onClick={() => onChange(nature.option_id)}
                      >
                        {optionName(nature)}
                        {hint && <span className="block text-[10px] opacity-70">{hint}</span>}
                      </button>
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {neutral.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          <span className="text-slate-500">무보정 (효과 같음)</span>
          {neutral.map((nature) => {
            const hint = rateHint(nature);
            return (
              <button
                key={nature.option_id}
                type="button"
                aria-pressed={nature.option_id === value}
                className={`rounded px-2.5 py-1 ${
                  nature.option_id === value
                    ? "bg-sky-600 font-semibold text-white"
                    : "bg-slate-950 text-slate-300 hover:bg-slate-800"
                }`}
                onClick={() => onChange(nature.option_id)}
              >
                {optionName(nature)}
                {hint && <span className="ml-1 opacity-70">{hint}</span>}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
