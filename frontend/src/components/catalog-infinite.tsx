"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { fetchCatalog } from "@/lib/api";
import { TitleCard } from "@/components/title-card";
import type { Title, VocabularyMatch } from "@/types/types";
import { localize, useUiLocale } from "@/stores/ui-locale";

const REQUEST_LIMIT = 24;
// How many consecutive all-duplicate pages to step over before calling it a
// server that cannot advance and handing the reader a retry.
const EMPTY_PAGE_LIMIT = 5;

interface CatalogInfiniteProps {
  initialItems: Title[];
  initialTotal: number;
  initialPage: number;
  sort: string;
  type: string;
  status: string;
  order: "asc" | "desc";
  year?: number;
  genre: string[];
  tag: string[];
  excludeGenre: string[];
  excludeTag: string[];
  match: VocabularyMatch;
  age: string;
  minRating?: number;
  minRatingCount?: number;
  minChapters?: number;
  chapterLanguage: string;
}

function getTitleKey(title: Title) {
  return String(title.mangadex_id ?? title.id);
}

// Deterministic in both renders -- `toLocaleString()` without an explicit
// locale groups differently on the server than in the browser.
function groupDigits(value: number) {
  return String(value).replace(/\B(?=(\d{3})+(?!\d))/g, "\u00a0");
}

function ruTitles(value: number) {
  const hundreds = value % 100;
  const units = value % 10;
  if (hundreds >= 11 && hundreds <= 14) return "\u0442\u0430\u0439\u0442\u043b\u043e\u0432";
  if (units === 1) return "\u0442\u0430\u0439\u0442\u043b";
  if (units >= 2 && units <= 4) return "\u0442\u0430\u0439\u0442\u043b\u0430";
  return "\u0442\u0430\u0439\u0442\u043b\u043e\u0432";
}

