"use client";

import { useState } from "react";

import { Attributions } from "@/components/attribution";
import {
  BuildRejectedError,
  postParty,
  type Cover,
  type MemberCheck,
  type PartyReport,
  type Sample,
  type Teammate,
  type Weakness,
} from "@/lib/api/builder";

import {
  Assumptions,
  AttackSummary,
  NatureName,
  ORDER_STYLE,
  ORDER_TEXT,
  OutcomeBadge,
  optionName,
} from "./labels";
import { PARTY_LIMIT, useParty, type PartyMember } from "./party";

/**
 * 파티 약점과 동료 후보 (ADR-029 B-3, ADR-033).
 *
 * 약점·이김/짐·교체 판정은 전부 백엔드 엔진이 만든 값을 그대로 띄운다 (CLAUDE.md 1-1).
 * 이 화면은 숫자를 만들지 않는다.
 */

type State =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "ok"; data: PartyReport; members: PartyMember[] }
  | { kind: "error"; message: string };

/** 파티 목록에 저장하는 요약 문자열. */
function sampleText(sample: Sample): string {
  const item = sample.item ? ` @${optionName(sample.item)}` : "";
  return `${sample.notation} ${optionName(sample.nature)}${item} (${optionName(sample.ability)})`;
}

function SampleView({ sample }: { sample: Sample }) {
  return (
    <span className="text-slate-300">
      <span className="font-mono text-sky-200">{sample.notation}</span>{" "}
      <NatureName option={sample.nature} /> {optionName(sample.form)}
      {sample.item ? ` @${optionName(sample.item)}` : ""} ({optionName(sample.ability)})
    </span>
  );
}

function Name({ name }: { name: string | null }) {
  return name === null ? <span className="text-amber-400">이름 미매핑</span> : <>{name}</>;
}

