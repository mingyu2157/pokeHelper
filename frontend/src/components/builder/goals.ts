import type { GoalIn, OpponentIn, Sample } from "@/lib/api/builder";

/**
 * 위협 목록에서 고른 목표 한 건 (ADR-032). 상대는 **샘플 한 줄** 이다 (2026-12-10 사용자 결정).
 *
 * `label` 은 목록에 띄우는 미리보기일 뿐이다. 후보 응답의 목표 이름은 백엔드가 다시 만든다.
 */
export type GoalDraft = {
  key: string;
  label: string;
  goal: GoalIn;
};

export type GoalKind = GoalIn["kind"];

function nameOf(option: { name_ko: string | null; option_id: string }): string {
  return option.name_ko ?? option.option_id;
}

export function opponentOf(sample: Sample, speciesId: string): OpponentIn {
  return {
    pokemon_id: speciesId,
    ability: sample.ability.option_id,
    nature: sample.nature.option_id,
    item: sample.item?.option_id ?? null,
    spread: sample.points,
  };
}

export function draftGoal(
  kind: GoalKind,
  sample: Sample,
  speciesId: string,
  move: { option_id: string; name_ko: string | null } | null,
): GoalDraft {
  const who = `${sample.notation} ${nameOf(sample.nature)} ${nameOf(sample.form)}${
    sample.item ? `@${nameOf(sample.item)}` : ""
  }`;
  const what =
    kind === "outspeed"
      ? "추월"
      : kind === "survive"
        ? `${move ? nameOf(move) : ""} 버팀`
        : `${move ? nameOf(move) : ""} 확정타`;
  const key = [
    kind,
    speciesId,
    sample.notation,
    sample.nature.option_id,
    sample.item?.option_id ?? "",
    sample.ability.option_id,
    move?.option_id ?? "",
  ].join("|");
  return {
    key,
    label: `${who} — ${what}`,
    goal: {
      kind,
      opponent: opponentOf(sample, speciesId),
      move: move?.option_id ?? null,
      hits: kind === "knockout" ? 2 : 1,
    },
  };
}
