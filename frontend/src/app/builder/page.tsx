import Link from "next/link";
import { Attributions } from "@/components/attribution";
import { MetaUnavailableError, fetchUsageList } from "@/lib/api/meta";

export const metadata = {
  title: "파티 빌더 — pokeHelper",
  description: "쓰고 싶은 포켓몬을 고르면 메타 상위 샘플 대비 위협 목록을 계산한다",
};

export const dynamic = "force-dynamic";

/**
 * 파티 빌더 1단계 — 쓰고 싶은 포켓몬 고르기 (ADR-029 B-1).
 *
 * 내 샘플의 기본값이 메타 1위 조합이라(2026-12-10 사용자 결정) 지금은 메타 순위표에
 * 있는 포켓몬만 고를 수 있다. 메가진화는 기본 폼 + 메가스톤으로 고른다 (ADR-031).
 */
export default async function BuilderPage() {
  let data;
  try {
    data = await fetchUsageList(50);
  } catch (error) {
    if (error instanceof MetaUnavailableError) {
      return (
        <main className="mx-auto max-w-3xl px-6 py-12 text-slate-400">
          아직 수집된 메타가 없어 빌더를 쓸 수 없습니다.
        </main>
      );
    }
    throw error;
  }

  return (
    <main className="mx-auto flex min-h-screen max-w-3xl flex-col gap-6 px-6 py-12">
      <header className="space-y-2">
        <Link href="/" className="text-xs text-slate-500 hover:text-slate-300">
          ← pokeHelper
        </Link>
        <h1 className="text-2xl font-bold">파티 빌더</h1>
        <p className="text-sm text-slate-400">
          쓰고 싶은 포켓몬을 고르세요. 메타 상위 {data.entries.length}종의 샘플과 맞붙여 누가
          위협적인지 계산합니다.
        </p>
      </header>

      <ul className="grid grid-cols-2 gap-2 sm:grid-cols-3">
        {data.entries.map((entry) => (
          <li key={entry.pokemon_id}>
            <Link
              href={`/builder/${entry.pokemon_id}`}
              className="flex items-center justify-between rounded border border-slate-800 px-3 py-2 text-sm hover:border-slate-500 hover:bg-slate-900"
            >
              <span>{entry.name_ko ?? <span className="text-amber-400">이름 미매핑</span>}</span>
              <span className="text-xs text-slate-500">{entry.rank ?? "-"}위</span>
            </Link>
          </li>
        ))}
      </ul>

      <Attributions
        attributions={data.attributions}
        collectedAt={data.snapshot.collected_at}
        className="border-t border-slate-800 pt-4"
      />
    </main>
  );
}
