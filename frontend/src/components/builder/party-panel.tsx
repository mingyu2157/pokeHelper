"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";

import { Attributions } from "@/components/attribution";
import {
  BuildRejectedError,
  postParty,
  type Cover,
  type MemberCheck,
  type PartyReport,
  type Sample,
  type Teammate,
  type TeammateSample,
  type Weakness,
} from "@/lib/api/builder";

import { DirectAdd } from "./direct-add";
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
 * 파티 약점과 채울 후보를 한 화면에 (ADR-029 B-3, ADR-033, 2026-12-12 사용자 결정).
 *
 * 왼쪽은 약점 요약표, 오른쪽은 채울 후보 — 우리가 추천하는 동료와 사용자가 직접 고르는
 * 포켓몬을 나란히 둔다. 파티를 바꾸면 그 파티로 바로 다시 분석한다.
 *
 * 약점·이김/짐·교체 판정은 전부 백엔드 엔진이 만든 값을 그대로 띄운다 (CLAUDE.md 1-1).
 * 이 화면은 숫자를 만들지 않는다.
 */

/**
 * 파티를 바꾼 뒤 이만큼 더 바뀌지 않으면 분석을 보낸다.
 *
 * 브라우저에서 요청을 취소해도 서버는 이미 시작한 계산을 끝까지 한다. 연달아 넣을 때마다
 * 보내면 계산이 서버에 쌓여, 운영에서 60초를 넘겨 504 가 났다 (2026-12-13).
 */
const PARTY_SETTLE_MS = 700;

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
  // 파티를 연달아 바꾸면 요청이 겹친다. 마지막에 바꾼 파티의 응답만 화면에 둔다.
  const latest = useRef(0);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const inflight = useRef<AbortController | null>(null);
  const inParty = party.has(current.build.pokemon_id);

  useEffect(
    () => () => {
      if (timer.current !== null) clearTimeout(timer.current);
      inflight.current?.abort();
    },
    [],
  );

  /**
   * 파티를 바꿨을 때는 바로 보내지 않는다. `PARTY_SETTLE_MS` 동안 또 바뀌면 이전 것은 보내지 않는다.
   * 분석 버튼은 사용자가 직접 누른 것이라 기다리지 않는다 (`wait = 0`).
   */
  function analyze(members: PartyMember[], wait = PARTY_SETTLE_MS) {
    const ticket = ++latest.current;
    if (timer.current !== null) clearTimeout(timer.current);
    timer.current = null;
    inflight.current?.abort();
    inflight.current = null;
    if (members.length === 0) {
      setState({ kind: "idle" });
      return;
    }
    setState({ kind: "loading" });
    timer.current = setTimeout(() => {
      timer.current = null;
      void send(members, ticket);
    }, wait);
  }

  async function send(members: PartyMember[], ticket: number) {
    const controller = new AbortController();
    inflight.current = controller;
    try {
      const builds = members.map((member) => member.build);
      const data = await postParty(builds, controller.signal);
      if (ticket === latest.current) setState({ kind: "ok", data, members });
    } catch (error) {
      // 취소한 요청(AbortError)도 여기로 온다. 이미 새 파티가 있으니 조용히 버린다.
      if (ticket !== latest.current) return;
      const message =
        error instanceof BuildRejectedError
          ? error.message
          : error instanceof Error
            ? `계산 실패: ${error.message}`
            : "알 수 없는 오류";
      setState({ kind: "error", message });
    } finally {
      if (inflight.current === controller) inflight.current = null;
    }
  }

  function put(member: PartyMember) {
    analyze(party.put(member));
  }

  function remove(index: number) {
    analyze(party.remove(index));
  }

  const report = state.kind === "ok" ? state : null;

  return (
    <section className="space-y-5 rounded-xl border border-violet-900 bg-slate-900 p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <h2 className="text-base font-semibold text-slate-100">
            파티 {party.members.length}/{PARTY_LIMIT}
          </h2>
          <p className="text-xs text-slate-500">
            이 브라우저에만 저장됩니다. 파티를 바꾸면 약점을 바로 다시 분석합니다.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            className="rounded border border-violet-700 px-3 py-2 text-xs text-violet-200 hover:bg-violet-950 disabled:opacity-40"
            disabled={!inParty && party.full}
            onClick={() => put(current)}
          >
            {inParty ? "파티의 이 포켓몬을 지금 샘플로 바꾸기" : "지금 샘플을 파티에 넣기"}
          </button>
          <button
            type="button"
            className="rounded bg-violet-700 px-4 py-2 text-sm font-semibold text-white hover:bg-violet-600 disabled:opacity-40"
            disabled={party.members.length === 0 || state.kind === "loading"}
            onClick={() => analyze(party.members, 0)}
          >
            {state.kind === "loading" ? "분석 중…" : report ? "다시 분석" : "파티 약점 분석"}
          </button>
        </div>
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
                onClick={() => remove(index)}
              >
                빼기
              </button>
            </li>
          ))}
        </ol>
      )}

      {state.kind === "error" && <p className="text-sm text-rose-400">{state.message}</p>}

      <div className="grid gap-5 border-t border-slate-800 pt-4 lg:grid-cols-2">
        <WeaknessColumn state={state} />
        <FillColumn
          report={report?.data ?? null}
          loading={state.kind === "loading"}
          full={party.full}
          has={party.has}
          members={party.members}
          onAdd={put}
        />
      </div>

      {report && (
        <>
          <Assumptions items={report.data.assumptions} />
          <Attributions
            attributions={report.data.attributions}
            collectedAt={report.data.snapshot.collected_at}
            className="border-t border-slate-800 pt-4"
          />
        </>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------
// 왼쪽 — 약점 요약표
// ---------------------------------------------------------------------------

function WeaknessColumn({ state }: { state: State }) {
  if (state.kind !== "ok") {
    return (
      <div className="space-y-2">
        <h3 className="text-base font-semibold text-slate-100">약점</h3>
        <p className="text-xs text-slate-500">
          {state.kind === "loading"
            ? "분석 중…"
            : "파티에 포켓몬을 넣으면 메타 상위 포켓몬 중 약점을 찾습니다."}
        </p>
      </div>
    );
  }
  const { data, members } = state;
  const targets = new Set(data.targets);
  return (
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
        <>
          <p className="text-xs text-slate-500">
            ★ 는 오른쪽 추천 동료가 받아주려는 약점입니다. 줄을 누르면 파티원별 판정이 펼쳐집니다.
          </p>
          <ol className="divide-y divide-slate-800 rounded-lg border border-slate-800">
            {data.weaknesses.map((weakness) => (
              <WeaknessRow
                key={weakness.pokemon_id}
                weakness={weakness}
                members={members}
                target={targets.has(weakness.pokemon_id)}
              />
            ))}
          </ol>
        </>
      )}
    </div>
  );
}

