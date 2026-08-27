import { Header } from "@/components/header";
import { CatalogFilters } from "@/components/catalog-filters";
import { CatalogInfinite } from "@/components/catalog-infinite";
import { fetchCatalog } from "@/lib/api";

export const dynamic = "force-dynamic";

const INITIAL_PAGE_SIZE = 24;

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
    limit: INITIAL_PAGE_SIZE,
    sort,
    type: type || undefined,
    status: status || undefined,
  }).catch(() => null);

  const items = data?.items ?? [];
  const total = data?.total ?? 0;

  return (
    <div className="min-h-screen">
      <Header />

      <main className="max-w-7xl mx-auto px-4 py-6">
        <h1 className="text-2xl font-bold mb-6">Каталог</h1>

        <CatalogFilters sort={sort} type={type} status={status} />

        {items.length > 0 ? (
          <CatalogInfinite
            initialItems={items}
            initialTotal={total}
            initialPage={page}
            sort={sort}
            type={type}
            status={status}
          />
        ) : (
          <div className="text-center py-16 text-muted-foreground">
            <p>Ничего не найдено</p>
          </div>
        )}
      </main>
    </div>
  );
}