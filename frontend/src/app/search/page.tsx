import { Header } from "@/components/header";
import { TitleCard } from "@/components/title-card";
import { SearchControls } from "@/components/search-controls";
import { searchTitles } from "@/lib/api";
import Link from "next/link";
import { UiText } from "@/components/ui-text";
import { ExternalTitleSearch } from "@/components/external-title-search";

export const dynamic = "force-dynamic";

export default async function SearchPage({
  searchParams,
}: {
  searchParams: { q?: string; type?: string; page?: string; external?: string };
}) {
  const q = (searchParams.q || "").trim();
  const type = ["manga", "manhwa", "manhua"].includes(searchParams.type || "")
    ? searchParams.type || ""
    : "";
  const parsedPage = Number(searchParams.page);
  const page = Number.isInteger(parsedPage) && parsedPage > 0 ? parsedPage : 1;
  const externalOpen = searchParams.external === "1";

  let failed = false;
  const data = q
    ? await searchTitles({ q, type: type || undefined, page, page_size: 24 }).catch(() => {
        failed = true;
        return null;
      })
    : null;
  const totalPages = data ? Math.ceil(data.total / 24) : 0;
  const pageHref = (targetPage: number) => {
    const params = new URLSearchParams({ q });
    if (type) params.set("type", type);
    if (targetPage > 1) params.set("page", String(targetPage));
    if (externalOpen) params.set("external", "1");
    return `/search?${params.toString()}`;
  };

  return (
    <div className="min-h-screen">
      <Header />

      <main className="max-w-7xl mx-auto px-4 py-6">
        <h1 className="text-2xl font-bold mb-6">
          {q ? <><UiText ru="Результаты поиска" en="Search results" />: «{q}»</> : <UiText ru="Поиск" en="Search" />}
        </h1>
        <SearchControls initialQuery={q} initialType={type} />

        {failed ? (
          <div className="text-center py-16 text-muted-foreground" role="alert">
            <p><UiText ru="Не удалось выполнить поиск. Попробуйте ещё раз." en="Search failed. Please try again." /></p>
          </div>
        ) : data && data.items.length > 0 ? (
          <>
            <ExternalTitleSearch query={q} defaultOpen={externalOpen} hasLocalResults />
            <h2 className="mb-4 text-xl text-foreground"><UiText ru="Результаты в каталоге" en="Catalog results" /></h2>
            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-4">
              {data.items.map((title) => (
                <TitleCard key={title.id} title={title} />
              ))}
            </div>
            <p className="text-center text-sm text-muted-foreground mt-6">
              <UiText ru="Найдено" en="Found" />: {data.total}
            </p>
            {totalPages > 1 && (
              <nav className="mt-4 flex items-center justify-center gap-3" aria-label="Search result pages">
                {page > 1 ? (
                  <Link className="btn text-sm" href={pageHref(page - 1)}><UiText ru="Назад" en="Previous" /></Link>
                ) : null}
                <span className="text-sm text-muted-foreground">
                  <UiText ru="Страница" en="Page" /> {page} <UiText ru="из" en="of" /> {totalPages}
                </span>
                {page < totalPages ? (
                  <Link className="btn text-sm" href={pageHref(page + 1)}><UiText ru="Далее" en="Next" /></Link>
                ) : null}
              </nav>
            )}
          </>
        ) : q ? (
          <div className="py-12">
            <div className="mx-auto max-w-3xl">
              <h2 className="text-2xl text-foreground"><UiText ru="Ничего не найдено" en="Nothing found" /></h2>
              <p className="mt-2 text-muted-foreground"><UiText ru="В локальном каталоге нет результатов по запросу" en="The local catalog has no results for" /> «{q}».</p>
              <p className="mt-1 text-sm text-muted-foreground"><UiText ru="Проверьте написание или попробуйте другое название." en="Check the spelling or try another title." /></p>
            </div>
            <ExternalTitleSearch query={q} defaultOpen />
          </div>
        ) : (
          <div className="text-center py-16 text-muted-foreground">
            <p><UiText ru="Введите запрос в строку поиска" en="Enter a query in the search field" /></p>
          </div>
        )}
      </main>
    </div>
  );
}
