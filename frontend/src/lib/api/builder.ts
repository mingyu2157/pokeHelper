import type { components } from "@/types/api";
import { API_BASE_URL, SERVER_API_BASE_URL } from "./config";

/**
 * 파티 빌더 API (ADR-029 B-1). 타입은 생성된 `src/types/api.ts` 만 참조한다 (CLAUDE.md 6장).
 */
export type BuildIn = components["schemas"]["BuildIn"];
export type SpreadIn = components["schemas"]["SpreadIn"];
export type BuildDefault = components["schemas"]["BuildDefaultOut"];
export type PokemonChoice = components["schemas"]["PokemonChoiceOut"];
export type Choice = components["schemas"]["ChoiceOut"];
export type NatureChoice = components["schemas"]["NatureChoiceOut"];
export type MoveChoice = components["schemas"]["MoveChoiceOut"];
export type StatKey = NonNullable<NatureChoice["raised"]>;
export type SpreadChoice = components["schemas"]["SpreadChoiceOut"];
export type ThreatList = components["schemas"]["ThreatListOut"];
export type ThreatDetail = components["schemas"]["ThreatDetailOut"];
export type OpponentThreat = components["schemas"]["OpponentThreatOut"];
export type SampleThreat = components["schemas"]["SampleThreatOut"];
export type Scenario = components["schemas"]["ScenarioOut"];
export type Attack = components["schemas"]["AttackOut"];
export type Sample = components["schemas"]["SampleOut"];
export type GoalIn = components["schemas"]["GoalIn"];
export type OpponentIn = components["schemas"]["OpponentIn"];
export type CandidateRequest = components["schemas"]["CandidateRequest"];
export type Candidates = components["schemas"]["CandidatesOut"];
export type Candidate = components["schemas"]["CandidateOut"];
export type Closest = components["schemas"]["ClosestOut"];
export type Priority = NonNullable<CandidateRequest["priority"]>;
export type PartyRequest = components["schemas"]["PartyRequest"];
export type PartyReport = components["schemas"]["PartyOut"];
export type Weakness = components["schemas"]["WeaknessOut"];
export type MemberCheck = components["schemas"]["MemberCheckOut"];
export type Teammate = components["schemas"]["TeammateOut"];
export type TeammateSample = components["schemas"]["TeammateSampleOut"];
export type Cover = components["schemas"]["CoverOut"];
export type Outcome = Cover["face"];
export type Order = Cover["face_order"];

export class BuilderUnavailableError extends Error {}

/** 백엔드가 돌려준 오류 문구. 422 는 "불가능한 샘플"이라 사용자에게 그대로 보여준다. */
export class BuildRejectedError extends Error {}

/** 서버 컴포넌트에서 호출한다 — 컨테이너 안 주소를 쓴다 (config.ts 머리말). */
export function fetchBuildDefault(pokemonId: string): Promise<BuildDefault> {
  return getBuildDefault(SERVER_API_BASE_URL, pokemonId);
}

/** 브라우저에서 호출한다 — 파티에 직접 추가할 포켓몬의 기본값. */
export function fetchBuildDefaultInBrowser(pokemonId: string): Promise<BuildDefault> {
  return getBuildDefault(API_BASE_URL, pokemonId);
}

/**
 * 고를 수 있는 포켓몬 전부 (마스터 시드). 메타 순위에 없는 포켓몬도 들어 있다.
 *
 * ★ 서버용과 브라우저용을 한 함수로 합치지 않는다 ★
 * `SERVER_API_BASE_URL` 은 값이 없으면 `http://localhost:8000` 이다. 한 함수 안에서 두 주소를
 * 고르게 하면, 브라우저 컴포넌트가 그 함수를 부르는 순간 서버 주소까지 브라우저 번들에 들어간다
 * — CI 의 "브라우저 번들에 localhost 주소 없음" 검사가 2026-12-12 에 이것을 잡았다 (ADR-024).
 * 서버용 함수는 브라우저 컴포넌트가 부르지 않으므로 번들에서 빠진다.
 */
