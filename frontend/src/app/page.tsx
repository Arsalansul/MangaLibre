import Link from "next/link";
import { Header } from "@/components/header";
import { TitleCard } from "@/components/title-card";
import { SearchBar } from "@/components/search-bar";
import { fetchPopular, fetchNew } from "@/lib/api";

export const dynamic = "force-dynamic";

export default async function HomePage() {
  const [popular, newest] = await Promise.all([
    fetchPopular(12).catch(() => null),
    fetchNew(12).catch(() => null),
  ]);

  return (
    <div className="min-h-screen">
      <Header />

      <main className="max-w-7xl mx-auto px-4 py-6">
        {/* Hero / Search */}
        <section className="mb-10">
          <div className="text-center mb-6">
            <h1 className="text-3xl font-bold mb-2">
              Найди свою следующую мангу
            </h1>
            <p className="text-muted-foreground">
              Тысячи тайтлов: манга, манхва, маньхуа
            </p>
          </div>
          <div className="max-w-2xl mx-auto">
            <SearchBar />
          </div>
        </section>

        {/* Popular */}
        <section className="mb-10">
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-xl font-bold">Популярное</h2>
            <Link href="/catalog?sort=rating" className="text-primary text-sm">
              Все →
            </Link>
          </div>
          {popular && popular.items.length > 0 ? (
            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-4">
              {popular.items.map((title) => (
                <TitleCard key={title.id} title={title} />
              ))}
            </div>
          ) : (
            <p className="text-muted-foreground">
              Нет данных. Синхронизируйте контент или запустите backend.
            </p>
          )}
        </section>

        {/* New */}
        <section className="mb-10">
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-xl font-bold">Новое</h2>
            <Link href="/catalog?sort=created_at" className="text-primary text-sm">
              Все →
            </Link>
          </div>
          {newest && newest.items.length > 0 ? (
            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-4">
              {newest.items.map((title) => (
                <TitleCard key={title.id} title={title} />
              ))}
            </div>
          ) : (
            <p className="text-muted-foreground">
              Нет данных. Синхронизируйте контент или запустите backend.
            </p>
          )}
        </section>
      </main>
    </div>
  );
}