function WeaknessRow({
  weakness,
  members,
  target,
}: {
  weakness: Weakness;
  members: PartyMember[];
  target: boolean;
}) {
  return (
    <li className="text-sm">
      <details>
        <summary className="flex cursor-pointer flex-wrap items-baseline gap-2 px-3 py-2 hover:bg-slate-900">
          <span className="w-3 text-violet-300">{target ? "★" : ""}</span>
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
        </summary>
        <div className="space-y-2 px-3 pb-3">
          <p className="text-xs text-slate-500">
            대표 샘플: <SampleView sample={weakness.sample} />
          </p>
          <ul className="grid gap-2">
            {weakness.checks.map((check) => (
              <MemberRow key={check.member} check={check} member={members[check.member]} />
            ))}
          </ul>
        </div>
      </details>
    </li>
  );
}

/**
 * 파티원 한 명의 판정 — 표가 아니라 세 줄로 쌓는다 (2026-12-12 사용자 피드백).
 * 화면을 반으로 나눈 칸에 5열 표를 두면 열이 좁아져 이름이 한 글자씩 꺾였다.
 */
function MemberRow({ check, member }: { check: MemberCheck; member: PartyMember | undefined }) {
  return (
    <li className="space-y-1 rounded-md border border-slate-800 bg-slate-950/40 p-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold whitespace-nowrap text-slate-200">
          <Name name={member?.name ?? null} />
        </span>
        <OutcomeBadge outcome={check.outcome} />
        {check.walled && <span className="text-xs whitespace-nowrap text-amber-300">돌파 불가</span>}
        <span className={`text-xs whitespace-nowrap ${ORDER_STYLE[check.order]}`}>
          {ORDER_TEXT[check.order]}
        </span>
      </div>
      <p className="text-slate-400">
        <span className="mr-1 text-xs text-slate-500">내</span>
        <AttackSummary attack={check.mine} />
      </p>
      <p className="text-slate-400">
        <span className="mr-1 text-xs text-slate-500">상대</span>
        <AttackSummary attack={check.theirs} />
      </p>
    </li>
  );
}

