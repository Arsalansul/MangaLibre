"use client";

import Link from "next/link";
import { useState, useEffect, useRef } from "react";
import { useQuery, useQueryClient } from "react-query";
import { fetchReadProgress, fetchTitleChapters, fetchTitleSources } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Chapter, TitleSource } from "@/types/types";
import { ArrowDownAZ, ArrowRight, ArrowUpAZ, Check, ChevronDown, LayoutGrid, Library, List } from "lucide-react";
import { TeamVerifiedBadge } from "@/components/team-verified-badge";
import { localize, useUiLocale } from "@/stores/ui-locale";
import { chapterLanguageLabel, languageCoverage } from "@/lib/chapter-language";

interface ChapterListProps {
  titleId: number;
  initialChapters: Chapter[];
  initialSources: TitleSource[];
}

// Shared with the reader, which stores the translation of the chapter being
// read. Renamed away from the old `webmanga:source:` on purpose: a stored
// "local" now names a shelf two teams share rather than a translation, and a
// key nobody reads is better than one that silently resolves to the wrong team.
const TRANSLATION_STORAGE_PREFIX = "webmanga:translation:";

type ViewMode = "list" | "grid";
type SortDirection = "asc" | "desc";

const compareChapters = (left: Chapter, right: Chapter) => {
  // Chapter suffixes are sequence components on sources such as MangaKatana:
  // 315.10 follows 315.9; treating the value as a decimal puts it by 315.1.
  const byNumber = left.chapter_number.localeCompare(right.chapter_number, undefined, { numeric: true });
  return byNumber || left.language.localeCompare(right.language);
};

const sourceCounts = (sources: TitleSource[]) => sources
  .map((source) => `${source.translation_key}:${source.chapters_count}:${source.refresh_error}`)
  .sort()
  .join("|");

const publishedDate = (value: string | null | undefined, locale: "ru" | "en") => {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return new Intl.DateTimeFormat(locale === "ru" ? "ru-RU" : "en-US", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  }).format(date);
};

