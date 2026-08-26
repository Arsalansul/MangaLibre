import Link from "next/link";
import { Header } from "@/components/header";
import { TitleCard } from "@/components/title-card";
import { CatalogFilters } from "@/components/catalog-filters";
import { fetchCatalog } from "@/lib/api";

export const dynamic = "force-dynamic";

const PAGE_SIZE = 24;

export default async function CatalogPage({
  searchParams,
}: {
  searchParams: { [key: string]: string | undefined };
}) {
  const page = Number(searchParams.page) || 1;
  const sort = searchParams.sort || "rating";
  const type = searchParams.type || "";
  const status = searchParams.status || "";

  const data = await fetchCatalog({
    page,
    limit: PAGE_SIZE,
    sort,
    type: type || undefined,
    status: status || undefined,
  }).catch(() => null);

  const total = data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  const pageHref = (p: number) => {
    const params = new URLSearchParams();
    if (sort && sort !== "rating") params.set("sort", sort);
    if (type) params.set("type", type);
    if (status) params.set("status", status);
    if (p !== 1) params.set("page", String(p));
    const qs = params.toString();
    return `/catalog${qs ? `?${qs}` : ""}`;
  };

  return (
    <div className="min-h-screen">
      <Header />

      <main className="max-w-7xl mx-auto px-4 py-6">
        <h1 className="text-2xl font-bold mb-6">Каталог</h1>

        <CatalogFilters sort={sort} type={type} status={status} />

        {/* Grid */}
        {data && data.items.length > 0 ? (
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-4">
            {data.items.map((title) => (
              <TitleCard key={title.id} title={title} />
            ))}
          </div>
        ) : (
          <div className="text-center py-16 text-muted-foreground">
            <p>Ничего не найдено</p>
          </div>
        )}

        {/* Pagination */}
        {totalPages > 1 && (
          <div className="flex items-center justify-center gap-2 mt-8">
            <Link
              href={pageHref(page - 1)}
              className={`btn btn-secondary text-sm ${page <= 1 ? "pointer-events-none opacity-50" : ""}`}
            >
              ← Назад
            </Link>
            <span className="text-sm text-muted-foreground px-2">
              {page} / {totalPages}
            </span>
            <Link
              href={pageHref(page + 1)}
              className={`btn btn-primary text-sm ${page >= totalPages ? "pointer-events-none opacity-50" : ""}`}
            >
              Вперёд →
            </Link>
          </div>
        )}
      </main>
    </div>
  );
}