// ---------------------------------------------------------------------------
// 오른쪽 — 채울 후보 (추천 동료 + 직접 고르기)
// ---------------------------------------------------------------------------

function FillColumn({
  report,
  loading,
  full,
  has,
  members,
  onAdd,
}: {
  report: PartyReport | null;
  loading: boolean;
  full: boolean;
  has: (pokemonId: string) => boolean;
  members: PartyMember[];
  onAdd: (member: PartyMember) => void;
}) {
  if (full) {
    return (
      <div className="space-y-2">
        <h3 className="text-base font-semibold text-slate-100">채울 후보</h3>
        <p className="text-xs text-slate-400">
          파티가 {PARTY_LIMIT}마리로 꽉 찼습니다. 바꾸려면 위 파티 목록에서 먼저 빼세요.
        </p>
      </div>
    );
  }
  return (
    <div className="space-y-5">
      {/* 직접 고르기를 위에 둔다 — 추천 목록이 길어 아래에 있으면 찾기 어렵다 (2026-12-12 사용자 피드백). */}
      <div className="space-y-2">
        <h3 className="text-base font-semibold text-slate-100">직접 고르기</h3>
        <p className="text-xs text-slate-500">
          메타 순위에 없는 포켓몬도 고를 수 있습니다. 샘플을 짠 뒤 파티에 넣으면 약점을 다시
          분석합니다.
        </p>
        <DirectAdd has={has} onAdd={onAdd} />
      </div>
      <div className="space-y-2 border-t border-slate-800 pt-4">
        <h3 className="text-base font-semibold text-slate-100">추천 동료</h3>
        <RecommendedList
          report={report}
          loading={loading}
          has={has}
          members={members}
          onAdd={onAdd}
        />
      </div>
    </div>
  );
}

/**
 * 이 샘플의 도구를 이미 지닌 파티원 (2026-12-12 사용자 요청: 겹치면 경고).
 *
 * 같은 포켓몬은 빼고 센다 — 넣으면 그 자리를 바꾸므로 겹치는 게 아니다.
 * 게임 규칙을 단정하지 않고 "겹친다"는 사실만 알린다.
 */
function itemClashes(sample: Sample, pokemonId: string, members: PartyMember[]): string[] {
  const item = sample.item?.option_id;
  if (!item) return [];
  return members
    .filter((m) => m.build.item === item && m.build.pokemon_id !== pokemonId)
    .map((m) => m.name ?? m.build.pokemon_id);
}

function ItemClash({ sample, names }: { sample: Sample; names: string[] }) {
  if (names.length === 0 || !sample.item) return null;
  return (
    <p className="text-xs text-amber-300">
      ⚠ 파티의 {names.join(", ")}와(과) 도구({optionName(sample.item)})가 겹칩니다.
    </p>
  );
}

function RecommendedList({
  report,
  loading,
  has,
  members,
  onAdd,
}: {
  report: PartyReport | null;
  loading: boolean;
  has: (pokemonId: string) => boolean;
  members: PartyMember[];
  onAdd: (member: PartyMember) => void;
}) {
  if (report === null) {
    return (
      <p className="text-xs text-slate-500">
        {loading ? "분석 중…" : "약점을 분석하면 그 약점을 받아주는 동료를 추천합니다."}
      </p>
    );
  }
  if (report.targets.length === 0) {
    return <p className="text-xs text-slate-400">받아줄 약점이 없어 추천하지 않았습니다.</p>;
  }
  if (report.teammates.length === 0) {
    return (
      <p className="text-xs text-slate-400">
        약점을 하나라도 받아주는 동료 후보가 메타 상위에 없습니다. 아래에서 직접 골라 보세요.
      </p>
    );
  }
  const names = new Map(report.weaknesses.map((w) => [w.pokemon_id, w.name_ko]));
  return (
    <>
      <p className="text-xs text-slate-500">
        ★ 약점 {report.targets.length}종을 첫 턴 대면이나 교체로 이기는 수가 많은 순입니다.
      </p>
      <ol className="space-y-2">
        {report.teammates.map((mate) => (
          <TeammateCard
            key={mate.pokemon_id}
            mate={mate}
            names={names}
            total={report.targets.length}
            replacing={has(mate.pokemon_id)}
            members={members}
            onAdd={(judged) =>
              onAdd({ build: judged.build, name: mate.name_ko, summary: sampleText(judged.sample) })
            }
          />
        ))}
      </ol>
    </>
  );
}