export function ChapterList({ titleId, initialChapters, initialSources }: ChapterListProps) {
  const [viewMode, setViewMode] = useState<ViewMode>("list");
  const [sortDirection, setSortDirection] = useState<SortDirection>("asc");
  const [selectedLanguage, setSelectedLanguage] = useState<string | null>(null);
  const [selectedTranslation, setSelectedTranslation] = useState<string | null>(null);
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const { isAuthenticated } = useAuth();
  const queryClient = useQueryClient();

  // Carry over the translation the reader last chose here or in the reader
  // itself, so the list they left is the list they come back to instead of
  // whichever team or site the coverage vote happens to favour.
  useEffect(() => {
    try {
      setSelectedTranslation(localStorage.getItem(`${TRANSLATION_STORAGE_PREFIX}${titleId}`));
    } catch {
      // Storage can be unavailable; the coverage vote still picks one.
    }
  }, [titleId]);

  const { data: chapters = initialChapters, isFetching: chaptersLoading } = useQuery(
    ["chapters", titleId, selectedTranslation],
    () => fetchTitleChapters(titleId, { source: selectedTranslation ?? undefined }),
    { initialData: selectedTranslation ? undefined : initialChapters, keepPreviousData: true },
  );
  const { data: sources = initialSources } = useQuery(
    ["title-sources", titleId],
    () => fetchTitleSources(titleId),
    {
      initialData: initialSources,
      refetchInterval: (data) => data?.some((source) => source.refresh_pending) ? 2000 : false,
    },
  );
  const previousSourceState = useRef({
    counts: sourceCounts(initialSources),
    pending: initialSources.some((source) => source.refresh_pending),
  });
  useEffect(() => {
    const nextState = {
      counts: sourceCounts(sources),
      pending: sources.some((source) => source.refresh_pending),
    };
    const chaptersChanged = previousSourceState.current.counts !== nextState.counts;
    const refreshFinished = previousSourceState.current.pending && !nextState.pending;
    previousSourceState.current = nextState;
    if (chaptersChanged || refreshFinished) {
      void queryClient.invalidateQueries(["chapters", titleId]);
    }
  }, [queryClient, sources, titleId]);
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

  // No sync on mount any more. Every visit used to block the list on a full
  // provider fetch -- one the reader never asked for, on a site we do not
  // control, so an unreachable one cost seconds of "Главы загружаются...".
  // The title shell now requests that refresh after browser hydration instead.
  const showEmpty = chapters.length > 0 ? "ready" : chaptersLoading ? "loading" : "empty";
  // Counted over every translation, so the number is a fact about the title:
  // switching to a team that has done 40 of 116 chapters must not make the
  // other 76 look like they stopped existing.
  const languages = languageCoverage(chapters, sources);
  const activeLanguage = selectedLanguage && languages.some(({ language }) => language === selectedLanguage)
    ? selectedLanguage
    : languages[0]?.language ?? null;
  const orderedChapters = chapters
    .filter((chapter) => !activeLanguage || chapter.language.toLowerCase() === activeLanguage)
    .sort((left, right) => {
    const result = compareChapters(left, right);
    return sortDirection === "asc" ? result : -result;
    });
  // Only the translations publishing the language on screen: switching to one
  // that has no chapters in it would empty the list the reader is looking at.
  const translations = sources.filter(
    (source) => !activeLanguage || source.language.toLowerCase() === activeLanguage,
  );
  // Show the translation the list actually came from, which stays the coverage
  // vote's pick until the reader overrides it.
  const activeKey = orderedChapters[0]?.translation_key ?? null;
  const activeTranslation = translations.find((source) => source.translation_key === activeKey) ?? null;
  // Teams and sites are one flat choice -- a reader picking a translation does
  // not care which of the two kinds it is -- but they are labelled apart in the
  // open list, where "MangaDex" and a team name would otherwise read alike.
  const teamTranslations = translations.filter((source) => source.team_slug);
  const siteTranslations = translations.filter((source) => !source.team_slug);
  const widestCoverage = Math.max(0, ...translations.map((source) => source.chapters_count));
  // The language tab counts the whole title, so this is the only place the
  // chosen translation's own reach is stated -- and it is stated exactly when
  // that is the news: what is on screen is not everything the language has.
  const showCoverage = activeTranslation !== null && activeTranslation.chapters_count < widestCoverage;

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

  const changeTranslation = (key: string) => {
    setSelectedTranslation(key);
    try {
      localStorage.setItem(`${TRANSLATION_STORAGE_PREFIX}${titleId}`, key);
    } catch {
      // Storage can be unavailable; the choice still holds for this visit.
    }
  };

  // The tabs now offer every language the title has, so one of them can be a
  // language the translation on screen never publishes. Clicking it carries the
  // reader to the fullest translation that does, because a language tab
  // promising 116 chapters and then showing none is worse than a team swap.
  const changeLanguage = (language: string) => {
    setSelectedLanguage(language);
    if (!selectedTranslation) return;
    const current = sources.find((source) => source.translation_key === selectedTranslation);
    if (current && current.language.toLowerCase() === language) return;
    const inLanguage = sources.filter((source) => source.language.toLowerCase() === language);
    if (!inLanguage.length) return;
    changeTranslation(
      inLanguage.reduce((best, source) => (source.chapters_count > best.chapters_count ? source : best)).translation_key,
    );
  };

  const translationOption = (source: TitleSource) => (
    <option
      key={source.translation_key}
      value={source.translation_key}
      disabled={source.refresh_pending || (source.refresh_error && source.chapters_count === 0)}
    >
      {source.source_name} — {source.refresh_pending
        ? l("обновляется…", "updating…")
        : source.refresh_error
          ? source.chapters_count > 0
            ? `${source.chapters_count} ${l("гл.", "ch.")} · ${l("ошибка обновления", "update failed")}`
            : l("ошибка обновления", "update failed")
          : `${source.chapters_count} ${l("гл.", "ch.")}`}
    </option>
  );

  return (
    <div>
      {/* Toolbar */}
      <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex w-full flex-col items-stretch gap-2 sm:w-auto sm:flex-row sm:flex-wrap sm:items-center">
        <div className="flex flex-wrap gap-2" role="tablist" aria-label={l("Язык глав", "Chapter language")}>
          {languages.map(({ language, count }) => <button
            key={language}
            type="button"
            role="tab"
            aria-selected={activeLanguage === language}
            className={`inline-flex h-8 items-center gap-1.5 rounded-md border px-2.5 text-xs font-semibold tracking-wide transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#d78a80] ${activeLanguage === language ? "border-[#a33734] bg-[#a33734] text-[#fff8eb]" : "border-[#d2c3a8]/25 bg-[#151715] text-[#cfc4b0] hover:border-[#a33734]/70 hover:text-[#eee6d8]"}`}
            onClick={() => changeLanguage(language)}
          >{chapterLanguageLabel(language)} <span className="tabular-nums opacity-75">{count}</span></button>)}
        </div>
        {translations.length > 0 && (
          <>
            {/* The language tabs filter what is already on screen, the translation
                picks where the list comes from — two different kinds of choice, so
                they get a rule between them instead of sitting flush like one more
                tab. Hidden below `sm`, where the two sit on separate rows anyway. */}
            <span className="mx-1 hidden h-5 w-px bg-[#d2c3a8]/20 sm:inline-block" aria-hidden />
            <div className="relative inline-flex h-11 w-full items-center gap-1.5 rounded-md border border-[#d2c3a8]/25 bg-[#151715] pl-2.5 pr-7 text-xs text-[#cfc4b0] transition-colors hover:border-[#a33734]/70 hover:text-[#eee6d8] focus-within:ring-2 focus-within:ring-[#d78a80] sm:h-8 sm:w-auto">
              {activeTranslation?.team_slug ? (
                <span className="flex h-5 w-5 shrink-0 items-center justify-center overflow-hidden rounded-full bg-[#2b2d29] text-[10px] font-semibold text-[#a8a08f]">
                  {activeTranslation.team_avatar_url
                    ? <img src={activeTranslation.team_avatar_url} alt="" className="h-full w-full object-cover" />
                    : <span aria-hidden>{activeTranslation.source_name.trim().charAt(0).toUpperCase() || "?"}</span>}
                </span>
              ) : <Library className="h-3.5 w-3.5 shrink-0 text-[#a8a08f]" aria-hidden />}
              {/* The native select is kept for its keyboard handling and its native
                  picker on touch, but laid over an invisible layer: that frees the
                  closed state to show the name alone, while the chapter counts —
                  the reason to switch at all — stay in the open list. Otherwise the
                  count sits right next to the identical count on the language tab. */}
              <span className="max-w-40 truncate font-semibold">{activeTranslation?.source_name ?? l("Перевод", "Translation")}</span>
              {activeTranslation?.team_is_verified && <TeamVerifiedBadge className="h-3.5 w-3.5 shrink-0 text-[#d78a80]" />}
              {showCoverage && (
                <span className="shrink-0 tabular-nums text-[#a8a08f]">· {activeTranslation?.chapters_count}</span>
              )}
              {activeTranslation?.refresh_error && (
                <span
                  className="shrink-0 font-semibold text-[#d78a80]"
                  title={l("Не удалось обновить список глав", "Could not update the chapter list")}
                >{l("Ошибка", "Error")}</span>
              )}
              <ChevronDown className="pointer-events-none absolute right-2 h-3.5 w-3.5 text-[#a8a08f]" aria-hidden />
              <select
                value={activeKey ?? ""}
                onChange={(event) => changeTranslation(event.target.value)}
                className="absolute inset-0 h-full w-full cursor-pointer opacity-0 focus:outline-none"
                aria-label={l("Выбрать перевод", "Choose translation")}
              >
                {teamTranslations.length > 0 && siteTranslations.length > 0 ? (
                  <>
                    <optgroup label={l("Команды MangaLibre", "MangaLibre teams")}>
                      {teamTranslations.map(translationOption)}
                    </optgroup>
                    <optgroup label={l("Другие сайты", "Other sites")}>
                      {siteTranslations.map(translationOption)}
                    </optgroup>
                  </>
                ) : translations.map(translationOption)}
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
            const date = publishedDate(ch.published_at, locale);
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
                {date && (
                  <time
                    dateTime={ch.published_at ?? undefined}
                    className="text-[11px] tabular-nums text-[#8f897c] sm:text-xs"
                    title={l("Опубликовано на источнике", "Published by the source")}
                  >
                    {date}
                  </time>
                )}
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
            const date = publishedDate(ch.published_at, locale);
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
              {date && (
                <time
                  dateTime={ch.published_at ?? undefined}
                  className="mt-1.5 block text-[10px] tabular-nums text-[#8f897c]"
                  title={l("Опубликовано на источнике", "Published by the source")}
                >
                  {date}
                </time>
              )}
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
