"use client";

import Link from "next/link";
import { useState, useEffect } from "react";
import { useQuery, useQueryClient } from "react-query";
import { syncTitleChapters, fetchReadProgress, fetchTitleChapters, fetchTitleSources } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Chapter } from "@/types/types";
import { ArrowDownAZ, ArrowRight, ArrowUpAZ, Check, ChevronDown, LayoutGrid, Library, List } from "lucide-react";
import { localize, useUiLocale } from "@/stores/ui-locale";
import { chapterLanguageLabel, chapterLanguages } from "@/lib/chapter-language";

interface ChapterListProps {
  titleId: number;
  initialChapters: Chapter[];
}

// Shared with the reader, which stores the source of the chapter being read.
const SOURCE_STORAGE_PREFIX = "webmanga:source:";

type ViewMode = "list" | "grid";
type SortDirection = "asc" | "desc";

const compareChapters = (left: Chapter, right: Chapter) => {
  const leftNumber = Number.parseFloat(left.chapter_number);
  const rightNumber = Number.parseFloat(right.chapter_number);
  const leftIsNumber = Number.isFinite(leftNumber);
  const rightIsNumber = Number.isFinite(rightNumber);

  if (leftIsNumber && rightIsNumber && leftNumber !== rightNumber) return leftNumber - rightNumber;
  if (leftIsNumber !== rightIsNumber) return leftIsNumber ? -1 : 1;
  const byNumber = left.chapter_number.localeCompare(right.chapter_number, undefined, { numeric: true });
  return byNumber || left.language.localeCompare(right.language);
};

