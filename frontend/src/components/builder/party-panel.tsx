"use client";

import { useState } from "react";

import { Attributions } from "@/components/attribution";
import {
  BuildRejectedError,
  postParty,
  type Attack,
  type Cover,
  type MemberCheck,
  type Order,
  type Outcome,
  type PartyReport,
  type Sample,
  type Teammate,
  type Weakness,
} from "@/lib/api/builder";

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

const OUTCOME_TEXT: Record<Outcome, string> = { win: "이김", lose: "짐", contested: "갈림" };
const OUTCOME_CLASS: Record<Outcome, string> = {
  win: "text-emerald-400",
  lose: "text-rose-400",
  contested: "text-amber-300",
};
const ORDER_TEXT: Record<Order, string> = {
  faster: "내가 먼저",
  slower: "상대가 먼저",
  tie: "동속",
};

function attackText(attack: Attack | null): string {
  if (attack === null) return "공격 기술 없음";
  return `${attack.move.name_ko ?? attack.move.option_id} ${attack.max_percent}% · ${attack.summary}`;
}

function sampleText(sample: Sample): string {
  const parts = [
    sample.notation,
    sample.nature.name_ko ?? sample.nature.option_id,
    sample.form.name_ko ?? sample.form.option_id,
  ];
  const item = sample.item ? ` @${sample.item.name_ko ?? sample.item.option_id}` : "";
  return `${parts.join(" ")}${item} (${sample.ability.name_ko ?? sample.ability.option_id})`;
}

function OutcomeBadge({ outcome }: { outcome: Outcome }) {
  return <span className={`font-semibold ${OUTCOME_CLASS[outcome]}`}>{OUTCOME_TEXT[outcome]}</span>;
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
    <section className="space-y-4 rounded-lg border border-violet-900 bg-slate-900 p-5">
      <div className="space-y-1">
        <h2 className="text-sm font-semibold text-slate-200">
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
        <h3 className="text-sm font-semibold text-slate-200">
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
          <h3 className="text-sm font-semibold text-slate-200">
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
    <li className="space-y-1 rounded border border-slate-800 p-3 text-xs">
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
      <p className="text-slate-500">대표 샘플: {sampleText(weakness.sample)}</p>
      <ul className="space-y-0.5">
        {weakness.checks.map((check) => (
          <MemberRow key={check.member} check={check} member={members[check.member]} />
        ))}
      </ul>
    </li>
  );
}

function MemberRow({ check, member }: { check: MemberCheck; member: PartyMember | undefined }) {
  return (
    <li>
      <span className="text-slate-300">
        <Name name={member?.name ?? null} />
      </span>{" "}
      <OutcomeBadge outcome={check.outcome} />
      {check.walled && <span className="text-amber-300"> · 돌파 불가</span>}
      <span className="text-slate-400">
        {" "}
        · {ORDER_TEXT[check.order]} · 내 {attackText(check.mine)} · 상대 {attackText(check.theirs)}
      </span>
    </li>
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
    <li className="space-y-2 rounded border border-slate-800 p-3 text-xs">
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
      <p className="text-slate-500">샘플: {sampleText(mate.sample)}</p>
      <ul className="space-y-1">
        {mate.covers.map((cover) => (
          <CoverRow key={cover.weakness} cover={cover} name={names.get(cover.weakness) ?? null} />
        ))}
      </ul>
    </li>
  );
}

function CoverRow({ cover, name }: { cover: Cover; name: string | null }) {
  return (
    <li className="space-y-0.5 border-l border-slate-800 pl-2">
      <p className="text-slate-300">
        <Name name={name} />
      </p>
      <p className="text-slate-400">
        대면 <OutcomeBadge outcome={cover.face} /> · {ORDER_TEXT[cover.face_order]} · 내{" "}
        {attackText(cover.face_mine)} · 상대 {attackText(cover.face_theirs)}
      </p>
      <p className="text-slate-400">
        교체 <OutcomeBadge outcome={cover.switch_in} /> · 받는 기술 {attackText(cover.hit)} → 남은
        HP {cover.remaining_percent}%
        {cover.remaining_percent > 0 && (
          <>
            {" "}
            · 다음 턴 {ORDER_TEXT[cover.duel_order]} · 내 {attackText(cover.duel_mine)} · 상대{" "}
            {attackText(cover.duel_theirs)}
          </>
        )}
      </p>
    </li>
  );
}
