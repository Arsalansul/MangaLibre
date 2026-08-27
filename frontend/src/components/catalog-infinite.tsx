"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { fetchCatalog } from "@/lib/api";
import { TitleCard } from "@/components/title-card";
import type { Title } from "@/types/types";

const REQUEST_LIMIT = 24;

interface CatalogInfiniteProps {
  initialItems: Title[];
  initialTotal: number;
  initialPage: number;
  sort: string;
  type: string;
  status: string;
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
}: CatalogInfiniteProps) {
  const [items, setItems] = useState(initialItems);
  const [page, setPage] = useState(initialPage);
  const [loading, setLoading] = useState(false);
  const [hasMore, setHasMore] = useState(initialTotal > initialItems.length);
  const loaderRef = useRef<HTMLDivElement | null>(null);
  const itemsRef = useRef(initialItems);
  const pageRef = useRef(initialPage);
  const loadingRef = useRef(false);
  const hasMoreRef = useRef(initialTotal > initialItems.length);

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
    setHasMore(initialTotal > initialItems.length);
    itemsRef.current = initialItems;
    pageRef.current = initialPage;
    hasMoreRef.current = initialTotal > initialItems.length;
  }, [initialItems, initialTotal, initialPage]);

  const loadMore = useCallback(() => {
    if (loadingRef.current || !hasMoreRef.current) {
      return;
    }

    const nextPage = pageRef.current + 1;
    loadingRef.current = true;
    setLoading(true);

    console.log("catalog request", {
      currentPage: pageRef.current,
      nextPage,
      limit: REQUEST_LIMIT,
      sort,
      type,
      status,
    });

    fetchCatalog({
      page: nextPage,
      limit: REQUEST_LIMIT,
      sort,
      type: type || undefined,
      status: status || undefined,
    })
      .then((data) => {
        const seen = new Set(itemsRef.current.map(getTitleKey));
        const nextItems = data.items.filter((title) => !seen.has(getTitleKey(title)));

        console.log("catalog response", {
          requestedPage: nextPage,
          total: data.total,
          received: data.items.length,
          unique: nextItems.length,
          sampleIds: nextItems.slice(0, 8).map((title) => title.id),
        });

        if (!nextItems.length) {
          console.log("catalog stop: no new unique items", {
            currentPage: pageRef.current,
            nextPage,
          });
          hasMoreRef.current = false;
          setHasMore(false);
          return;
        }

        const merged = [...itemsRef.current, ...nextItems];
        itemsRef.current = merged;
        setItems(merged);
        pageRef.current = nextPage;
        setPage(nextPage);

        const shouldContinue = merged.length < data.total;
        hasMoreRef.current = shouldContinue;
        setHasMore(shouldContinue);

        console.log("catalog merged", {
          currentPage: pageRef.current,
          totalItems: merged.length,
          hasMore: shouldContinue,
        });
      })
      .catch((error) => {
        console.error("catalog request error", error);
      })
      .finally(() => {
        loadingRef.current = false;
        setLoading(false);
      });
  }, [sort, type, status]);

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
      <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-4">
        {items.map((title) => (
          <TitleCard key={getTitleKey(title)} title={title} />
        ))}
      </div>

      {hasMore && (
        <div ref={loaderRef} className="flex justify-center py-8 text-sm text-muted-foreground">
          {loading ? "Загружаем ещё…" : "Прокрутите вниз, чтобы увидеть больше"}
        </div>
      )}
    </>
  );
}