/** 대표 샘플과 다른 샘플이 같은 모양으로 보이도록 — 판정 숫자와 약점별 판정. */
type Judged = Pick<
  TeammateSample,
  "sample" | "build" | "covered" | "switch_wins" | "face_wins" | "covers"
>;

function JudgedSample({
  judged,
  pokemonId,
  names,
  total,
  members,
  action,
}: {
  judged: Judged;
  pokemonId: string;
  names: Map<string, string | null>;
  total: number;
  members: PartyMember[];
  action: ReactNode;
}) {
  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="text-xs text-slate-300">
          약점 {judged.covered}/{total} 받음 (교체 {judged.switch_wins} · 대면 {judged.face_wins})
        </span>
        {action}
      </div>
      <p className="text-xs text-slate-500">
        샘플: <SampleView sample={judged.sample} />
      </p>
      <ItemClash sample={judged.sample} names={itemClashes(judged.sample, pokemonId, members)} />
      <details>
        <summary className="cursor-pointer text-xs text-slate-400 hover:text-slate-200">
          약점별 판정 자세히
        </summary>
        <ul className="mt-2 grid gap-2">
          {judged.covers.map((cover) => (
            <CoverRow key={cover.weakness} cover={cover} name={names.get(cover.weakness) ?? null} />
          ))}
        </ul>
      </details>
    </div>
  );
}

function TeammateCard({
  mate,
  names,
  total,
  replacing,
  members,
  onAdd,
}: {
  mate: Teammate;
  names: Map<string, string | null>;
  total: number;
  replacing: boolean;
  members: PartyMember[];
  onAdd: (judged: Judged) => void;
}) {
  const [showOthers, setShowOthers] = useState(false);
  const clashes = itemClashes(mate.sample, mate.pokemon_id, members).length > 0;
  const clean = mate.alternatives.filter(
    (alt) => itemClashes(alt.sample, mate.pokemon_id, members).length === 0,
  ).length;
  const addButton = (judged: Judged) => (
    <button
      type="button"
      className="rounded border border-violet-700 px-2 py-1 text-xs text-violet-200 hover:bg-violet-950"
      onClick={() => onAdd(judged)}
    >
      {replacing ? "이 샘플로 바꾸기" : "파티에 넣기"}
    </button>
  );
  return (
    <li className="space-y-2 rounded-lg border border-slate-800 bg-slate-900/60 p-3 text-sm">
      <div className="flex flex-wrap items-baseline gap-2">
        <span className="font-semibold">
          <Name name={mate.name_ko} />
        </span>
        <span className="text-xs text-slate-500">메타 {mate.rank ?? "-"}위</span>
      </div>
      <JudgedSample
        judged={mate}
        pokemonId={mate.pokemon_id}
        names={names}
        total={total}
        members={members}
        action={addButton(mate)}
      />
      {mate.alternatives.length > 0 && (
        <div className="space-y-2">
          <button
            type="button"
            className="text-xs text-sky-400 hover:text-sky-300"
            onClick={() => setShowOthers((open) => !open)}
          >
            {showOthers ? "다른 샘플 접기" : `다른 샘플 보기 (${mate.alternatives.length})`}
            {clashes && clean > 0 && !showOthers && (
              <span className="ml-1 text-amber-300">· 도구가 안 겹치는 샘플 {clean}개</span>
            )}
          </button>
          {showOthers && (
            <ol className="space-y-2 border-l border-slate-800 pl-3">
              {mate.alternatives.map((alt, index) => (
                <li key={index} className="rounded-md border border-slate-800 bg-slate-950/40 p-2">
                  <JudgedSample
                    judged={alt}
                    pokemonId={mate.pokemon_id}
                    names={names}
                    total={total}
                    members={members}
                    action={addButton(alt)}
                  />
                </li>
              ))}
            </ol>
          )}
        </div>
      )}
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
        <span className="text-xs text-slate-400">남은 체력 {cover.remaining_percent}%</span>
      </div>
      <p className="pl-12 text-slate-400">
        받는 기술 <AttackSummary attack={cover.hit} />
        {cover.remaining_percent > 0 && (
          <>
            <br />
            다음 턴{" "}
            <span className={ORDER_STYLE[cover.duel_order]}>{ORDER_TEXT[cover.duel_order]}</span>{" "}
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
