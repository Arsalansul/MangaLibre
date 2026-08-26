import { Header } from "@/components/header";
import { TitleCard } from "@/components/title-card";
import { searchTitles } from "@/lib/api";

export const dynamic = "force-dynamic";

export default async function SearchPage({
  searchParams,
}: {
  searchParams: { q?: string; type?: string; page?: string };
}) {
  const q = searchParams.q || "";
  const type = searchParams.type || "";
  const page = Number(searchParams.page) || 1;

  const data = q
    ? await searchTitles({ q, type: type || undefined, page, page_size: 24 }).catch(() => null)
    : null;

  return (
    <div className="min-h-screen">
      <Header />

      <main className="max-w-7xl mx-auto px-4 py-6">
        <h1 className="text-2xl font-bold mb-6">
          {q ? `Результаты поиска: «${q}»` : "Поиск"}
        </h1>

        {/* Type filter */}
        {q && (
          <div className="flex gap-3 mb-6">
            <a
              href={`/search?q=${encodeURIComponent(q)}`}
              className={`btn text-sm ${!type ? "btn-primary" : ""}`}
            >
              Все типы
            </a>
            {["manga", "manhwa", "manhua"].map((t) => (
              <a
                key={t}
                href={`/search?q=${encodeURIComponent(q)}&type=${t}`}
                className={`btn text-sm ${type === t ? "btn-primary" : ""}`}
              >
                {t === "manga" ? "Манга" : t === "manhwa" ? "Манхва" : "Маньхуа"}
              </a>
            ))}
          </div>
        )}

        {data && data.items.length > 0 ? (
          <>
            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-4">
              {data.items.map((title) => (
                <TitleCard key={title.id} title={title} />
              ))}
            </div>
            <p className="text-center text-sm text-muted-foreground mt-6">
              Найдено: {data.total}
            </p>
          </>
        ) : q ? (
          <div className="text-center py-16 text-muted-foreground">
            <p>Ничего не найдено по запросу «{q}»</p>
          </div>
        ) : (
          <div className="text-center py-16 text-muted-foreground">
            <p>Введите запрос в строку поиска</p>
          </div>
        )}
      </main>
    </div>
  );
}