export function CatalogInfinite({
  initialItems,
  initialTotal,
  initialPage,
  sort,
  type,
  status,
  order,
  year,
  genre,
  tag,
  excludeGenre,
  excludeTag,
  match,
  age,
  minRating,
  minRatingCount,
  minChapters,
  chapterLanguage,
}: CatalogInfiniteProps) {
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [items, setItems] = useState(initialItems);
  const [page, setPage] = useState(initialPage);
  const [total, setTotal] = useState(initialTotal);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
  // `age` arrives as "safe" by default, so it only counts as a filter when the
  // reader has actually moved it.
  const picked = genre.length + tag.length;
  const narrowed = Boolean(
    type || status || picked || excludeGenre.length || excludeTag.length || year ||
      chapterLanguage || minRating || minRatingCount !== undefined || minChapters || age === "adult",
  );
  // Under "any" every extra label makes the list longer, so the usual
  // advice -- clear a filter to see more -- is the opposite of true.
  const widened = match === "any" && picked > 1;
  const initialHasMore = initialPage * REQUEST_LIMIT < initialTotal;
  const [hasMore, setHasMore] = useState(initialHasMore);
  const loaderRef = useRef<HTMLDivElement | null>(null);
  const itemsRef = useRef(initialItems);
  const pageRef = useRef(initialPage);
  const loadingRef = useRef(false);
  const hasMoreRef = useRef(initialHasMore);
  const emptyStreakRef = useRef(0);
  const sentinelVisibleRef = useRef(false);

  useEffect(() => {
    itemsRef.current = items;
  }, [items]);

  useEffect(() => {
    pageRef.current = page;
  }, [page]);

  useEffect(() => {
    loadingRef.current = loading;
  }, [loading]);

  useEffect(() => {
    hasMoreRef.current = hasMore;
  }, [hasMore]);

  useEffect(() => {
    setItems(initialItems);
    setPage(initialPage);
    setTotal(initialTotal);
    emptyStreakRef.current = 0;
    const nextHasMore = initialPage * REQUEST_LIMIT < initialTotal;
    setHasMore(nextHasMore);
    setError(false);
    itemsRef.current = initialItems;
    pageRef.current = initialPage;
    hasMoreRef.current = nextHasMore;
  }, [initialItems, initialTotal, initialPage]);

  const loadMore = useCallback(() => {
    if (loadingRef.current || !hasMoreRef.current) {
      return;
    }

    const nextPage = pageRef.current + 1;
    loadingRef.current = true;
    setLoading(true);
    setError(false);

    fetchCatalog({
      page: nextPage,
      limit: REQUEST_LIMIT,
      sort,
      type: type || undefined,
      status: status || undefined,
      order,
      year,
      genre,
      tag,
      exclude_genre: excludeGenre,
      exclude_tag: excludeTag,
      match,
      age: age === "safe" || age === "adult" ? age : undefined,
      min_rating: minRating,
      min_rating_count: minRatingCount,
      min_chapters: minChapters,
      chapter_language: chapterLanguage || undefined,
    })
      .then((data) => {
        setTotal(data.total);
        const serverHasMore = nextPage * REQUEST_LIMIT < data.total;
        const seen = new Set(itemsRef.current.map(getTitleKey));
        const nextItems = data.items.filter((title) => !seen.has(getTitleKey(title)));

        if (!data.items.length) {
          // Nothing left to hand out, whatever the count promised.
          hasMoreRef.current = false;
          setHasMore(false);
          return;
        }

        if (!nextItems.length) {
          // Rows we already hold. The offset window slid under us -- new titles
          // arriving ahead of this sort order push old ones down a page -- so
          // step over this page instead of ending the catalogue on it.
          pageRef.current = nextPage;
          setPage(nextPage);
          emptyStreakRef.current += 1;
          if (!serverHasMore) {
            hasMoreRef.current = false;
            setHasMore(false);
          } else if (emptyStreakRef.current >= EMPTY_PAGE_LIMIT) {
            hasMoreRef.current = false;
            setHasMore(false);
            setError(true);
          }
          return;
        }

        emptyStreakRef.current = 0;
        const merged = [...itemsRef.current, ...nextItems];
        itemsRef.current = merged;
        setItems(merged);
        pageRef.current = nextPage;
        setPage(nextPage);

        hasMoreRef.current = serverHasMore;
        setHasMore(serverHasMore);
      })
      .catch((error) => {
        console.error("catalog request error", error);
        setError(true);
      })
      .finally(() => {
        loadingRef.current = false;
        setLoading(false);
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sort, order, type, status, year, genre, tag, excludeGenre, excludeTag, match, age, minRating, minRatingCount, minChapters, chapterLanguage]);

  useEffect(() => {
    const onScroll = () => {
      if (loadingRef.current || !hasMoreRef.current) {
        return;
      }

      const nearBottom =
        window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 240;

      if (nearBottom) {
        loadMore();
      }
    };

    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, [loadMore]);

  // The listener above only speaks while a finger or wheel is moving. Fling to
  // the foot of the grid and let go and no further event arrives, so the
  // catalogue appears to have stopped. Watch the sentinel itself -- it has had
  // a ref on it all along with nothing observing it.
  useEffect(() => {
    const sentinel = loaderRef.current;
    if (!sentinel) {
      sentinelVisibleRef.current = false;
      return;
    }

    const observer = new IntersectionObserver(
      (entries) => {
        sentinelVisibleRef.current = entries.some((entry) => entry.isIntersecting);
        if (sentinelVisibleRef.current) {
          loadMore();
        }
      },
      { rootMargin: "480px 0px" },
    );
    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [loadMore, hasMore]);

  // One batch rarely fills the gap the sentinel sits in, and a stepped-over
  // page adds nothing at all -- in neither case does the sentinel cross the
  // viewport edge again, so the observer stays quiet. Ask again while it is
  // still in view.
  useEffect(() => {
    if (loading || !hasMore || error || !sentinelVisibleRef.current) {
      return;
    }
    const timer = window.setTimeout(() => loadMore(), 120);
    return () => window.clearTimeout(timer);
  }, [loading, hasMore, error, items, loadMore]);

  return (
    <>
      <div className="grid grid-cols-2 gap-x-4 gap-y-8 sm:grid-cols-3 xl:grid-cols-4 xl:gap-x-5 xl:gap-y-10">
        {items.map((title, index) => (
          <TitleCard key={getTitleKey(title)} title={title} featured={index === 0} />
        ))}
      </div>

      {hasMore && (
        <div ref={loaderRef} className="flex justify-center border-t border-[#d2c3a8]/15 py-10 text-sm text-[#91897d]">
          {loading ? l("Загружаем ещё…", "Loading more…") : l("Прокрутите ниже, чтобы продолжить", "Scroll down to continue")}
        </div>
      )}
      {!hasMore && !error && items.length > 0 && (
        <div className="border-t border-[#d2c3a8]/15 py-10 text-center text-sm text-[#91897d]">
          <p className="tabular-nums">{l(`\u041f\u043e\u043a\u0430\u0437\u0430\u043d\u044b \u0432\u0441\u0435 ${groupDigits(total)} ${ruTitles(total)} \u2014 \u0434\u0430\u043b\u044c\u0448\u0435 \u043d\u0438\u0447\u0435\u0433\u043e \u043d\u0435\u0442.`, `All ${groupDigits(total)} title${total === 1 ? "" : "s"} shown \u2014 that\u2019s the end.`)}</p>
          {narrowed && (
            <p className="mt-1 text-[#8f877b]">
              {widened
                ? l(
                    "\u0414\u043e\u0431\u0430\u0432\u044c\u0442\u0435 \u043c\u0435\u0442\u043a\u0443, \u0447\u0442\u043e\u0431\u044b \u0443\u0432\u0438\u0434\u0435\u0442\u044c \u0431\u043e\u043b\u044c\u0448\u0435 \u2014 \u0432 \u044d\u0442\u043e\u043c \u0440\u0435\u0436\u0438\u043c\u0435 \u0445\u0432\u0430\u0442\u0430\u0435\u0442 \u043e\u0434\u043d\u043e\u0433\u043e \u0441\u043e\u0432\u043f\u0430\u0434\u0435\u043d\u0438\u044f.",
                    "Add a label to see more \u2014 in this mode one match is enough.",
                  )
                : l("\u0421\u043d\u0438\u043c\u0438\u0442\u0435 \u0447\u0430\u0441\u0442\u044c \u0444\u0438\u043b\u044c\u0442\u0440\u043e\u0432, \u0447\u0442\u043e\u0431\u044b \u0443\u0432\u0438\u0434\u0435\u0442\u044c \u0431\u043e\u043b\u044c\u0448\u0435.", "Clear some filters to see more.")}
            </p>
          )}
        </div>
      )}
      {error && (
        <div className="flex flex-col items-center gap-3 border-t border-[#d2c3a8]/15 py-8 text-sm text-[#a49b8e]" role="alert">
          <span>{l("Не удалось загрузить следующую страницу.", "Could not load the next page.")}</span>
          <button className="border border-[#a33734]/70 px-5 py-2 text-sm text-[#ddd3c2] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#d78a80]" type="button" onClick={loadMore}>{l("Повторить", "Retry")}</button>
        </div>
      )}
    </>
  );
}
