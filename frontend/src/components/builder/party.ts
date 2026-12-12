"use client";

import { useSyncExternalStore } from "react";

import type { BuildIn } from "@/lib/api/builder";

/**
 * 파티 — 브라우저 저장소에만 둔다 (ADR-029 B-3, 2026-12-10 사용자 결정).
 *
 * 다른 포켓몬의 빌더로 옮겨 가도 유지된다. DB 저장·공유 링크는 B-4 범위다.
 * 저장한 값은 요청 모양(BuildIn) 그대로이고, 검증은 백엔드가 계산할 때 한다.
 */

// 표시 보조용. 백엔드 스키마의 MAX_PARTY 와 같다 — 넘기면 백엔드가 422 로 막는다.
export const PARTY_LIMIT = 6;
const STORAGE_KEY = "pokehelper.party.v1";

export type PartyMember = {
  build: BuildIn;
  /** 한글명. 매핑이 없으면 null — 영문 id 를 대신 넣지 않는다. */
  name: string | null;
  /** 넣을 때의 요약 (예: "A32S32 명랑 @구애스카프"). */
  summary: string;
};

const EMPTY: PartyMember[] = [];
const listeners = new Set<() => void>();
let cache: PartyMember[] | null = null;

function isMember(value: unknown): value is PartyMember {
  if (typeof value !== "object" || value === null) return false;
  const member = value as Partial<PartyMember>;
  return (
    typeof member.summary === "string" &&
    typeof member.build === "object" &&
    member.build !== null &&
    typeof member.build.pokemon_id === "string"
  );
}

function read(): PartyMember[] {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return EMPTY;
    const parsed: unknown = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter(isMember).slice(0, PARTY_LIMIT) : EMPTY;
  } catch {
    return EMPTY;
  }
}

function snapshot(): PartyMember[] {
  if (cache === null) cache = read();
  return cache;
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  // 다른 탭에서 바꾼 파티도 따라간다.
  const onStorage = (event: StorageEvent) => {
    if (event.key === STORAGE_KEY) {
      cache = null;
      listener();
    }
  };
  window.addEventListener("storage", onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener("storage", onStorage);
  };
}

function write(next: PartyMember[]) {
  cache = next;
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
  } catch {
    // 저장소를 못 쓰는 환경(사생활 보호 모드 등)이면 이 탭에서만 유지한다.
  }
  listeners.forEach((listener) => listener());
}

export function useParty() {
  const members = useSyncExternalStore(subscribe, snapshot, () => EMPTY);

  /**
   * 같은 포켓몬이 이미 있으면 그 자리를 바꾼다. 꽉 찼으면 아무것도 하지 않는다.
   * 바뀐 뒤의 파티를 돌려준다 — 호출자가 그 목록으로 바로 다시 분석한다.
   */
  function put(member: PartyMember): PartyMember[] {
    const index = members.findIndex((m) => m.build.pokemon_id === member.build.pokemon_id);
    let next = members;
    if (index >= 0) {
      next = members.map((m, i) => (i === index ? member : m));
    } else if (members.length < PARTY_LIMIT) {
      next = [...members, member];
    }
    if (next !== members) write(next);
    return next;
  }

  function remove(index: number): PartyMember[] {
    const next = members.filter((_, i) => i !== index);
    write(next);
    return next;
  }

  function has(pokemonId: string): boolean {
    return members.some((m) => m.build.pokemon_id === pokemonId);
  }

  return { members, put, remove, has, full: members.length >= PARTY_LIMIT };
}
