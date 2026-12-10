import type { Attack, Sample, SampleThreat, Scenario } from "@/lib/api/builder";

/**
 * 상대 샘플 하나와 그 대면 줄들 (ADR-030: 기본 줄 + 반대 상태 줄).
 *
 * 수치는 전부 백엔드 엔진이 계산한 값을 그대로 띄운다. 이 컴포넌트는 숫자를 만들지 않는다
 * (CLAUDE.md 1-1).
 */

const ORDER_LABEL: Record<Scenario["order"], string> = {
  faster: "내가 먼저",
  slower: "상대가 먼저",
  tie: "동속",
};

const ORDER_STYLE: Record<Scenario["order"], string> = {
  faster: "text-emerald-400",
  slower: "text-rose-400",
  tie: "text-amber-300",
};

function name(option: { name_ko: string | null; option_id: string }): string {
  return option.name_ko ?? option.option_id;
}

function rate(value: number | null | undefined): string {
  return value === null || value === undefined ? "메타 외" : `${value.toFixed(1)}%`;
}

/** `speciesId` 는 상대의 기본 폼 id. 첫 턴 폼이 다르면(메가) 따로 적는다. */
export function SampleLine({ sample, speciesId }: { sample: Sample; speciesId: string }) {
  return (
    <p className="text-xs text-slate-400">
      <span className="font-mono text-slate-200">{sample.notation}</span>{" "}
      <span className="text-slate-500">({rate(sample.spread_rate)})</span> ·{" "}
      {name(sample.nature)} <span className="text-slate-500">({rate(sample.nature.rate)})</span> ·{" "}
      {sample.item ? (
        <>
          {name(sample.item)} <span className="text-slate-500">({rate(sample.item.rate)})</span>
        </>
      ) : (
        "도구 없음"
      )}{" "}
      · {name(sample.ability)}{" "}
      <span className="text-slate-500">({rate(sample.ability.rate)})</span>
      {sample.form.option_id !== speciesId && (
        <span className="text-slate-500"> · 첫 턴 폼 {name(sample.form)}</span>
      )}
    </p>
  );
}

function AttackList({ title, attacks }: { title: string; attacks: Attack[] }) {
  if (attacks.length === 0) {
    return (
      <div>
        <p className="text-xs font-semibold text-slate-400">{title}</p>
        <p className="text-xs text-slate-500">계산할 공격 기술 없음</p>
      </div>
    );
  }
  return (
    <div>
      <p className="text-xs font-semibold text-slate-400">{title}</p>
      <ul className="space-y-0.5">
        {attacks.map((attack) => (
          <li key={attack.move.option_id} className="text-xs">
            <span className="text-slate-200">{name(attack.move)}</span>{" "}
            <span className="font-mono text-slate-400">
              {attack.min_percent.toFixed(1)}~{attack.max_percent.toFixed(1)}%
            </span>{" "}
            <span className="text-slate-300">{attack.summary}</span>
            {attack.abilities.length > 0 && (
              <span className="text-slate-500">
                {" "}
                [{attack.abilities.map(name).join(", ")}]
              </span>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

function ScenarioRow({ scenario, emphasized }: { scenario: Scenario; emphasized: boolean }) {
  const field = [
    scenario.weather !== "없음" ? `날씨 ${scenario.weather}` : null,
    scenario.terrain !== "없음" ? `필드 ${scenario.terrain}` : null,
  ].filter(Boolean);
  return (
    <div
      className={`space-y-2 rounded border p-3 ${
        emphasized ? "border-amber-500/60 bg-amber-950/20" : "border-slate-800"
      }`}
    >
      <div className="flex flex-wrap items-baseline gap-x-3 text-xs">
        <span className="font-semibold text-slate-200">{scenario.label}</span>
        <span className={ORDER_STYLE[scenario.order]}>
          {ORDER_LABEL[scenario.order]} (나 {scenario.my_speed} / 상대 {scenario.their_speed})
        </span>
        {field.length > 0 && <span className="text-slate-400">{field.join(" · ")}</span>}
        {emphasized && <span className="text-amber-300">실전에서 거의 항상 발동</span>}
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <AttackList title="상대 → 나" attacks={scenario.theirs} />
        <AttackList title="나 → 상대" attacks={scenario.mine} />
      </div>
    </div>
  );
}

export function SampleThreatView({
  threat,
  speciesId,
  expanded,
}: {
  threat: SampleThreat;
  speciesId: string;
  expanded: boolean;
}) {
  const commonly = new Set(threat.commonly_active.map((option) => option.option_id));
  const [base, ...others] = threat.scenarios;
  return (
    <div className="space-y-2">
      <SampleLine sample={threat.sample} speciesId={speciesId} />
      {base && <ScenarioRow scenario={base} emphasized={false} />}
      {expanded &&
        others.map((scenario) => (
          <ScenarioRow
            key={`${scenario.kind}-${scenario.side ?? ""}-${scenario.ability?.option_id ?? ""}`}
            scenario={scenario}
            emphasized={
              scenario.kind === "later_on" &&
              scenario.ability !== null &&
              commonly.has(scenario.ability.option_id)
            }
          />
        ))}
      {!expanded && others.length > 0 && (
        <p className="text-xs text-slate-500">
          다른 상황 {others.length}줄 ({others.map((scenario) => scenario.label).join(", ")})
        </p>
      )}
    </div>
  );
}