export function PartyPanel({ current }: { current: PartyMember }) {
  const party = useParty();
  const [state, setState] = useState<State>({ kind: "idle" });
  const inParty = party.has(current.build.pokemon_id);

  async function analyze() {
    const sent = party.members;
    setState({ kind: "loading" });
    try {
      const data = await postParty(sent.map((member) => member.build));
      setState({ kind: "ok", data, members: sent });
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
    <section className="space-y-5 rounded-xl border border-violet-900 bg-slate-900 p-5">
      <div className="space-y-1">
        <h2 className="text-base font-semibold text-slate-100">
          파티 {party.members.length}/{PARTY_LIMIT}
        </h2>
        <p className="text-xs text-slate-500">
          이 브라우저에만 저장됩니다. 다른 포켓몬의 빌더로 옮겨 가도 유지됩니다.
        </p>
      </div>

      {party.members.length === 0 ? (
        <p className="text-xs text-slate-500">아직 파티가 비어 있습니다.</p>
      ) : (
        <ol className="space-y-1 text-sm">
          {party.members.map((member, index) => (
            <li key={member.build.pokemon_id} className="flex flex-wrap items-baseline gap-2">
              <span className="text-slate-500">{index + 1}.</span>
              <span className="font-semibold">
                <Name name={member.name} />
              </span>
              <span className="text-xs text-slate-400">{member.summary}</span>
              <button
                type="button"
                className="text-xs text-slate-500 hover:text-rose-300"
                onClick={() => party.remove(index)}
              >
                빼기
              </button>
            </li>
          ))}
        </ol>
      )}

      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          className="rounded border border-violet-700 px-3 py-2 text-xs text-violet-200 hover:bg-violet-950 disabled:opacity-40"
          disabled={!inParty && party.full}
          onClick={() => party.put(current)}
        >
          {inParty ? "파티의 이 포켓몬을 지금 샘플로 바꾸기" : "지금 샘플을 파티에 넣기"}
        </button>
        <button
          type="button"
          className="rounded bg-violet-700 px-4 py-2 text-sm font-semibold text-white hover:bg-violet-600 disabled:opacity-40"
          disabled={party.members.length === 0 || state.kind === "loading"}
          onClick={analyze}
        >
          {state.kind === "loading" ? "분석 중…" : "파티 약점 분석"}
        </button>
      </div>

      {state.kind === "error" && <p className="text-sm text-rose-400">{state.message}</p>}
      {state.kind === "ok" && (
        <Report
          data={state.data}
          members={state.members}
          canAdd={(mate) => party.has(mate.pokemon_id) || !party.full}
          onAdd={(mate) =>
            party.put({ build: mate.build, name: mate.name_ko, summary: sampleText(mate.sample) })
          }
        />
      )}
    </section>
  );
}

function Report({
  data,
  members,
  canAdd,
  onAdd,
}: {
  data: PartyReport;
  members: PartyMember[];
  canAdd: (mate: Teammate) => boolean;
  onAdd: (mate: Teammate) => void;
}) {
  const names = new Map(data.weaknesses.map((w) => [w.pokemon_id, w.name_ko]));
  const targets = new Set(data.targets);
  return (
    <div className="space-y-5 border-t border-slate-800 pt-4">
      <div className="space-y-2">
        <h3 className="text-base font-semibold text-slate-100">
          약점 {data.weaknesses.length}종{" "}
          <span className="text-xs font-normal text-slate-500">
            (메타 상위 {data.opponents_checked}종 중)
          </span>
        </h3>
        {data.weaknesses.length === 0 ? (
          <p className="text-xs text-slate-400">
            메타 상위 {data.opponents_checked}종 모두 확실히 이기는 파티원이 있고, 2타 안에 잡는
            파티원이 있습니다.
          </p>
        ) : (
          <ol className="space-y-2">
            {data.weaknesses.map((weakness) => (
              <WeaknessCard
                key={weakness.pokemon_id}
                weakness={weakness}
                members={members}
                target={targets.has(weakness.pokemon_id)}
              />
            ))}
          </ol>
        )}
      </div>

      {data.targets.length > 0 && (
        <div className="space-y-2">
          <h3 className="text-base font-semibold text-slate-100">
            동료 후보 {data.teammates.length}종
          </h3>
          <p className="text-xs text-slate-500">
            ★ 표시한 약점 {data.targets.length}종을 첫 턴 대면이나 교체로 이기는 수가 많은 순입니다.
          </p>
          {data.teammates.length === 0 ? (
            <p className="text-xs text-slate-400">
              {members.length >= PARTY_LIMIT
                ? "파티가 꽉 차 동료 후보를 찾지 않았습니다."
                : "약점을 하나라도 받아주는 동료 후보가 메타 상위에 없습니다."}
            </p>
          ) : (
            <ol className="space-y-3">
              {data.teammates.map((mate) => (
                <TeammateCard
                  key={mate.pokemon_id}
                  mate={mate}
                  names={names}
                  total={data.targets.length}
                  canAdd={canAdd(mate)}
                  onAdd={() => onAdd(mate)}
                />
              ))}
            </ol>
          )}
        </div>
      )}

      <Assumptions items={data.assumptions} />
      <Attributions
        attributions={data.attributions}
        collectedAt={data.snapshot.collected_at}
        className="border-t border-slate-800 pt-4"
      />
    </div>
  );
}

function WeaknessCard({
  weakness,
  members,
  target,
}: {
  weakness: Weakness;
  members: PartyMember[];
  target: boolean;
}) {
  return (
    <li className="space-y-2 rounded-lg border border-slate-800 bg-slate-900/60 p-4 text-sm">
      <div className="flex flex-wrap items-baseline gap-2 text-sm">
        {target && <span className="text-violet-300">★</span>}
        <span className="font-semibold">
          <Name name={weakness.name_ko} />
        </span>
        <span className="text-xs text-slate-500">메타 {weakness.rank ?? "-"}위</span>
        {weakness.face && (
          <span className="rounded bg-rose-950 px-1.5 text-xs text-rose-300">대면 약점</span>
        )}
        {weakness.wall && (
          <span className="rounded bg-amber-950 px-1.5 text-xs text-amber-300">돌파 약점</span>
        )}
      </div>
      <p className="text-slate-500">
        대표 샘플: <SampleView sample={weakness.sample} />
      </p>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-slate-800 text-left text-xs text-slate-500">
              <th className="py-1 font-normal">파티원</th>
              <th className="py-1 font-normal">판정</th>
              <th className="py-1 font-normal">순서</th>
              <th className="py-1 font-normal">내 가장 빠른 확정타</th>
              <th className="py-1 font-normal">상대 가장 빠른 확정타</th>
            </tr>
          </thead>
          <tbody>
            {weakness.checks.map((check) => (
              <MemberRow key={check.member} check={check} member={members[check.member]} />
            ))}
          </tbody>
        </table>
      </div>
    </li>
  );
}

function MemberRow({ check, member }: { check: MemberCheck; member: PartyMember | undefined }) {
  return (
    <tr className="border-b border-slate-900 align-top">
      <td className="py-1.5 pr-3 font-semibold text-slate-200">
        <Name name={member?.name ?? null} />
      </td>
      <td className="py-1.5 pr-3">
        <OutcomeBadge outcome={check.outcome} />
        {check.walled && <span className="ml-1 text-xs text-amber-300">돌파 불가</span>}
      </td>
      <td className={`py-1.5 pr-3 ${ORDER_STYLE[check.order]}`}>{ORDER_TEXT[check.order]}</td>
      <td className="py-1.5 pr-3">
        <AttackSummary attack={check.mine} />
      </td>
      <td className="py-1.5">
        <AttackSummary attack={check.theirs} />
      </td>
    </tr>
  );
}

function TeammateCard({
  mate,
  names,
  total,
  canAdd,
  onAdd,
}: {
  mate: Teammate;
  names: Map<string, string | null>;
  total: number;
  canAdd: boolean;
  onAdd: () => void;
}) {
  return (
    <li className="space-y-3 rounded-lg border border-slate-800 bg-slate-900/60 p-4 text-sm">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div className="flex flex-wrap items-baseline gap-2 text-sm">
          <span className="font-semibold">
            <Name name={mate.name_ko} />
          </span>
          <span className="text-xs text-slate-500">메타 {mate.rank ?? "-"}위</span>
          <span className="text-xs text-slate-300">
            약점 {mate.covered}/{total} 받음 (교체 {mate.switch_wins} · 대면 {mate.face_wins})
          </span>
        </div>
        <button
          type="button"
          className="rounded border border-violet-700 px-2 py-1 text-violet-200 hover:bg-violet-950 disabled:opacity-40"
          disabled={!canAdd}
          onClick={onAdd}
        >
          파티에 넣기
        </button>
      </div>
      <p className="text-slate-500">
        샘플: <SampleView sample={mate.sample} />
      </p>
      <ul className="grid gap-2 md:grid-cols-2">
        {mate.covers.map((cover) => (
          <CoverRow key={cover.weakness} cover={cover} name={names.get(cover.weakness) ?? null} />
        ))}
      </ul>
    </li>
  );
}

function CoverRow({ cover, name }: { cover: Cover; name: string | null }) {
  return (
    <li className="space-y-1.5 rounded-md border border-slate-800 bg-slate-950/40 p-3">
      <p className="font-semibold text-slate-200">
        <Name name={name} />
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <span className="w-10 text-xs text-slate-500">대면</span>
        <OutcomeBadge outcome={cover.face} />
        <span className={`text-xs ${ORDER_STYLE[cover.face_order]}`}>
          {ORDER_TEXT[cover.face_order]}
        </span>
      </div>
      <p className="pl-12 text-slate-400">
        내 <AttackSummary attack={cover.face_mine} />
        <br />
        상대 <AttackSummary attack={cover.face_theirs} />
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <span className="w-10 text-xs text-slate-500">교체</span>
        <OutcomeBadge outcome={cover.switch_in} />
        <span className="text-xs text-slate-400">
          남은 체력 {cover.remaining_percent}%
        </span>
      </div>
      <p className="pl-12 text-slate-400">
        받는 기술 <AttackSummary attack={cover.hit} />
        {cover.remaining_percent > 0 && (
          <>
            <br />
            다음 턴 <span className={ORDER_STYLE[cover.duel_order]}>{ORDER_TEXT[cover.duel_order]}</span>{" "}
            · 내 <AttackSummary attack={cover.duel_mine} />
            <br />
            상대 <AttackSummary attack={cover.duel_theirs} />{" "}
            <span className="text-xs text-slate-500">(남은 체력 기준)</span>
          </>
        )}
      </p>
    </li>
  );
}
