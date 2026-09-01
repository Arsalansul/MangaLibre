"use client";

import Link from "next/link";
import { useState, useEffect } from "react";
import { useQuery, useQueryClient } from "react-query";
import { syncTitleChapters, fetchTitleChapters } from "@/lib/api";
import type { Chapter } from "@/types/types";
import { LayoutGrid, List } from "lucide-react";
import { localize, useUiLocale } from "@/stores/ui-locale";

interface ChapterListProps {
  titleId: number;
  initialChapters: Chapter[];
}

type ViewMode = "list" | "grid";

export function ChapterList({ titleId, initialChapters }: ChapterListProps) {
  const [viewMode, setViewMode] = useState<ViewMode>("list");
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [syncState, setSyncState] = useState<"idle" | "syncing" | "done">("idle");
  const queryClient = useQueryClient();

  const { data: chapters = initialChapters } = useQuery(
    ["chapters", titleId],
    () => fetchTitleChapters(titleId),
    { initialData: initialChapters },
  );

  // Автоматическая синхронизация глав при заходе на страницу
  useEffect(() => {
    let cancelled = false;
    setSyncState("syncing");
    syncTitleChapters(titleId)
      .then(() => {
        if (!cancelled) {
          setSyncState("done");
          queryClient.invalidateQueries(["chapters", titleId]);
        }
      })
      .catch(() => {
        if (!cancelled) setSyncState("done");
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [titleId]);

  const showEmpty =
    syncState === "done" && chapters.length === 0 ? "empty" :
    chapters.length === 0 ? "loading" : "ready";

  return (
    <div>
      {/* Toolbar — только переключатель вида */}
      <div className="flex items-center justify-end mb-4">
        <div className="flex items-center gap-1 bg-muted rounded-md p-1">
          <button
            className={`p-1.5 rounded transition-colors ${viewMode === "list" ? "bg-background text-primary" : "text-muted-foreground"}`}
            onClick={() => setViewMode("list")}
            title={l("Список", "List")}
          >
            <List className="w-4 h-4" />
          </button>
          <button
            className={`p-1.5 rounded transition-colors ${viewMode === "grid" ? "bg-background text-primary" : "text-muted-foreground"}`}
            onClick={() => setViewMode("grid")}
            title={l("Мозаика", "Grid")}
          >
            <LayoutGrid className="w-4 h-4" />
          </button>
        </div>
      </div>

      {/* Chapters */}
      {showEmpty === "loading" ? (
        <div className="text-center py-12 text-muted-foreground">
          <p>{l("Главы загружаются...", "Loading chapters...")}</p>
        </div>
      ) : showEmpty === "empty" ? (
        <div className="text-center py-12 text-muted-foreground">
          <p>{l("Глав пока нет", "No chapters yet")}</p>
          <p className="text-sm mt-1">{l("Загляните позже — переводы появляются постепенно", "Check back later — translations appear gradually")}</p>
        </div>
      ) : viewMode === "list" ? (
        <div className="space-y-2">
          {chapters.map((ch) => (
            <Link
              key={ch.id}
              href={ch.external_url || `/read/${titleId}/${ch.id}`}
              target={ch.external_url ? "_blank" : undefined}
              rel={ch.external_url ? "noopener noreferrer" : undefined}
              className="flex items-center justify-between p-3 rounded-md hover:bg-muted transition-colors"
            >
              <div className="flex items-center gap-3 min-w-0">
                <span className="text-sm font-medium shrink-0">{l("Глава", "Chapter")} {ch.chapter_number}</span>
                {ch.name && (
                  <span className="text-sm text-muted-foreground truncate">«{ch.name}»</span>
                )}
              </div>
            </Link>
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 gap-3">
          {chapters.map((ch) => (
            <Link
              key={ch.id}
              href={ch.external_url || `/read/${titleId}/${ch.id}`}
              target={ch.external_url ? "_blank" : undefined}
              rel={ch.external_url ? "noopener noreferrer" : undefined}
              className="card hover:border-primary/50 transition-all p-3 text-center group"
            >
              <div className="text-lg font-bold text-primary group-hover:scale-110 transition-transform">
                {ch.chapter_number}
              </div>
              {ch.name && (
                <div className="text-xs text-muted-foreground mt-1 line-clamp-2">
                  {ch.name}
                </div>
              )}
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
