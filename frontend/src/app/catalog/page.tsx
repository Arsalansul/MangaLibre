import type { Metadata } from "next";
import { Header } from "@/components/header";
import { CatalogFilters, type CatalogFilterValues } from "@/components/catalog-filters";
import { CatalogInfinite } from "@/components/catalog-infinite";
import { CatalogEmpty } from "@/components/catalog-empty";
import { CatalogCanonicalUrl } from "@/components/catalog-canonical-url";
import { fetchCatalog, fetchGenres } from "@/lib/api";
import { UiText } from "@/components/ui-text";
import { SITE_NAME } from "@/lib/legal";

export const dynamic = "force-dynamic";
const INITIAL_PAGE_SIZE = 24;
const LANGUAGES = ["ru", "en", "ja", "ko", "zh"];

type SearchParams = { [key: string]: string | string[] | undefined };

export function generateMetadata({ searchParams }: { searchParams: SearchParams }): Metadata {
  const hasParameters = Object.values(searchParams).some((value) => (
    Array.isArray(value) ? value.length > 0 : Boolean(value)
  ));

  return {
    title: `Каталог манги, манхвы и маньхуа | ${SITE_NAME}`,
    description: "Каталог манги, манхвы и маньхуа на русском и других языках: жанры, статусы, рейтинги и доступные главы.",
    alternates: { canonical: "/catalog" },
    robots: hasParameters ? { index: false, follow: true } : undefined,
  };
}

/**
 * Put every label in the control that stocks it.
 *
 * The form splits the vocabulary in two by `kind`; the API does not --
 * it resolves a slug against one table whichever parameter carried it.
 * So a hand-written link, or an alias that outlived the merge
 * (`?genre=yuri` now names the tag Girls' Love), can land a label in the
 * control that has no row for it, where the chip has nothing to take its
 * name from and shows the bare slug. Re-bucketing costs nothing -- the
 * query means the same either way -- and the canonical URL then carries
 * the corrected parameter, so the link heals itself once.
 */
function byKind(kinds: Map<string, string>, ...lists: string[][]) {
  const all = [...new Set(lists.flat())];
  if (!kinds.size) return { genre: lists[0], tag: lists[1] };
  return {
    genre: all.filter((slug) => kinds.get(slug) !== "tag"),
    tag: all.filter((slug) => kinds.get(slug) === "tag"),
  };
}

function one(value: string | string[] | undefined) {
  return (Array.isArray(value) ? value[0] : value) || "";
}

/**
 * A repeated query parameter, deduplicated and in the order it was written.
 *
 * Nothing here checks the labels against the vocabulary: the API resolves
 * them through the alias table -- which is the only place that knows
 * `?genre=драма` still means Drama -- and echoes back what it used.
 */
function many(value: string | string[] | undefined) {
  const values = Array.isArray(value) ? value : value ? [value] : [];
  return [...new Set(values.map((item) => item.trim()).filter(Boolean))];
}