export function fetchPokemonChoices(): Promise<PokemonChoice[]> {
  return getPokemonChoices(SERVER_API_BASE_URL);
}

/** 브라우저에서 호출한다 — 파티에 직접 추가할 포켓몬 목록. */
export function fetchPokemonChoicesInBrowser(): Promise<PokemonChoice[]> {
  return getPokemonChoices(API_BASE_URL);
}

async function getPokemonChoices(base: string): Promise<PokemonChoice[]> {
  const response = await fetch(`${base}/api/v1/builder/pokemon`, { cache: "no-store" });
  if (!response.ok) {
    throw new Error(`HTTP ${response.status}`);
  }
  const data = (await response.json()) as components["schemas"]["PokemonListOut"];
  return data.pokemon;
}

async function getBuildDefault(base: string, pokemonId: string): Promise<BuildDefault> {
  const response = await fetch(
    `${base}/api/v1/builder/defaults/${encodeURIComponent(pokemonId)}`,
    { cache: "no-store" },
  );
  // 404: 활성 스냅샷이 없음 / 422: 시드에 없는 id 이거나 배틀 전용 폼(메가 등).
  // 어느 쪽이든 이 주소로는 빌더를 열 수 없다. 메타 순위에 없는 것만으로는 막지 않는다.
  if (response.status === 404 || response.status === 422) {
    throw new BuilderUnavailableError(`빌더를 열 수 없는 포켓몬이다 (HTTP ${response.status})`);
  }
  if (!response.ok) {
    throw new Error(`HTTP ${response.status}`);
  }
  return (await response.json()) as BuildDefault;
}

async function postJson<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (response.status === 422 || response.status === 404) {
    const payload = (await response.json().catch(() => null)) as { detail?: unknown } | null;
    const detail = typeof payload?.detail === "string" ? payload.detail : "요청을 처리할 수 없다";
    throw new BuildRejectedError(detail);
  }
  if (response.status === 429) {
    throw new BuildRejectedError("요청이 너무 많습니다. 잠시 뒤 다시 시도해 주세요.");
  }
  if (!response.ok) {
    throw new Error(`HTTP ${response.status}`);
  }
  return (await response.json()) as T;
}

/** 브라우저에서 호출한다. */
export function postThreats(build: BuildIn): Promise<ThreatList> {
  return postJson<ThreatList>("/api/v1/builder/threats", { build });
}

export function postThreatDetail(build: BuildIn, opponentId: string): Promise<ThreatDetail> {
  return postJson<ThreatDetail>(
    `/api/v1/builder/threats/${encodeURIComponent(opponentId)}`,
    { build },
  );
}

/** 목표를 만족하는 내 샘플 후보 (ADR-032). 브라우저에서 호출한다. */
export function postCandidates(request: CandidateRequest): Promise<Candidates> {
  return postJson<Candidates>("/api/v1/builder/candidates", request);
}

/** 파티 약점과 동료 후보 (ADR-029 B-3). 브라우저에서 호출한다. */
/**
 * `signal` 로 취소하면 브라우저가 기다림을 멈춘다. 서버에서 이미 시작한 계산은 끝까지 돈다 —
 * 그래서 호출하는 쪽이 연달아 바뀐 파티를 모아서 마지막 것만 보낸다 (party-panel).
 */
export function postParty(members: BuildIn[], signal?: AbortSignal): Promise<PartyReport> {
  return postJson<PartyReport>("/api/v1/builder/party", { members, format: "Singles" }, signal);
}

/** HABCDS 표기 (CLAUDE.md 4장). 백엔드 `_notation` 과 같은 순서다. */
export function notation(spread: SpreadIn): string {
  const parts: [string, number | undefined][] = [
    ["H", spread.hp],
    ["A", spread.attack],
    ["B", spread.defense],
    ["C", spread.sp_attack],
    ["D", spread.sp_defense],
    ["S", spread.speed],
  ];
  return parts.map(([letter, value]) => (value ? `${letter}${value}` : "")).join("") || "-";
}
