import { Header } from "@/components/header";
import { CatalogFilters } from "@/components/catalog-filters";
import { CatalogInfinite } from "@/components/catalog-infinite";
import { fetchCatalog, fetchGenres } from "@/lib/api";
import { UiText } from "@/components/ui-text";

export const dynamic = "force-dynamic";
const INITIAL_PAGE_SIZE = 24;
const LANGUAGES = ["ru", "en", "ja", "ko", "zh"];

export default async function CatalogPage({ searchParams }: { searchParams: { [key: string]: string | undefined } }) {
  const pageValue = Number(searchParams.page);
  const page = Number.isInteger(pageValue) && pageValue > 0 ? pageValue : 1;
  const sort = ["rating", "created_at", "title", "year"].includes(searchParams.sort || "") ? searchParams.sort! : "rating";
  const order = searchParams.order === "asc" || searchParams.order === "desc" ? searchParams.order : sort === "title" ? "asc" : "desc";
  const type = ["manga", "manhwa", "manhua"].includes(searchParams.type || "") ? searchParams.type! : "";
  const status = ["ongoing", "completed", "hiatus", "cancelled"].includes(searchParams.status || "") ? searchParams.status! : "";
  // Keep old bookmarked `title_language` URLs working while the public
  // contract moves to the semantically correct `chapter_language` name.
  const requestedChapterLanguage = searchParams.chapter_language || searchParams.title_language || "";
  const chapterLanguage = LANGUAGES.includes(requestedChapterLanguage) ? requestedChapterLanguage : "";
  const yearValue = Number(searchParams.year);
  const year = Number.isInteger(yearValue) && yearValue >= 1900 && yearValue <= 2100 ? yearValue : undefined;
  const genre = searchParams.genre || "";
  const tag = searchParams.tag || "";
  const age = searchParams.age === "safe" || searchParams.age === "adult" ? searchParams.age : "";
  const ratingValue = Number(searchParams.min_rating);
  const minRating = [6, 7, 8, 9].includes(ratingValue) ? ratingValue : undefined;
  const chaptersValue = Number(searchParams.min_chapters);
  const minChapters = [1, 10, 50, 100].includes(chaptersValue) ? chaptersValue : undefined;

  let failed = false;
  const data = await fetchCatalog({ page, limit: INITIAL_PAGE_SIZE, sort, type: type || undefined, status: status || undefined, order, year, genre: genre || undefined, tag: tag || undefined, age: age || undefined, min_rating: minRating, min_chapters: minChapters, chapter_language: chapterLanguage || undefined }).catch(() => {
    failed = true;
    return null;
  });
  const genres = await fetchGenres().catch(() => []);
  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const values = { sort, order, type, status, chapter_language: chapterLanguage, year: year?.toString() || "", genre, tag, age, min_rating: minRating?.toString() || "", min_chapters: minChapters?.toString() || "" };

  return (
    <div className="min-h-screen bg-[#101211] text-[#e8e0d1]">
      <Header />
      <main className="mx-auto max-w-[1540px] px-4 pb-20 pt-8 sm:px-6 lg:px-8 lg:pt-10">
        <div className="mb-8 border-b border-[#d2c3a8]/20 pb-6 lg:mb-10 lg:flex lg:items-end lg:justify-between">
          <div>
            <h1 className="font-serif text-4xl font-normal tracking-[-0.025em] text-[#eee6d8] sm:text-5xl"><UiText ru="Каталог" en="Catalog" /></h1>
            <p className="mt-3 max-w-2xl text-sm leading-6 text-[#aaa193]"><UiText ru="Манга, манхва и маньхуа из MangaDex — на языке, который удобно читать." en="Manga, manhwa and manhua from MangaDex — in the language you prefer." /></p>
          </div>
          {!failed && <p className="mt-5 text-sm tabular-nums text-[#8f887d] lg:mt-0" aria-live="polite">{total.toLocaleString()} <UiText ru="тайтлов" en="titles" /></p>}
        </div>
        <div className="lg:grid lg:grid-cols-[minmax(0,1fr)_292px] lg:items-start lg:gap-10">
          <div className="min-w-0">
            <div className="mb-6 lg:hidden"><CatalogFilters values={values} genres={genres} mobileOnly /></div>
            {failed ? (
              <div className="border border-[#d2c3a8]/20 px-6 py-20 text-center" role="alert"><p className="font-serif text-xl text-[#ddd3c2]"><UiText ru="Каталог временно недоступен" en="The catalog is temporarily unavailable" /></p><p className="mt-2 text-sm text-[#968e82]"><UiText ru="Обновите страницу или попробуйте немного позже." en="Refresh the page or try again later." /></p></div>
            ) : items.length > 0 ? (
              <CatalogInfinite initialItems={items} initialTotal={total} initialPage={page} sort={sort} type={type} status={status} order={order} year={year} genre={genre} tag={tag} age={age} minRating={minRating} minChapters={minChapters} chapterLanguage={chapterLanguage} />
            ) : (
              <div className="border border-[#d2c3a8]/20 px-6 py-20 text-center"><p className="font-serif text-xl text-[#ddd3c2]"><UiText ru="Тайтлы не найдены" en="No titles found" /></p><p className="mt-2 text-sm text-[#968e82]"><UiText ru="Сбросьте часть фильтров и попробуйте снова." en="Clear some filters and try again." /></p></div>
            )}
          </div>
          <CatalogFilters values={values} genres={genres} desktopOnly />
        </div>
      </main>
    </div>
  );
}