export function ChapterList({ titleId, initialChapters }: ChapterListProps) {
  const [viewMode, setViewMode] = useState<ViewMode>("list");
  const [sortDirection, setSortDirection] = useState<SortDirection>("asc");
  const [selectedLanguage, setSelectedLanguage] = useState<string | null>(null);
  const [selectedSource, setSelectedSource] = useState<string | null>(null);
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [syncState, setSyncState] = useState<"idle" | "syncing" | "done">("idle");
  const queryClient = useQueryClient();
  const { isAuthenticated } = useAuth();

  // Carry over the source the reader last chose here or in the reader itself, so
  // the list they left is the list they come back to instead of the site the
  // coverage vote happens to favour.
  useEffect(() => {
    try {
      setSelectedSource(localStorage.getItem(`${SOURCE_STORAGE_PREFIX}${titleId}`));
    } catch {
      // Storage can be unavailable; the coverage vote still picks a source.
    }
  }, [titleId]);

  const { data: chapters = initialChapters } = useQuery(
    ["chapters", titleId, selectedSource],
    () => fetchTitleChapters(titleId, { source: selectedSource ?? undefined }),
    { initialData: selectedSource ? undefined : initialChapters, keepPreviousData: true },
  );
  const { data: sources = [] } = useQuery(["title-sources", titleId], () => fetchTitleSources(titleId));
  // Always refetched on mount: the reader marks chapters read under the same key,
  // and coming back to a list that still calls the last chapter unread is worse
  // than the one request it costs.
  const { data: readProgress } = useQuery(
    ["read-progress", titleId],
    () => fetchReadProgress(titleId),
    { enabled: isAuthenticated, refetchOnMount: "always" },
  );
  // Progress names logical chapters, the identity every source shares. Matching
  // on `chapter.id` would forget the whole history the moment a reader switched
  // source, since each site's row for chapter 42 has its own id.
  const readIds = new Set(readProgress?.read_logical_chapters ?? []);
  const isRead = (chapter: Chapter) =>
    Boolean(chapter.logical_chapter_id && readIds.has(chapter.logical_chapter_id));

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
  const languages = chapterLanguages(chapters);
  const activeLanguage = selectedLanguage && languages.some(({ language }) => language === selectedLanguage)
    ? selectedLanguage
    : languages[0]?.language ?? null;
  const orderedChapters = chapters
    .filter((chapter) => !activeLanguage || chapter.language.toLowerCase() === activeLanguage)
    .sort((left, right) => {
    const result = compareChapters(left, right);
    return sortDirection === "asc" ? result : -result;
    });
  // Only the sources publishing the language on screen: switching to one that
  // has no chapters in it would empty the list the reader is looking at.
  const sourcesForLanguage = sources.filter(
    (source) => !activeLanguage || source.language.toLowerCase() === activeLanguage,
  );
  // Show the source the list actually came from, which stays the coverage vote's
  // pick until the reader overrides it.
  const activeSource = orderedChapters[0]?.source_key ?? null;
  const activeSourceName = sourcesForLanguage.find((source) => source.source_key === activeSource)?.source_name;

  // Where the reader stopped is a fact about the story, not about the sort they
  // happen to have on, so the frontier is read off the ascending order either
  // way. On a list of a thousand rows this is the answer worth showing: marking
  // nine hundred rows as read says far less than pointing at the next one.
  const readCount = orderedChapters.filter(isRead).length;
  const ascending = sortDirection === "asc" ? orderedChapters : [...orderedChapters].reverse();
  const nextUnread = ascending.find((chapter) => !isRead(chapter)) ?? null;
  const showProgress = isAuthenticated && readCount > 0 && orderedChapters.length > 0;
  const readSummary = l(
    `Прочитано ${readCount} из ${orderedChapters.length}`,
    `${readCount} of ${orderedChapters.length} read`,
  );

  const changeSource = (sourceKey: string) => {
    setSelectedSource(sourceKey);
    try {
      localStorage.setItem(`${SOURCE_STORAGE_PREFIX}${titleId}`, sourceKey);
    } catch {
      // Storage can be unavailable; the choice still holds for this visit.
    }
  };

  return (
    <div>
      {/* Toolbar */}
      <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex flex-wrap items-center gap-2">
        <div className="flex flex-wrap gap-2" role="tablist" aria-label={l("Язык глав", "Chapter language")}>
          {languages.map(({ language, count }) => <button
            key={language}
            type="button"
            role="tab"
            aria-selected={activeLanguage === language}
            className={`inline-flex h-8 items-center gap-1.5 rounded-md border px-2.5 text-xs font-semibold tracking-wide transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#d78a80] ${activeLanguage === language ? "border-[#a33734] bg-[#a33734] text-[#fff8eb]" : "border-[#d2c3a8]/25 bg-[#151715] text-[#cfc4b0] hover:border-[#a33734]/70 hover:text-[#eee6d8]"}`}
            onClick={() => setSelectedLanguage(language)}
          >{chapterLanguageLabel(language)} <span className="tabular-nums opacity-75">{count}</span></button>)}
        </div>
        {sourcesForLanguage.length > 1 && (
          <>
            {/* The language tabs filter what is already on screen, the source picks
                where the list comes from — two different kinds of choice, so they
                get a rule between them instead of sitting flush like one more tab. */}
            <span className="mx-1 h-5 w-px bg-[#d2c3a8]/20" aria-hidden />
            <div className="relative inline-flex h-8 items-center gap-1.5 rounded-md border border-[#d2c3a8]/25 bg-[#151715] pl-2.5 pr-7 text-xs text-[#cfc4b0] transition-colors hover:border-[#a33734]/70 hover:text-[#eee6d8] focus-within:ring-2 focus-within:ring-[#d78a80]">
              <Library className="h-3.5 w-3.5 shrink-0 text-[#a8a08f]" aria-hidden />
              {/* The native select is kept for its keyboard handling and its native
                  picker on touch, but laid over an invisible layer: that frees the
                  closed state to show the name alone, while the chapter counts —
                  the reason to switch at all — stay in the open list. Otherwise the
                  count sits right next to the identical count on the language tab. */}
              <span className="max-w-40 truncate font-semibold">{activeSourceName ?? l("Источник", "Source")}</span>
              <ChevronDown className="pointer-events-none absolute right-2 h-3.5 w-3.5 text-[#a8a08f]" aria-hidden />
              <select
                value={activeSource ?? ""}
                onChange={(event) => changeSource(event.target.value)}
                className="absolute inset-0 h-full w-full cursor-pointer opacity-0 focus:outline-none"
                aria-label={l("Источник глав", "Chapter source")}
              >
                {sourcesForLanguage.map((source) => (
                  <option key={source.source_key} value={source.source_key}>
                    {source.source_name} — {source.chapters_count} {l("гл.", "ch.")}
                  </option>
                ))}
              </select>
            </div>
          </>
        )}
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            className="inline-flex h-8 items-center gap-1.5 rounded-md bg-muted px-2.5 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground"
            onClick={() => setSortDirection((direction) => direction === "asc" ? "desc" : "asc")}
            title={sortDirection === "asc" ? l("Сортировка: по возрастанию", "Sort: ascending") : l("Сортировка: по убыванию", "Sort: descending")}
            aria-label={sortDirection === "asc" ? l("Сортировка глав по возрастанию", "Sort chapters ascending") : l("Сортировка глав по убыванию", "Sort chapters descending")}
          >
            {sortDirection === "asc" ? <ArrowUpAZ className="h-4 w-4" /> : <ArrowDownAZ className="h-4 w-4" />}
            <span>{sortDirection === "asc" ? l("По возрастанию", "Ascending") : l("По убыванию", "Descending")}</span>
          </button>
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
      </div>

      {/* Where the reader is. Placed above the list rather than inside it so it
          is found without scrolling a thousand rows, and carrying the accent fill
          alone: the row it points at is marked with a rule and a word, so the
          page has one loud call to action instead of two competing ones. */}
      {showProgress && (
        <div className="mb-4 flex flex-wrap items-center gap-x-4 gap-y-3 rounded-md border border-[#d2c3a8]/20 border-l-2 border-l-[#a33734] bg-[#151715] py-3 pl-[14px] pr-4">
          <div className="min-w-0 flex-1">
            <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-[#a8a08f]">
              {nextUnread ? l("Продолжить чтение", "Continue reading") : l("Всё прочитано", "All caught up")}
            </p>
            <p className="mt-1 truncate text-sm font-medium text-[#eee6d8]">
              {nextUnread
                ? `${l("Глава", "Chapter")} ${nextUnread.chapter_number}${nextUnread.name ? ` · ${nextUnread.name}` : ""}`
                : l("Новые главы появятся здесь", "New chapters will show up here")}
            </p>
          </div>
          <div className="flex items-center gap-4">
            <div className="text-right" title={readSummary}>
              <p className="text-xs tabular-nums text-[#cfc4b0]">
                <span className="sr-only">{readSummary}</span>
                <span aria-hidden>{readCount} / {orderedChapters.length}</span>
              </p>
              <div className="mt-1.5 hidden h-1 w-28 overflow-hidden rounded-full bg-[#2b2d29] sm:block" aria-hidden>
                {/* A floor of a few pixels: on a thousand-chapter title the first
                    dozen round to nothing, and a bar reading zero says the reader
                    has not started when they have. */}
                <div className="h-full rounded-full bg-[#a33734]" style={{ width: `${Math.round(readCount / orderedChapters.length * 100)}%`, minWidth: "4px" }} />
              </div>
            </div>
            {nextUnread && (
              <Link
                href={nextUnread.external_url || `/read/${titleId}/${nextUnread.id}`}
                target={nextUnread.external_url ? "_blank" : undefined}
                rel={nextUnread.external_url ? "noopener noreferrer" : undefined}
                className="inline-flex h-9 shrink-0 items-center gap-1.5 rounded-md bg-[#a33734] px-3.5 text-sm font-semibold text-[#fff8eb] transition-colors hover:bg-[#b8403b] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#d78a80]"
              >
                {l("Читать", "Read")}
                <ArrowRight className="h-4 w-4" aria-hidden />
              </Link>
            )}
          </div>
        </div>
      )}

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
          {orderedChapters.map((ch) => {
            // Read rows step back instead of collecting a badge each: the scan is
            // for the first row still at full strength, and adding ink to the
            // nine hundred behind it would bury the handful that are left.
            const read = isRead(ch);
            const isNext = nextUnread?.id === ch.id && readCount > 0;
            return (
            <Link
              key={ch.id}
              href={ch.external_url || `/read/${titleId}/${ch.id}`}
              target={ch.external_url ? "_blank" : undefined}
              rel={ch.external_url ? "noopener noreferrer" : undefined}
              className={`flex items-center justify-between gap-3 rounded-md p-3 transition-colors hover:bg-muted ${isNext ? "border-l-2 border-[#a33734] bg-[#a33734]/[0.08] pl-[10px]" : ""}`}
            >
              <div className="flex items-center gap-3 min-w-0">
                <span className={`text-sm font-medium shrink-0 ${read ? "text-muted-foreground" : ""}`}>{l("Глава", "Chapter")} {ch.chapter_number}</span>
                <span className="rounded border border-border px-1.5 py-0.5 text-[11px] font-semibold leading-none text-muted-foreground" aria-label={l(`Язык: ${ch.language}`, `Language: ${ch.language}`)}>{chapterLanguageLabel(ch.language)}</span>
                {ch.name && (
                  <span className="text-sm text-muted-foreground truncate">«{ch.name}»</span>
                )}
              </div>
              <span className="flex shrink-0 items-center gap-2.5">
                {isNext && <span className="text-xs font-semibold text-[#e08b80]">{l("Продолжить", "Continue")}</span>}
                {read && <Check className="h-4 w-4 text-muted-foreground" role="img" aria-label={l("Прочитано", "Read")} />}
              </span>
            </Link>
          );
          })}
        </div>
      ) : (
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 gap-3">
          {orderedChapters.map((ch) => {
            // The big number carries the state here: bright red for what is left,
            // grey for what is behind. A ring rather than a border on the next
            // one, so the card does not grow a pixel out of the grid.
            const read = isRead(ch);
            const isNext = nextUnread?.id === ch.id && readCount > 0;
            return (
            <Link
              key={ch.id}
              href={ch.external_url || `/read/${titleId}/${ch.id}`}
              target={ch.external_url ? "_blank" : undefined}
              rel={ch.external_url ? "noopener noreferrer" : undefined}
              className={`card relative transition-all p-3 text-center group ${isNext ? "ring-1 ring-[#a33734]" : ""}`}
            >
              {read && <Check className="absolute right-1.5 top-1.5 h-3.5 w-3.5 text-muted-foreground" role="img" aria-label={l("Прочитано", "Read")} />}
              <div className={`text-lg font-bold group-hover:scale-110 transition-transform ${read ? "text-muted-foreground" : "text-primary"}`}>
                {ch.chapter_number}
              </div>
              <div className="mt-1 text-[11px] font-semibold tracking-wide text-muted-foreground">{chapterLanguageLabel(ch.language)}</div>
              {ch.name && (
                <div className="text-xs text-muted-foreground mt-1 line-clamp-2">
                  {ch.name}
                </div>
              )}
            </Link>
          );
          })}
        </div>
      )}
    </div>
  );
}
