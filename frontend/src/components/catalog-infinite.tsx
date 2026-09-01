"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { fetchCatalog } from "@/lib/api";
import { TitleCard } from "@/components/title-card";
import type { Title } from "@/types/types";
import { useTitleLanguage, type TitleLanguage } from "@/lib/title-language";
import { localize, useUiLocale } from "@/stores/ui-locale";

const REQUEST_LIMIT = 24;

interface CatalogInfiniteProps {
  initialItems: Title[];
  initialTotal: number;
  initialPage: number;
  sort: string;
  type: string;
  status: string;
  order: "asc" | "desc";
  year?: number;
  genre: string;
  tag: string;
  age: string;
  minRating?: number;
  minChapters?: number;
  titleLanguage: string;
}

function getTitleKey(title: Title) {
  return String(title.mangadex_id ?? title.id);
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
  age,
  minRating,
  minChapters,
  titleLanguage,
}: CatalogInfiniteProps) {
  const setTitleLanguage = useTitleLanguage((state) => state.setLanguage);
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [items, setItems] = useState(initialItems);
  const [page, setPage] = useState(initialPage);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
  const initialHasMore = initialPage * REQUEST_LIMIT < initialTotal;
  const [hasMore, setHasMore] = useState(initialHasMore);
  const loaderRef = useRef<HTMLDivElement | null>(null);
  const itemsRef = useRef(initialItems);
  const pageRef = useRef(initialPage);
  const loadingRef = useRef(false);
  const hasMoreRef = useRef(initialHasMore);

  useEffect(() => {
    if (titleLanguage) setTitleLanguage(titleLanguage as TitleLanguage);
  }, [setTitleLanguage, titleLanguage]);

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
      genre: genre || undefined,
      tag: tag || undefined,
      age: age === "safe" || age === "adult" ? age : undefined,
      min_rating: minRating,
      min_chapters: minChapters,
      title_language: titleLanguage || undefined,
    })
      .then((data) => {
        const seen = new Set(itemsRef.current.map(getTitleKey));
        const nextItems = data.items.filter((title) => !seen.has(getTitleKey(title)));

        if (!nextItems.length) {
          hasMoreRef.current = false;
          setHasMore(false);
          return;
        }

        const merged = [...itemsRef.current, ...nextItems];
        itemsRef.current = merged;
        setItems(merged);
        pageRef.current = nextPage;
        setPage(nextPage);

        const shouldContinue = nextPage * REQUEST_LIMIT < data.total;
        hasMoreRef.current = shouldContinue;
        setHasMore(shouldContinue);

      })
      .catch((error) => {
        console.error("catalog request error", error);
        setError(true);
      })
      .finally(() => {
        loadingRef.current = false;
        setLoading(false);
      });
  }, [sort, order, type, status, year, genre, tag, age, minRating, minChapters, titleLanguage]);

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

    window.addEventListener("scroll", onScroll);
    return () => window.removeEventListener("scroll", onScroll);
  }, [loadMore]);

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
      {error && (
        <div className="flex flex-col items-center gap-3 border-t border-[#d2c3a8]/15 py-8 text-sm text-[#a49b8e]" role="alert">
          <span>{l("Не удалось загрузить следующую страницу.", "Could not load the next page.")}</span>
          <button className="border border-[#a33734]/70 px-5 py-2 text-sm text-[#ddd3c2] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#d78a80]" type="button" onClick={loadMore}>{l("Повторить", "Retry")}</button>
        </div>
      )}
    </>
  );
}
