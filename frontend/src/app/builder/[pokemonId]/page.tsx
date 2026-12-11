import Link from "next/link";
import { notFound } from "next/navigation";
import { BuilderClient } from "@/components/builder/builder-client";
import { BuilderUnavailableError, fetchBuildDefault } from "@/lib/api/builder";

export const dynamic = "force-dynamic";

export default async function BuilderPokemonPage({
  params,
}: {
  params: Promise<{ pokemonId: string }>;
}) {
  const { pokemonId } = await params;

  let defaults;
  try {
    defaults = await fetchBuildDefault(pokemonId);
  } catch (error) {
    if (error instanceof BuilderUnavailableError) {
      notFound();
    }
    throw error;
  }

  return (
    <main className="mx-auto flex min-h-screen max-w-5xl flex-col gap-6 px-6 py-12">
      <header className="space-y-2">
        <Link href="/builder" className="text-xs text-slate-500 hover:text-slate-300">
          ← 포켓몬 다시 고르기
        </Link>
        <h1 className="text-2xl font-bold">{defaults.name_ko ?? pokemonId} 파티 빌더</h1>
        <p className="text-sm text-slate-400">
          {defaults.has_meta
            ? "기본값은 메타 1위 조합입니다. 바꾸고 싶은 항목을 고친 뒤 ‘약점 분석’을 누르세요."
            : "메타 순위에 없는 포켓몬입니다. 기술을 고르고 샘플을 채운 뒤 ‘약점 분석’을 누르세요."}
        </p>
      </header>
      <BuilderClient defaults={defaults} />
    </main>
  );
}