export default async function CatalogPage({ searchParams }: { searchParams: SearchParams }) {
  const pageValue = Number(one(searchParams.page));
  const page = Number.isInteger(pageValue) && pageValue > 0 ? pageValue : 1;
  const sort = ["rating", "created_at", "title", "year"].includes(one(searchParams.sort)) ? one(searchParams.sort) : "rating";
  const order = one(searchParams.order) === "asc" || one(searchParams.order) === "desc" ? (one(searchParams.order) as "asc" | "desc") : sort === "title" ? "asc" : "desc";
  const type = ["manga", "manhwa", "manhua"].includes(one(searchParams.type)) ? one(searchParams.type) : "";
  const status = ["ongoing", "completed", "hiatus", "cancelled"].includes(one(searchParams.status)) ? one(searchParams.status) : "";
  // Keep old bookmarked `title_language` URLs working while the public
  // contract moves to the semantically correct `chapter_language` name.
  const requestedChapterLanguage = one(searchParams.chapter_language) || one(searchParams.title_language);
  const chapterLanguage = LANGUAGES.includes(requestedChapterLanguage) ? requestedChapterLanguage : "";
  const yearValue = Number(one(searchParams.year));
  const year = Number.isInteger(yearValue) && yearValue >= 1900 && yearValue <= 2100 ? yearValue : undefined;
  const genre = many(searchParams.genre);
  const tag = many(searchParams.tag);
  const excludeGenre = many(searchParams.exclude_genre);
  const excludeTag = many(searchParams.exclude_tag);
  // "Any" only means something above one label, so a link carrying it with
  // fewer cannot quietly change what the sort control appears to do.
  const match = one(searchParams.match) === "any" && genre.length + tag.length > 1 ? "any" : "all";
  const ratingValue = Number(one(searchParams.min_rating));
  const minRating = [6, 7, 8, 9].includes(ratingValue) ? ratingValue : undefined;
  const ratingCountValue = Number(one(searchParams.min_rating_count));
  const minRatingCount = sort === "rating" && Number.isInteger(ratingCountValue) && ratingCountValue >= 0 && one(searchParams.min_rating_count)
    ? ratingCountValue
    : undefined;
  const chaptersValue = Number(one(searchParams.min_chapters));
  const minChapters = [1, 10, 50, 100].includes(chaptersValue) ? chaptersValue : undefined;

  let failed = false;
  const data = await fetchCatalog({ page, limit: INITIAL_PAGE_SIZE, sort, type: type || undefined, status: status || undefined, order, year, genre, tag, exclude_genre: excludeGenre, exclude_tag: excludeTag, match, min_rating: minRating, min_rating_count: minRatingCount, min_chapters: minChapters, chapter_language: chapterLanguage || undefined }).catch(() => {
    failed = true;
    return null;
  });
  const genres = await fetchGenres().catch(() => []);
  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  // The vocabulary's own spelling of what was asked for, so the filter form,
  // the empty state and the address bar all name rows that still exist.
  const applied = data?.applied;
  const kinds = new Map(genres.map((entry) => [entry.slug, entry.kind]));
  const included = byKind(kinds, applied?.genre ?? genre, applied?.tag ?? tag);
  const barred = byKind(kinds, applied?.exclude_genre ?? excludeGenre, applied?.exclude_tag ?? excludeTag);
  const values: CatalogFilterValues = {
    sort, order, type, status, chapter_language: chapterLanguage,
    genre: included.genre,
    tag: included.tag,
    exclude_genre: barred.genre,
    exclude_tag: barred.tag,
    match,
    year: year?.toString() || "",
    min_rating: minRating?.toString() || "", min_rating_count: minRatingCount?.toString() || "", min_chapters: minChapters?.toString() || "",
  };
  const selectedLabels = [
    ...values.genre.map((slug) => ({ key: "genre" as const, slug })),
    ...values.tag.map((slug) => ({ key: "tag" as const, slug })),
  ];

  return (
    <div className="min-h-screen bg-[#101211] text-[#e8e0d1]">
      <Header />
      {applied && <CatalogCanonicalUrl applied={{ genre: values.genre, tag: values.tag, exclude_genre: values.exclude_genre, exclude_tag: values.exclude_tag }} />}
      <main className="mx-auto max-w-[1540px] px-4 pb-20 pt-8 sm:px-6 lg:px-8 lg:pt-10">
        <div className="mb-8 border-b border-[#d2c3a8]/20 pb-6 lg:mb-10 lg:flex lg:items-end lg:justify-between">
          <div>
            <h1 className="font-serif text-4xl font-normal tracking-[-0.025em] text-[#eee6d8] sm:text-5xl"><UiText ru="Каталог" en="Catalog" /></h1>
            <p className="mt-3 max-w-2xl text-sm leading-6 text-[#aaa193]"><UiText ru="Манга, манхва и маньхуа на русском и других языках." en="Manga, manhwa and manhua in English and other languages." /></p>
          </div>
          {!failed && <p className="mt-5 text-sm tabular-nums text-[#8f887d] lg:mt-0" aria-live="polite">{total.toLocaleString()} <UiText ru="тайтлов" en="titles" /></p>}
        </div>
        <div className="lg:grid lg:grid-cols-[minmax(0,1fr)_clamp(320px,25vw,380px)] lg:items-start lg:gap-8 xl:gap-10">
          <div className="min-w-0">
            <div className="mb-6 lg:hidden"><CatalogFilters values={values} genres={genres} mobileOnly /></div>
            {failed ? (
              <div className="border border-[#d2c3a8]/20 px-6 py-20 text-center" role="alert"><p className="font-serif text-xl text-[#ddd3c2]"><UiText ru="Каталог временно недоступен" en="The catalog is temporarily unavailable" /></p><p className="mt-2 text-sm text-[#968e82]"><UiText ru="Обновите страницу или попробуйте немного позже." en="Refresh the page or try again later." /></p></div>
            ) : items.length > 0 ? (
              <CatalogInfinite initialItems={items} initialTotal={total} initialPage={page} sort={sort} type={type} status={status} order={order} year={year} genre={values.genre} tag={values.tag} excludeGenre={values.exclude_genre} excludeTag={values.exclude_tag} match={match} minRating={minRating} minRatingCount={minRatingCount} minChapters={minChapters} chapterLanguage={chapterLanguage} />
            ) : (
              <CatalogEmpty genres={genres} selected={selectedLabels} match={match} />
            )}
          </div>
          <CatalogFilters values={values} genres={genres} desktopOnly />
        </div>
      </main>
    </div>
  );
}
