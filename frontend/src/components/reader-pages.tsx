"use client";

import Link from "next/link";
import { Fragment } from "react";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "react-query";
import { ArrowLeft, ArrowRight, BookOpen, Bug, Check, ChevronLeft, ChevronRight, ExternalLink, GalleryVertical, Languages, Library, List, LoaderCircle, MessageCircle, PanelLeftClose, PanelRightClose, Rows3, Scroll, Users, X } from "lucide-react";
import { getLocalizedTitle, useTitleDisplayLanguage } from "@/lib/title-language";
import { useUiLocale, type UiLocale } from "@/stores/ui-locale";
import { useReaderPageView, type PageView } from "@/stores/page-view";
import { claimReadingReward, fetchChapterCommentCount, fetchChapterPages, fetchReadProgress, fetchSourceReleasePages, markChapterRead } from "@/lib/api";
import { useBugReportConfig } from "@/lib/use-bug-report-config";
import { AddToLibraryButton } from "@/components/add-to-library-button";
import { BugReportDialog } from "@/components/bug-report-dialog";
import { CommentsSection } from "@/components/comments-section";
import { ReaderPageImage } from "@/components/reader-page-image";
import { YandexAd } from "@/components/yandex-ad";
import { TeamVerifiedBadge } from "@/components/team-verified-badge";
import type { Chapter, ChapterPages, ChapterSource, Title } from "@/types/types";

interface Props {
  title: Title | null; titleId: number; chapters: Chapter[]; chapterSources: ChapterSource[];
  currentChapter: Chapter | null; previousChapter: Chapter | null; nextChapter: Chapter | null;
  /** Where the story goes on once this translation stops. Null while it has not. */
  handoffChapter: Chapter | null;
  pagesData: ChapterPages | null; pagesError: "chapterMissing" | "pagesUnavailable" | null;
}

const readerMessages = {
  ru: {
    titleFallback: "Тайтл", chapter: "Глава", unavailableChapter: "Глава недоступна", skipToPages: "К страницам главы",
    readingLanguage: "Язык чтения", chooseTranslation: "Выбрать язык перевода", chaptersAria: "Главы на языке {language}",
    chooseTranslationSource: "Выбрать перевод", translationHint: "Другая команда или сайт — если этот перевод вам не подходит",
    teamPage: "Страница команды {name}",
    chapterNavigation: "Навигация по главам", collapseChapters: "Свернуть список глав", expandChapters: "Развернуть список глав", chapterRead: "Прочитано",
    externalChapter: "Внешняя глава", backToTitle: "К странице тайтла", translation: "Перевод",
    translatorMissing: "Команда перевода не указана", onlyAvailableLanguages: "Показаны только языки с доступными главами",
    readingInfo: "Информация о чтении", nextChapter: "Следующая глава", lastChapter: "Это последняя глава", collapsePanel: "Свернуть панель",
    chapterAbsent: "нет этой главы", handoffHint: "Этот перевод заканчивается здесь — дальше переводит другая команда",
    expandInfo: "Развернуть информацию", previousChapter: "Предыдущая глава", pageAlt: "Страница {page} из {total}",
    pageShort: "Стр.", goToPage: "Перейти к странице",
    pageFailed: "Страница не загрузилась", pageRetry: "Загрузить снова",
    pageView: "Вид страниц", pageViewPages: "Страницами", pageViewStrip: "Лентой",
    externalTitle: "Эта глава опубликована на стороннем сайте", externalBody: "У главы нет страниц в читалке. Откройте официальный источник в новой вкладке — список глав останется здесь.",
    openExternal: "Открыть внешнюю главу", pagesUnavailableTitle: "Страницы сейчас недоступны", pagesUnavailable: "{source} не вернул страницы этой главы. Попробуйте обновить её позже.",
    sourceNamed: "Источник {name}", sourceUnnamed: "Источник",
    chapterMissing: "Эта глава не найдена в сохранённом списке.", backToChapters: "Вернуться к главам", emptyTitle: "В этой главе нет страниц",
    emptyBody: "{source} вернул пустую главу. Вернитесь к списку и выберите другую или попробуйте обновить данные позже.", chaptersList: "К списку глав",
    comments: "Комментарии", openComments: "Открыть комментарии главы", backToInfo: "Назад к информации",
    openCommentsCounted: "Открыть комментарии главы: {count}",
    chapterDiscussion: "Обсуждение главы", openCommentsShort: "Открыть комментарии",
    chapterDiscussionHint: "Откроются в боковой панели — место в главе не потеряется",
    firstChapter: "Это первая глава", chapterFinished: "Глава {number} прочитана",
    backToPages: "Вернуться к страницам",
    loadingChapter: "Загружаем следующую главу",
    reportProblem: "Сообщить о проблеме", reportProblemAria: "Сообщить о проблеме с этой главой",
    rewardEarned: "+{amount} Либры за завершённую главу", rewardBalance: "Баланс: {balance}", dismissReward: "Закрыть уведомление",
  },
  en: {
    titleFallback: "Title", chapter: "Chapter", unavailableChapter: "Chapter unavailable", skipToPages: "Skip to chapter pages",
    readingLanguage: "Reading language", chooseTranslation: "Choose translation language", chaptersAria: "Chapters in {language}",
    chooseTranslationSource: "Choose translation", translationHint: "Another team or site — if this translation is not for you",
    teamPage: "{name} team page",
    chapterNavigation: "Chapter navigation", collapseChapters: "Collapse chapter list", expandChapters: "Expand chapter list", chapterRead: "Read",
    externalChapter: "External chapter", backToTitle: "Back to title", translation: "Translation",
    translatorMissing: "Translation group not specified", onlyAvailableLanguages: "Only languages with available chapters are shown",
    readingInfo: "Reading information", nextChapter: "Next chapter", lastChapter: "This is the latest chapter", collapsePanel: "Collapse panel",
    chapterAbsent: "chapter unavailable", handoffHint: "This translation ends here — another team carries on",
    expandInfo: "Expand information", previousChapter: "Previous chapter", pageAlt: "Page {page} of {total}",
    pageShort: "Page", goToPage: "Go to page",
    pageFailed: "This page did not load", pageRetry: "Load again",
    pageView: "Page view", pageViewPages: "Pages", pageViewStrip: "Strip",
    externalTitle: "This chapter is published on an external site", externalBody: "This chapter has no pages in the reader. Open the official source in a new tab — the chapter list will remain here.",
    openExternal: "Open external chapter", pagesUnavailableTitle: "Pages are currently unavailable", pagesUnavailable: "{source} did not return pages for this chapter. Try refreshing it later.",
    sourceNamed: "{name}", sourceUnnamed: "The source",
    chapterMissing: "This chapter was not found in the saved list.", backToChapters: "Back to chapters", emptyTitle: "This chapter has no pages",
    emptyBody: "{source} returned an empty chapter. Choose another chapter or try refreshing the data later.", chaptersList: "Chapter list",
    comments: "Comments", openComments: "Open chapter comments", backToInfo: "Back to reading information",
    openCommentsCounted: "Open chapter comments: {count}",
    chapterDiscussion: "Chapter discussion", openCommentsShort: "Open comments",
    chapterDiscussionHint: "They open in the side panel — you keep your place in the chapter",
    firstChapter: "This is the first chapter", chapterFinished: "Chapter {number} finished",
    backToPages: "Back to the pages",
    loadingChapter: "Loading the next chapter",
    reportProblem: "Report a problem", reportProblemAria: "Report a problem with this chapter",
    rewardEarned: "+{amount} Libra for completing the chapter", rewardBalance: "Balance: {balance}", dismissReward: "Dismiss notification",
  },
} as const;

type ReaderMessageKey = keyof typeof readerMessages.ru;

function languageLabel(language: string, locale: UiLocale) {
  try {
    return new Intl.DisplayNames([locale], { type: "language" }).of(language) ?? language.toUpperCase();
  } catch {
    return language.toUpperCase();
  }
}

function chapterDistance(left: Chapter, right: Chapter) {
  const leftNumber = Number.parseFloat(left.chapter_number);
  const rightNumber = Number.parseFloat(right.chapter_number);
  return Number.isFinite(leftNumber) && Number.isFinite(rightNumber)
    ? Math.abs(leftNumber - rightNumber)
    : Number.POSITIVE_INFINITY;
}

// Which of the two panels the reader wants open is a reading preference and not
// a property of the chapter, and the reader subtree remounts on every chapter
// route.
const CHAPTERS_PANEL_KEY = "webmanga:reader-chapters-open";
const INFO_PANEL_KEY = "webmanga:reader-info-open";

// How many pages past the one being read are asked for outright. `loading=
// "lazy"` hands that decision to the browser, and Chrome's threshold is about
// 1250px below the viewport on 4G -- less than the height of a single page of
// manga rendered 900px wide. So on a phone the lookahead came to under one
// page: every page began loading at the moment the reader arrived at it, over
// the connection least able to finish in time. This window is ours instead;
// lazy stays behind it as the backstop for the rest of the chapter.
const PRELOAD_AHEAD = 3;

const READER_AD_BLOCK_IDS = (process.env.NEXT_PUBLIC_YANDEX_RTB_READER_BLOCK_IDS ?? "")
  .split(",")
  .map((id) => id.trim())
  .filter(Boolean)
  .slice(0, 5);
const INLINE_AD_AFTER_PAGES = [12, 24, 36];
const INLINE_AD_END_BUFFER = 6;

// A single move leaves enough of the old frame visible for the eye to keep its
// place. Holding a key advances at a separate, steady reading pace rather than
// inheriting the operating system's much faster keyboard-repeat rate.
const GLIDE_MAX_MS = 850;
const GLIDE_SPRING_FREQUENCY = 8;
const KEYBOARD_SCROLL_STEP_RATIO = 0.62;
const KEYBOARD_SCROLL_HOLD_SPEED_RATIO = 0.9;
const KEYBOARD_SCROLL_HOLD_STEP_RATIO = 0.22;
const KEYBOARD_SCROLL_MAX_LEAD_RATIO = 0.75;
const KEYBOARD_SCROLL_HOLD_DELAY_MS = 420;
const KEYBOARD_SCROLL_HOLD_INTERVAL_MS = 240;
const KEYBOARD_PAGE_HOLD_DELAY_MS = 500;
const KEYBOARD_PAGE_HOLD_INTERVAL_MS = 650;

/** A glide everywhere except where the reader has asked for less movement. */
function scrollBehavior(): ScrollBehavior {
  return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
}

// A swipe sideways is the same move the left and right arrow keys already
// make: it changes the chapter. Neither view mode pages horizontally, so the
// axis is free and nothing has to be taken away to give it this meaning.
// Phones hand the outermost strip of the screen to the browser own back
// gesture, so a drag that starts there is never ours.
const SWIPE_EDGE = 28;
// How far a finger has to travel before the drag is called horizontal at all,
// and how much more horizontal than vertical it has to be. Decided once and
// never revisited: a gesture that changes its mind halfway is one the reader
// cannot aim.
const SWIPE_CLAIM = 12;
const SWIPE_RATIO = 1.8;
// A short fast flick means the same thing as a long slow drag.
const SWIPE_FLICK = 40;
const SWIPE_FLICK_SPEED = 0.5;
// The artwork follows at half speed and stops well short of leaving, because
// it is a preview of a move and not the move itself.
const SWIPE_TRAVEL = 96;
const SWIPE_WALL = 56;
const SWIPE_REVEAL = 96;
const SWIPE_COMMIT_MS = 140;
const SWIPE_SETTLE_MS = 180;
// Pulling on at the foot of the chapter is the second way to the next one,
// for the reader who is already scrolling and never lifts their thumb.
const PULL_DISTANCE = 120;
const SWIPE_HINT_KEY = "reader_swipe_hint_seen";
// The one gesture the reader has left over: both axes are spoken for -- sideways
// changes the chapter, up and down moves the page -- and a finger that lands and
// lifts without travelling has asked for none of that. It asks for the artwork
// alone. A single tap and not a double one, because a double tap is the browser's
// own zoom, which this reader keeps on purpose (the swipe stands down at any
// scale above 1): a reader squinting at a dense panel would lose the only way
// they have to look closer.
const TAP_SLOP = 10;
const TAP_MS = 320;
// A tap that lands on a moving page is a brake and not a request. Every browser
// stops a fling where the finger touches down, and the reader who did that was
// aiming at the page, not at the bars.
const TAP_QUIET = 260;
// Kept for the tab and not forever: a reader who swipes on to the next chapter
// stays where they put themselves, and one who comes back tomorrow is not handed
// a reader with no controls they no longer remember asking for.
const IMMERSIVE_KEY = "webmanga:reader-immersive";
const CHAPTER_NAVIGATION_FALLBACK_MS = 8000;

type ChapterNavigationDirection = "previous" | "next" | "chapter";

export function ReaderPages({ title, titleId, chapters, chapterSources, currentChapter, previousChapter, nextChapter, handoffChapter, pagesData, pagesError }: Props) {
  const router = useRouter();
  const locale = useUiLocale((state) => state.locale);
  const loadUiLocale = useUiLocale((state) => state.load);
  const t = (key: ReaderMessageKey, values?: Record<string, string | number>) => {
    let message: string = readerMessages[locale][key];
    for (const [name, value] of Object.entries(values ?? {})) message = message.replace(`{${name}}`, String(value));
    return message;
  };
  const [progress, setProgress] = useState(0);
  const [page, setPage] = useState(1);
  const currentPage = useRef(page);
  currentPage.current = page;
  const pageRefs = useRef<(HTMLElement | null)[]>([]);
  const [signedIn, setSignedIn] = useState(false);
  const [rewardNotice, setRewardNotice] = useState<{ amount: number; balance: number } | null>(null);
  const rewardAttempts = useRef(new Set<number>());
  const [leftOpen, setLeftOpen] = useState(true);
  const [rightOpen, setRightOpen] = useState(true);
  // The panel has two jobs and shows one at a time. It always opens on the
  // first: a chapter the reader has just opened is a chapter they have not
  // read, and a discussion of it is a page of spoilers they did not ask for.
  const [panelView, setPanelView] = useState<"info" | "comments">("info");
  const [commentCount, setCommentCount] = useState<number | null>(null);
  // The reader is the one page with no floating bug button: it owns the
  // viewport, and a control parked over the artwork is the one thing this
  // screen exists to keep clear. The way in lives where the reader already goes
  // to act on the chapter -- the info panel from xl up, the chapter sheet below
  // it -- and both of those survive every state the pages can be in, including
  // the ones worth reporting, where there are no pages at all.
  const bugConfig = useBugReportConfig();
  const [bugOpen, setBugOpen] = useState(false);
  const [chromeRestored, setChromeRestored] = useState(false);
  // On a 812px phone the two bars are 132px of the screen, and a reader halfway
  // through a chapter is reading rather than steering. They go away on a tap and
  // come back on the next one: one gesture both ways, so nothing can end up shut
  // behind it. Only the restored state arrives without a slide -- a chapter that
  // opened immersive was never anything else, and animating that would show the
  // reader bars they had already dismissed.
  const [immersive, setImmersive] = useState(false);
  const [chromeAnimated, setChromeAnimated] = useState(false);
  const scrolledAt = useRef(0);
  const commentsRowRef = useRef<HTMLButtonElement | null>(null);
  const backToInfoRef = useRef<HTMLButtonElement | null>(null);
  const [mobileChaptersOpen, setMobileChaptersOpen] = useState(false);
  const [chapterNavigationDirection, setChapterNavigationDirection] = useState<ChapterNavigationDirection | null>(null);
  const chapterNavigationFallback = useRef<number | null>(null);
  const desktopChapterListRef = useRef<HTMLElement | null>(null);
  const desktopActiveChapterRef = useRef<HTMLAnchorElement | null>(null);
  const mobileChapterListRef = useRef<HTMLElement | null>(null);
  const mobileActiveChapterRef = useRef<HTMLAnchorElement | null>(null);
  // Below xl the discussion is a second view of the same column rather than a
  // second screen or a sheet over this one: the reader is either reading the
  // chapter or reading about it, never both, which is the same rule the side
  // panel follows from xl up.
  const [mobileComments, setMobileComments] = useState(false);
  const commentsReturn = useRef(0);
  const [drag, setDrag] = useState<{ dx: number; dir: number; phase: "drag" | "commit" | "settle" } | null>(null);
  const [pull, setPull] = useState(0);
  const pullRef = useRef(0);
  const [hint, setHint] = useState(false);
  const [reduceMotion, setReduceMotion] = useState(false);
  const touch = useRef<{ x: number; y: number; at: number; axis: "" | "x" | "y"; dx: number; atEnd: boolean } | null>(null);
  const swipeTimer = useRef(0);
  const titleLanguage = useTitleDisplayLanguage();
  const { kind: pageKind, view: pageView, setView: setPageView, load: loadPageView } = useReaderPageView(title?.type);
  const pages = pagesData?.pages ?? [];
  const pageRefresh = useRef<Promise<string[]> | null>(null);
  useEffect(() => {
    pageRefresh.current = null;
  }, [currentChapter?.id]);
  const refreshPages = useCallback(() => {
    if (!currentChapter || currentChapter.external_url) return Promise.resolve(pages);
    if (pageRefresh.current) return pageRefresh.current;
    const request = currentChapter.release_id
      ? fetchSourceReleasePages(currentChapter.release_id)
      : fetchChapterPages(currentChapter.mangadex_id);
    pageRefresh.current = request
      .then((fresh) => fresh.pages)
      .finally(() => { pageRefresh.current = null; });
    return pageRefresh.current;
  }, [currentChapter, pages]);
  const inlineAdPositions = INLINE_AD_AFTER_PAGES.filter(
    (pageNumber) => pages.length - pageNumber >= INLINE_AD_END_BUFFER,
  );
  // The strip replaces the paper table wholesale -- mat, margins, cards and
  // all -- so everything from the container down has to know which of the two
  // is about to be drawn, not merely which one the reader asked for.
  const showStrip = pageView === "strip" && pages.length > 0 && !pagesError && !currentChapter?.external_url;
  const titleName = title ? getLocalizedTitle(title, titleLanguage) : t("titleFallback");
  const readingLanguage = currentChapter?.language ?? "";
  const availableLanguages = useMemo(
    () => Array.from(new Set(chapters.map((chapter) => chapter.language).filter(Boolean))),
    [chapters],
  );
  const chaptersInLanguage = useMemo(
    () => chapters.filter((chapter) => chapter.language === readingLanguage),
    [chapters, readingLanguage],
  );
  // Every translation of the title in this language, including ones without the
  // open chapter: those come back with no chapter_id and are shown unavailable.
  // Dropping them would make the team a reader deliberately chose vanish from
  // the picker on the first chapter it skipped, which reads as the team leaving.
  const sourcesInLanguage = useMemo(
    () => chapterSources.filter((source) => source.language === readingLanguage),
    [chapterSources, readingLanguage],
  );
  const currentSource = chapterSources.find((source) => source.chapter_id === currentChapter?.id) ?? null;
  // Whoever the chapter actually came from. Every failure the reader is told
  // about here is a failure of that one source, and naming MangaDex for all of
  // them sent readers of the other half a dozen sources off to refresh a site
  // that has nothing to do with it. The source list is a separate request, so
  // the unnamed form stands in whenever it did not arrive -- and it is the
  // grammatical subject in both locales, which is what keeps the sentence
  // agreeing with any name we drop into it.
  const sourceSubject = currentSource
    ? t("sourceNamed", { name: currentSource.source_name })
    : t("sourceUnnamed");
  // A site can publish the same chapter once per translation group — MangaDex
  // offered three rows all reading "MangaDex". Name the group only where it is
  // what tells two rows apart, and mark the rows that just link off the site.
  const sourceLabel = (source: ChapterSource) => {
    const repeated = sourcesInLanguage.filter((other) => other.source_name === source.source_name).length > 1;
    const group = repeated ? ` · ${source.translator || t("translatorMissing")}` : "";
    return `${source.source_name}${group}${source.external_url ? " ↗" : ""}`;
  };
  // Who translated the chapter on screen, spelled out under the picker and shown
  // on its own when there is nothing to pick between. A team is a link: it is the
  // one scanlator with a page of ours behind it, and a reader who liked the work
  // wants to find the rest of it. Plain text, never a button — the only button in
  // this panel is the next chapter, and a second red one would split the panel's
  // single call to action in two.
  const translationIdentity = (source: ChapterSource) => {
    const name = <span className="font-medium">{source.source_name}</span>;
    return (
      <span className="flex items-center gap-2">
        {source.team_slug ? (
          <span className="flex h-5 w-5 shrink-0 items-center justify-center overflow-hidden rounded-full bg-[#222523] text-[10px] font-semibold text-[#89867f]">
            {source.team_avatar_url
              ? <img src={source.team_avatar_url} alt="" className="h-full w-full object-cover" />
              : <span aria-hidden>{source.source_name.trim().charAt(0).toUpperCase() || "?"}</span>}
          </span>
        ) : <Library className="h-4 w-4 shrink-0 text-[#89867f]" aria-hidden />}
        {source.team_slug
          ? <Link href={`/team/${source.team_slug}`} className="truncate text-[#d7d1c8] hover:text-[#e8e4dc] hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]" aria-label={t("teamPage", { name: source.source_name })}>{name}</Link>
          : <span className="truncate text-[#d7d1c8]">{name}{source.translator ? <span className="text-[#89867f]"> · {source.translator}</span> : null}</span>}
        {source.team_is_verified && <TeamVerifiedBadge className="h-3.5 w-3.5 shrink-0 text-[#e08b80]" />}
      </span>
    );
  };
  // One block, used in the desktop panel and in the mobile chapter sheet. With a
  // single translation the select would be a control offering the reader their
  // own current state, so only the identity line is drawn.
  const translationBlock = (
    <>
      <dt className="flex items-center gap-2 text-[#89867f]"><Users className="h-4 w-4" />{t("translation")}</dt>
      {sourcesInLanguage.length > 1 && <dd className="mt-3">
        <select value={currentChapter?.id ?? ""} onChange={(event) => changeSource(Number(event.target.value))} className="h-11 w-full border border-white/15 bg-[#111412] px-3 text-sm text-[#e8e4dc] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]" aria-label={t("chooseTranslationSource")}>
          {sourcesInLanguage.map((source) => source.chapter_id === null
            ? <option key={source.translation_key} value="" disabled>{`${source.source_name} — ${t("chapterAbsent")}`}</option>
            : <option key={source.chapter_id} value={source.chapter_id}>{sourceLabel(source)}</option>)}
        </select>
      </dd>}
      <dd className="mt-2 leading-6">{currentSource ? translationIdentity(currentSource) : <span className="text-[#89867f]">{currentChapter?.translator || t("translatorMissing")}</span>}</dd>
      {sourcesInLanguage.length > 1 && <dd className="mt-2 text-xs leading-5 text-[#89867f]">{t("translationHint")}</dd>}
    </>
  );
  const chapterIndex = currentChapter
    ? chaptersInLanguage.findIndex((chapter) => chapter.id === currentChapter.id)
    : -1;
  const languagePreviousChapter = chapterIndex > 0 ? chaptersInLanguage[chapterIndex - 1] : previousChapter;
  const languageNextChapter = chapterIndex >= 0 && chapterIndex < chaptersInLanguage.length - 1
    ? chaptersInLanguage[chapterIndex + 1]
    : chapterIndex < 0 ? nextChapter : null;
  // A translation running out is not the story running out. Whoever carries on
  // from here is offered under the same button, named rather than substituted
  // silently: the reader chose this team and deserves to be told they are
  // leaving it. Gated on the language because the reader can change that here
  // while the handover was resolved for the language they arrived in.
  const handoff = !languageNextChapter && handoffChapter?.language === readingLanguage ? handoffChapter : null;
  const continuation = languageNextChapter ?? handoff;
  const handoffName = handoff
    ? chapterSources.find((source) => source.translation_key === handoff.translation_key)?.source_name
      ?? handoff.translator
      ?? ""
    : "";
  const previousHref = languagePreviousChapter ? `/read/${titleId}/${languagePreviousChapter.id}` : null;
  const nextHref = continuation ? `/read/${titleId}/${continuation.id}` : null;
  const chapterLanguage = readingLanguage ? languageLabel(readingLanguage, locale) : "—";
  const chapterLabel = currentChapter ? `${t("chapter")} ${currentChapter.chapter_number}` : t("unavailableChapter");
  const chapterNavigationPending = chapterNavigationDirection !== null;
  const previousChapterPending = chapterNavigationDirection === "previous";
  const nextChapterPending = chapterNavigationDirection === "next";

  const beginChapterNavigation = useCallback((direction: ChapterNavigationDirection, href: string) => {
    setChapterNavigationDirection(direction);
    if (chapterNavigationFallback.current !== null) window.clearTimeout(chapterNavigationFallback.current);
    // A client transition can occasionally stall on mobile Safari while the
    // next route is being streamed. Never leave both controls permanently
    // disabled: if the chapter has not arrived, retry it as a normal document
    // navigation, which does not depend on the stuck router state.
    chapterNavigationFallback.current = window.setTimeout(() => {
      window.location.assign(href);
    }, CHAPTER_NAVIGATION_FALLBACK_MS);
  }, []);

  useEffect(() => () => {
    if (chapterNavigationFallback.current !== null) window.clearTimeout(chapterNavigationFallback.current);
  }, []);

  // The chapter list on the title page holds the same cache entry, so marking a
  // chapter here is what makes it show as read when the reader goes back.
  const queryClient = useQueryClient();
  const { data: readProgress } = useQuery(
    ["read-progress", titleId],
    () => fetchReadProgress(titleId),
    { enabled: signedIn, staleTime: 30_000 },
  );
  const readChapters = useMemo(
    () => new Set(readProgress?.read_logical_chapters ?? []),
    [readProgress],
  );
  // A chapter with no logical row behind it cannot be recorded, so it is shown
  // unread rather than guessed at: an unread chapter marked read is the loss.
  const isRead = (chapter: Chapter) =>
    Boolean(chapter.logical_chapter_id && readChapters.has(chapter.logical_chapter_id));

  useEffect(() => {
    loadUiLocale();
    loadPageView();
  }, [loadPageView, loadUiLocale]);

  // Phones already have the reader's own progress bar fixed at the bottom.
  // Hide the browser scrollbar only while this screen is mounted; the class is
  // media-gated in CSS, so desktop readers and every other page keep theirs.
  useEffect(() => {
    document.documentElement.classList.add("reader-scrollbar-hidden");
    return () => document.documentElement.classList.remove("reader-scrollbar-hidden");
  }, []);

  const centerActiveChapter = useCallback((list: HTMLElement | null, active: HTMLElement | null) => {
    if (!list || !active) return;
    list.scrollTo({
      top: active.offsetTop - (list.clientHeight - active.offsetHeight) / 2,
      behavior: "auto",
    });
  }, []);

  // Chapter navigation owns its scroll rather than the document's. Put the
  // current row in the middle of that viewport whenever the route changes or a
  // previously collapsed list becomes visible, so opening chapter 80 does not
  // leave the reader looking at chapter 1.
  useEffect(() => {
    if (!leftOpen) return;
    const frame = window.requestAnimationFrame(() => {
      centerActiveChapter(desktopChapterListRef.current, desktopActiveChapterRef.current);
    });
    return () => window.cancelAnimationFrame(frame);
  }, [centerActiveChapter, currentChapter?.id, leftOpen]);

  useEffect(() => {
    if (!mobileChaptersOpen) return;
    const frame = window.requestAnimationFrame(() => {
      centerActiveChapter(mobileChapterListRef.current, mobileActiveChapterRef.current);
    });
    return () => window.cancelAnimationFrame(frame);
  }, [centerActiveChapter, currentChapter?.id, mobileChaptersOpen]);

  // The server renders both panels open, which is the right first answer for
  // anyone who has never said otherwise; what the reader did say is read back
  // on the first client frame. Without this a reader who wanted the artwork
  // wide got both panels back at every turn of the page.
  useEffect(() => {
    try {
      const chaptersOpen = window.localStorage.getItem(CHAPTERS_PANEL_KEY);
      const infoOpen = window.localStorage.getItem(INFO_PANEL_KEY);
      if (chaptersOpen !== null) setLeftOpen(chaptersOpen === "1");
      if (infoOpen !== null) setRightOpen(infoOpen === "1");
      if (window.sessionStorage.getItem(IMMERSIVE_KEY) === "1") setImmersive(true);
    } catch {
      // Storage can be unavailable; both panels simply stay open.
    }
    setChromeRestored(true);
  }, []);

  // `#chapter-comments` is the address the login flow returns to, and from xl up
  // the thread no longer sits at the foot of the page. The anchor is spent once
  // it has been read: left in place it would fight the page number the reader
  // writes back into the address bar on the next scroll, and a reload would
  // reopen a discussion they had closed. Clearing it waits a turn because the
  // router writes the address once more of its own accord after hydration.
  useEffect(() => {
    if (window.location.hash !== "#chapter-comments") return;
    // Below xl the anchor is not spent but kept: there the discussion is a view
    // of the page rather than a place on it, and the address is what the
    // hardware Back button reads to close it again.
    if (!window.matchMedia("(min-width: 1280px)").matches) { setMobileComments(true); return; }
    setInfoOpen(true);
    setPanelView("comments");
    const spend = window.setTimeout(() => {
      if (window.location.hash !== "#chapter-comments") return;
      window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}`);
    }, 0);
    return () => window.clearTimeout(spend);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Opening the discussion is a real history entry, so Back closes it -- on a
  // phone that is the button the reader reaches for, and without this it would
  // take them out of the chapter instead. One mechanism then covers all three
  // jobs: Back, a shareable address, and the place the login flow returns to.
  useEffect(() => {
    const pop = () => {
      const open = window.location.hash === "#chapter-comments" && !window.matchMedia("(min-width: 1280px)").matches;
      setMobileComments(open);
      if (open) return;
      const top = commentsReturn.current;
      window.requestAnimationFrame(() => window.requestAnimationFrame(() => window.scrollTo({ top, behavior: "auto" })));
    };
    window.addEventListener("popstate", pop);
    return () => window.removeEventListener("popstate", pop);
  }, []);

  const setChaptersOpen = (open: boolean) => {
    setLeftOpen(open);
    try { window.localStorage.setItem(CHAPTERS_PANEL_KEY, open ? "1" : "0"); } catch { /* storage can be unavailable */ }
  };
  const setInfoOpen = (open: boolean) => {
    setRightOpen(open);
    try { window.localStorage.setItem(INFO_PANEL_KEY, open ? "1" : "0"); } catch { /* storage can be unavailable */ }
  };
  // The chapter sheet hangs off the header, so it cannot outlive it.
  const toggleImmersive = useCallback(() => {
    setChromeAnimated(true);
    setMobileChaptersOpen(false);
    setImmersive((hidden) => {
      const next = !hidden;
      try { window.sessionStorage.setItem(IMMERSIVE_KEY, next ? "1" : "0"); } catch { /* storage can be unavailable */ }
      return next;
    });
  }, []);

  useEffect(() => {
    try {
      setSignedIn(Boolean(window.localStorage.getItem("access_token")));
    } catch {
      // Storage can be unavailable; the reader simply records no progress.
    }
  }, []);

  // The badge over the discussion, filled before the discussion is. Both
  // copies of `CommentsSection` are lazy -- they load when they scroll into
  // view, or when the panel switches to them -- so without this the number
  // only ever appeared after the reader had already gone looking for it,
  // which is exactly the moment it stops being useful. Whatever the section
  // reports through `onCount` later wins: by then it has the real thread.
  useEffect(() => {
    const chapterId = currentChapter?.id;
    if (!chapterId) return;
    let active = true;
    setCommentCount(null);
    fetchChapterCommentCount(chapterId)
      .then((count) => { if (active) setCommentCount(count); })
      .catch(() => {
        // No badge rather than a wrong one; the section still fills it in.
      });
    return () => { active = false; };
  }, [currentChapter?.id]);

  // Keep the exact chapter the reader was opened on so the home hero can
  // resume it even when the chapter has not been marked as fully read yet.
  useEffect(() => {
    if (!currentChapter || typeof window === "undefined") return;
    try {
      window.localStorage.setItem(`webmanga:last-chapter:${titleId}`, String(currentChapter.id));
      window.localStorage.setItem("webmanga:last-reading", JSON.stringify({ titleId, chapterId: currentChapter.id, updatedAt: Date.now() }));
      // The chapter list on the title page reads this back, so leaving the reader
      // does not silently return the reader to the coverage vote's pick.
      if (currentSource) window.localStorage.setItem(`webmanga:translation:${titleId}`, currentSource.translation_key);
    } catch {
      // Storage can be unavailable in private/restricted browser contexts.
    }
    // Against the logical chapter, not the legacy row this used to send: that
    // row exists for a fortieth of what we serve, so every chapter from any
    // other source was silently never recorded as read at all.
    if (signedIn && currentChapter.logical_chapter_id) {
      void markChapterRead(currentChapter.logical_chapter_id, currentChapter.language)
        .then(() => queryClient.invalidateQueries(["read-progress", titleId]))
        .catch(() => {
          // Reading remains available even if progress cannot be saved right now.
        });
    }
  }, [currentChapter, currentSource, queryClient, signedIn, titleId]);

  const changeReadingLanguage = (language: string) => {
    if (!currentChapter || language === readingLanguage) return;
    const candidates = chapters.filter((chapter) => chapter.language === language);
    const exact = candidates.find((chapter) => chapter.chapter_number === currentChapter.chapter_number);
    const destination = exact ?? [...candidates].sort(
      (left, right) => chapterDistance(left, currentChapter) - chapterDistance(right, currentChapter),
    )[0];
    if (destination) {
      setMobileChaptersOpen(false);
      const href = `/read/${titleId}/${destination.id}`;
      beginChapterNavigation("chapter", href);
      router.push(href, { scroll: false });
    }
  };

  const changeSource = (chapterId: number) => {
    if (!currentChapter || chapterId === currentChapter.id) return;
    setMobileChaptersOpen(false);
    const href = `/read/${titleId}/${chapterId}`;
    beginChapterNavigation("chapter", href);
    router.push(href, { scroll: false });
  };

  // A keyboard move is a scroll the reader asked for, so it glides the way the
  // wheel does rather than cutting. Two things have to be told that one is
  // running: the observer, which would otherwise answer with every page crossed
  // on the way and walk the counter backwards, and the next keypress, which has
  // to aim from where the glide is going rather than from where it has got to --
  // a held arrow key repeats several times per animation.
  const glidingUntil = useRef(0);
  const glideTop = useRef<number | null>(null);
  const glideFrame = useRef<number | null>(null);
  const glideStartedAt = useRef(0);
  const glideVelocity = useRef(0);

  const stopGlide = useCallback(() => {
    if (glideFrame.current !== null) window.cancelAnimationFrame(glideFrame.current);
    glideFrame.current = null;
    glideStartedAt.current = 0;
    glideVelocity.current = 0;
    glidingUntil.current = 0;
    glideTop.current = null;
  }, []);

  const glideTo = useCallback((top: number) => {
    const max = Math.max(document.documentElement.scrollHeight - window.innerHeight, 0);
    glideTop.current = Math.min(Math.max(top, 0), max);
    if (scrollBehavior() === "auto") {
      window.scrollTo({ top: glideTop.current, behavior: "auto" });
      glideVelocity.current = 0;
      glidingUntil.current = 0;
      return;
    }

    glideStartedAt.current = performance.now();
    glidingUntil.current = glideStartedAt.current + GLIDE_MAX_MS;
    if (glideFrame.current !== null) return;

    let previous = performance.now();
    const step = (now: number) => {
      const target = glideTop.current;
      if (target === null) { glideFrame.current = null; return; }
      const distance = target - window.scrollY;
      if ((Math.abs(distance) < 0.5 && Math.abs(glideVelocity.current) < 2) || now - glideStartedAt.current >= GLIDE_MAX_MS) {
        window.scrollTo({ top: target, behavior: "auto" });
        glideVelocity.current = 0;
        glideFrame.current = null;
        return;
      }
      const elapsed = Math.min(now - previous, 32) / 1000;
      previous = now;
      // A critically damped spring starts at zero speed and keeps its velocity
      // when the destination changes, so repeated presses never stop-and-jump.
      const acceleration = GLIDE_SPRING_FREQUENCY ** 2 * distance
        - 2 * GLIDE_SPRING_FREQUENCY * glideVelocity.current;
      glideVelocity.current += acceleration * elapsed;
      window.scrollTo({ top: window.scrollY + glideVelocity.current * elapsed, behavior: "auto" });
      glideFrame.current = window.requestAnimationFrame(step);
    };
    glideFrame.current = window.requestAnimationFrame(step);
  }, []);

  const glideBy = useCallback((delta: number, maxLead = Number.POSITIVE_INFINITY) => {
    const aim = performance.now() < glidingUntil.current && glideTop.current !== null ? glideTop.current : window.scrollY;
    const top = Math.min(Math.max(aim + delta, window.scrollY - maxLead), window.scrollY + maxLead);
    glideTo(top);
  }, [glideTo]);

  // Scrolling to a page rather than to an offset: the figure carries `scroll-mt`
  // for the mobile header, so one rule decides where a page lands whether it was
  // reached by the slider, by the keyboard or by a plain `#page-7` link. The
  // slider and that link arrive instantly; only the keyboard asks to glide.
  const scrollToPage = useCallback((value: number, glide = false) => {
    const index = Math.min(Math.max(value, 1), pages.length) - 1;
    const node = pageRefs.current[index];
    if (!node) return;
    currentPage.current = index + 1;
    setPage(index + 1);
    if (glide) {
      const scrollMarginTop = Number.parseFloat(window.getComputedStyle(node).scrollMarginTop) || 0;
      glideTo(node.getBoundingClientRect().top + window.scrollY - scrollMarginTop);
    }
    else {
      stopGlide();
      node.scrollIntoView({ block: "start", behavior: "auto" });
    }
  }, [glideTo, pages.length, stopGlide]);

  // Which page the reader is on is decided by the middle band of the screen, not
  // the top edge: a strip scrolls continuously, so the current page is the one
  // crossing the centre, and a tall page stays current the whole way past.
  useEffect(() => {
    if (!pages.length || typeof IntersectionObserver === "undefined") return;
    const visible = new Set<number>();
    const observer = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        const value = Number((entry.target as HTMLElement).dataset.page);
        if (entry.isIntersecting) visible.add(value); else visible.delete(value);
      }
      // Two short pages can share the band; the upper one is the one being read.
      // A glide is left to name its own destination: the pages it crosses on the
      // way are not pages anyone is reading.
      if (visible.size && performance.now() >= glidingUntil.current) setPage(Math.min(...visible));
    }, { rootMargin: "-45% 0px -45% 0px" });
    for (const node of pageRefs.current.slice(0, pages.length)) if (node) observer.observe(node);
    return () => observer.disconnect();
  }, [currentChapter?.id, pages.length]);

  // A chapter opens where the link says it does, so `#page-7` survives being
  // shared or bookmarked. Anything else starts at the first page.
  useEffect(() => {
    const requested = Number(/^#page-(\d+)$/.exec(window.location.hash)?.[1] ?? 1);
    setPage(Math.min(Math.max(requested, 1), Math.max(pages.length, 1)));
    setChapterNavigationDirection(null);
    if (chapterNavigationFallback.current !== null) {
      window.clearTimeout(chapterNavigationFallback.current);
      chapterNavigationFallback.current = null;
    }
    if (requested > 1 && pages.length) window.requestAnimationFrame(() => scrollToPage(requested));
    else window.scrollTo({ top: 0, behavior: "auto" });
  }, [currentChapter?.id, pages.length, scrollToPage]);

  // `replaceState`, not a hash assignment: the address bar should name the page
  // being read without turning every page of a chapter into a Back step.
  useEffect(() => {
    if (!pages.length || mobileComments) return;
    const target = page > 1 ? `#page-${page}` : "";
    if (window.location.hash === target) return;
    window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}${target}`);
  }, [mobileComments, page, pages.length]);

  // Opening a chapter still records continuation progress immediately. Libra
  // uses a separate completion signal: only the reader reaching the actual end
  // of a non-empty chapter attempts a reward, and the server remains the final
  // idempotency boundary across tabs, translations and repeat readings.
  useEffect(() => {
    const logicalId = currentChapter?.logical_chapter_id;
    if (!signedIn || !logicalId || !pages.length || progress < 100) return;
    if (rewardAttempts.current.has(logicalId)) return;
    rewardAttempts.current.add(logicalId);
    claimReadingReward(logicalId)
      .then((result) => {
        void queryClient.invalidateQueries(['reading-streak']);
        void queryClient.invalidateQueries(['streak-leaders']);
        if (!result.awarded) return;
        setRewardNotice({ amount: result.amount, balance: result.balance });
        void queryClient.invalidateQueries(["libra-wallet"]);
        void queryClient.invalidateQueries(["libra-transactions"]);
      })
      .catch(() => {
        // A reward failure must never interrupt or rewind reading. A later
        // visit may retry because the server, not this tab, owns idempotency.
        rewardAttempts.current.delete(logicalId);
      });
  }, [currentChapter?.logical_chapter_id, pages.length, progress, queryClient, signedIn]);

  useEffect(() => {
    if (!rewardNotice) return;
    const timer = window.setTimeout(() => setRewardNotice(null), 5000);
    return () => window.clearTimeout(timer);
  }, [rewardNotice]);

  // Measured against the pages, not the document height: images load as the strip
  // is scrolled, so the document grows underneath a reader who has not moved and a
  // bar divided by its height walks backwards on every image that arrives. How many
  // pages the chapter has is known before the first one of them is fetched.
  useEffect(() => {
    const update = () => {
      if (mobileComments) return;
      const node = pages.length ? pageRefs.current[page - 1] : null;
      if (!node) {
        const height = document.documentElement.scrollHeight - window.innerHeight;
        setProgress(height > 0 ? Math.min(100, Math.round(window.scrollY / height * 100)) : 100);
        return;
      }
      const rect = node.getBoundingClientRect();
      // The line a jumped-to page lands on, read off the element itself so the
      // resting place and the measurement cannot drift apart.
      const offset = Number.parseFloat(window.getComputedStyle(node).scrollMarginTop) || 0;
      const within = rect.height > 0 ? Math.min(Math.max((offset - rect.top) / rect.height, 0), 1) : 0;
      // The foot of the strip is the last page even when the band still sits on an
      // earlier one: several short pages share the final screen, and a chapter that
      // will not scroll any further has been read to its end. Measured against the
      // last page and not the document, because the document no longer ends where
      // the artwork does -- the card that offers the next chapter hangs below it,
      // and against the document the bar simply never reached 100%.
      const tail = pageRefs.current[pages.length - 1];
      const ended = tail
        ? tail.getBoundingClientRect().bottom <= window.innerHeight + 4
        : window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 4;
      if (ended) setPage(pages.length);
      setProgress(ended ? 100 : Math.round((page - 1 + within) / pages.length * 100));
    };
    update(); window.addEventListener("scroll", update, { passive: true });
    return () => window.removeEventListener("scroll", update);
  }, [mobileComments, page, pages.length]);


  // Sideways moves the chapter and up and down move the page -- the rule the
  // arrow keys already follow, handed to the thumb. The artwork follows the
  // finger at half speed and a card rides in from the edge naming where release
  // would land, so the gesture previews itself: one that fires blind is one the
  // reader can neither learn nor call off. Everything else about the touch is a
  // reason not to claim it -- a second finger is a pinch, a pinched-in page is
  // being read rather than left, the screen edges belong to the browser, and
  // chrome and the discussion have their own scrolls to mind.
  useEffect(() => {
    const settle = (dir: number, dx: number, phase: "commit" | "settle") => {
      setDrag({ dx, dir, phase });
      window.clearTimeout(swipeTimer.current);
      swipeTimer.current = window.setTimeout(
        () => setDrag(null),
        phase === "commit" ? SWIPE_COMMIT_MS : SWIPE_SETTLE_MS,
      );
    };
    const drop = () => { touch.current = null; setDrag(null); pullRef.current = 0; setPull(0); };
    const begin = (event: TouchEvent) => {
      touch.current = null;
      if (event.touches.length !== 1) return;
      if (window.matchMedia("(min-width: 1280px)").matches) return;
      if ((window.visualViewport?.scale ?? 1) > 1.01) return;
      const point = event.touches[0];
      if (point.clientX < SWIPE_EDGE || point.clientX > window.innerWidth - SWIPE_EDGE) return;
      const node = event.target as HTMLElement | null;
      if (node?.closest("[data-reader-chrome], input, select, textarea, button, a, [contenteditable='true']")) return;
      touch.current = {
        x: point.clientX, y: point.clientY, at: performance.now(), axis: "", dx: 0,
        atEnd: window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 2,
      };
    };
    const move = (event: TouchEvent) => {
      const held = touch.current;
      if (!held) return;
      if (event.touches.length > 1) { drop(); return; }
      const point = event.touches[0];
      const dx = point.clientX - held.x;
      const dy = point.clientY - held.y;
      if (!held.axis) {
        if (Math.abs(dx) > SWIPE_CLAIM && Math.abs(dx) >= SWIPE_RATIO * Math.abs(dy)) held.axis = "x";
        else if (Math.abs(dy) > SWIPE_CLAIM) held.axis = "y";
        else return;
      }
      if (held.axis === "y") {
        // Only once the chapter itself has run out of scroll: until then this is
        // an ordinary scroll and the browser is doing it.
        if (!held.atEnd || !nextHref || dy >= 0) return;
        const filled = Math.min(-dy / PULL_DISTANCE, 1);
        pullRef.current = filled;
        setPull(filled);
        return;
      }
      // A claimed horizontal drag is not a scroll, and the browser has to be
      // told so before it starts one of its own.
      if (event.cancelable) event.preventDefault();
      held.dx = dx;
      setDrag({ dx, dir: Math.sign(dx), phase: "drag" });
    };
    const finish = (event: TouchEvent) => {
      const held = touch.current;
      touch.current = null;
      if (!held) return;
      // A finger that never claimed an axis never asked for a chapter or a page.
      // Everything that makes the swipe stand down -- a second finger, a zoomed
      // page, the browser's own edges, chrome and the discussion -- has already
      // kept this touch from being recorded at all, so the tap inherits the lot.
      if (!held.axis) {
        const point = event.changedTouches[0];
        if (!point || mobileComments) return;
        const now = performance.now();
        if (now - scrolledAt.current < TAP_QUIET) return;
        if (Math.hypot(point.clientX - held.x, point.clientY - held.y) > TAP_SLOP) return;
        if (now - held.at > TAP_MS) return;
        toggleImmersive();
        return;
      }
      if (held.axis === "y") {
        const full = pullRef.current >= 1;
        pullRef.current = 0;
        setPull(0);
        if (full && nextHref) {
          beginChapterNavigation("next", nextHref);
          router.push(nextHref, { scroll: false });
        }
        return;
      }
      if (held.axis !== "x") return;
      const href = held.dx > 0 ? previousHref : nextHref;
      const reach = Math.max(80, window.innerWidth * 0.22);
      const speed = Math.abs(held.dx) / Math.max(performance.now() - held.at, 1);
      const passed = Math.abs(held.dx) >= reach || (Math.abs(held.dx) >= SWIPE_FLICK && speed >= SWIPE_FLICK_SPEED);
      if (href && passed) {
        settle(Math.sign(held.dx), held.dx, "commit");
        beginChapterNavigation(held.dx > 0 ? "previous" : "next", href);
        window.setTimeout(() => router.push(href, { scroll: false }), SWIPE_COMMIT_MS);
        return;
      }
      settle(Math.sign(held.dx), 0, "settle");
    };
    const scrolled = () => { scrolledAt.current = performance.now(); };
    window.addEventListener("scroll", scrolled, { passive: true });
    window.addEventListener("touchstart", begin, { passive: true });
    window.addEventListener("touchmove", move, { passive: false });
    window.addEventListener("touchend", finish);
    window.addEventListener("touchcancel", drop);
    return () => {
      window.removeEventListener("touchstart", begin);
      window.removeEventListener("touchmove", move);
      window.removeEventListener("touchend", finish);
      window.removeEventListener("touchcancel", drop);
      window.removeEventListener("scroll", scrolled);
      window.clearTimeout(swipeTimer.current);
    };
  }, [beginChapterNavigation, mobileComments, nextHref, previousHref, router, toggleImmersive]);

  useEffect(() => {
    setReduceMotion(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false);
  }, []);

  // A gesture nobody is told about does not exist, and a coach mark laid over
  // the first page is a dialog in front of the thing the reader came for. The
  // card leans in once and withdraws: the object the gesture produces, shown
  // doing what the gesture does. Once, ever, and never where motion is unwanted.
  useEffect(() => {
    if (!nextHref) return;
    if (window.matchMedia("(min-width: 1280px)").matches) return;
    if (!window.matchMedia("(pointer: coarse)").matches) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    try { if (window.localStorage.getItem(SWIPE_HINT_KEY)) return; } catch { return; }
    const lean = window.setTimeout(() => setHint(true), 700);
    const back = window.setTimeout(() => {
      setHint(false);
      try { window.localStorage.setItem(SWIPE_HINT_KEY, "1"); } catch { /* storage can be unavailable */ }
    }, 1600);
    return () => { window.clearTimeout(lean); window.clearTimeout(back); };
  }, [nextHref]);

  const openMobileComments = () => {
    commentsReturn.current = window.scrollY;
    window.history.pushState(null, "", `${window.location.pathname}${window.location.search}#chapter-comments`);
    setMobileComments(true);
    window.scrollTo({ top: 0, behavior: "auto" });
  };
  const closeMobileComments = () => {
    if (window.location.hash === "#chapter-comments") { window.history.back(); return; }
    setMobileComments(false);
    const top = commentsReturn.current;
    window.requestAnimationFrame(() => window.requestAnimationFrame(() => window.scrollTo({ top, behavior: "auto" })));
  };

  useEffect(() => {
    type VerticalKey = "ArrowDown" | "ArrowUp";
    let verticalHoldKey: VerticalKey | null = null;
    let verticalHoldTimeout: number | null = null;
    let verticalHoldInterval: number | null = null;
    let verticalHoldFrame: number | null = null;

    const clearVerticalHold = () => {
      if (verticalHoldTimeout !== null) window.clearTimeout(verticalHoldTimeout);
      if (verticalHoldInterval !== null) window.clearInterval(verticalHoldInterval);
      if (verticalHoldFrame !== null) window.cancelAnimationFrame(verticalHoldFrame);
      verticalHoldKey = null;
      verticalHoldTimeout = null;
      verticalHoldInterval = null;
      verticalHoldFrame = null;
    };

    const moveVertically = (key: VerticalKey, holding = false) => {
      const direction = key === "ArrowDown" ? 1 : -1;
      if (showStrip) {
        const ratio = holding ? KEYBOARD_SCROLL_HOLD_STEP_RATIO : KEYBOARD_SCROLL_STEP_RATIO;
        const delta = window.innerHeight * ratio * direction;
        if (holding) glideBy(delta, window.innerHeight * KEYBOARD_SCROLL_MAX_LEAD_RATIO);
        else glideTo(window.scrollY + delta);
      } else {
        scrollToPage(currentPage.current + direction, true);
      }
    };

    const beginVerticalHold = (key: VerticalKey) => {
      clearVerticalHold();
      verticalHoldKey = key;
      moveVertically(key);
      const delay = showStrip ? KEYBOARD_SCROLL_HOLD_DELAY_MS : KEYBOARD_PAGE_HOLD_DELAY_MS;
      const interval = showStrip ? KEYBOARD_SCROLL_HOLD_INTERVAL_MS : KEYBOARD_PAGE_HOLD_INTERVAL_MS;
      verticalHoldTimeout = window.setTimeout(() => {
        if (verticalHoldKey !== key) return;
        if (showStrip && scrollBehavior() === "smooth") {
          const direction = key === "ArrowDown" ? 1 : -1;
          let previous = performance.now();
          const advance = (now: number) => {
            if (verticalHoldKey !== key) { verticalHoldFrame = null; return; }
            const elapsed = Math.min(now - previous, 64);
            previous = now;
            glideBy(
              window.innerHeight * KEYBOARD_SCROLL_HOLD_SPEED_RATIO * elapsed / 1000 * direction,
              window.innerHeight * KEYBOARD_SCROLL_MAX_LEAD_RATIO,
            );
            verticalHoldFrame = window.requestAnimationFrame(advance);
          };
          verticalHoldFrame = window.requestAnimationFrame(advance);
          return;
        }
        // Reduced motion and page-by-page reading advance in discrete steps;
        // neither should synthesize continuous movement.
        moveVertically(key, true);
        verticalHoldInterval = window.setInterval(() => moveVertically(key, true), interval);
      }, delay);
    };

    const navigate = (event: KeyboardEvent) => {
      // A modal over the reader answers its own keys. Without this, Escape in
      // the bug form both closed the dialog and sent the reader back to the
      // title page, and an arrow key pressed anywhere but a field turned the
      // chapter underneath the form they were still writing.
      if (bugOpen) return;
      // Escape closes the comments before it closes the reader: they are the
      // nearer of the two things open, and this is the key the composer's own
      // get-me-out-of-here reflex reaches for, so it is answered before the
      // guard below hands the key back to whatever field has focus.
      if (event.key === "Escape" && panelView === "comments") { closeComments(); return; }
      if (event.key === "Escape" && mobileComments) { closeMobileComments(); return; }
      const target = event.target as HTMLElement | null;
      if (target?.closest("input, select, textarea, button, a, [contenteditable='true']")) return;
      if (event.key === "ArrowLeft" && previousHref) {
        beginChapterNavigation("previous", previousHref);
        router.push(previousHref, { scroll: false });
      }
      if (event.key === "ArrowRight" && nextHref) {
        beginChapterNavigation("next", nextHref);
        router.push(nextHref, { scroll: false });
      }
      if (event.key === "Escape") router.push(`/title/${titleId}`);
      if (!pages.length) return;
      // Sideways moves the chapter, up and down move the page: the axis matches the
      // direction the thing being moved through actually runs.
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        // The browser repeats a held key at a machine-specific rate. Ignore
        // those repeats and use the reader's own slower cadence instead.
        if (!event.repeat) beginVerticalHold(event.key);
      }
      if (event.key === "Home") { event.preventDefault(); scrollToPage(1); }
      if (event.key === "End") { event.preventDefault(); scrollToPage(pages.length); }
    };
    // The moment the reader takes the scroll back by hand, the glide stops being
    // the authority on where the page is going.
    const release = () => { clearVerticalHold(); stopGlide(); };
    const releaseKey = (event: KeyboardEvent) => {
      if (event.key === verticalHoldKey) clearVerticalHold();
    };
    window.addEventListener("keydown", navigate);
    window.addEventListener("keyup", releaseKey);
    window.addEventListener("wheel", release, { passive: true });
    window.addEventListener("touchstart", release, { passive: true });
    window.addEventListener("blur", release);
    return () => {
      release();
      window.removeEventListener("keydown", navigate);
      window.removeEventListener("keyup", releaseKey);
      window.removeEventListener("wheel", release);
      window.removeEventListener("touchstart", release);
      window.removeEventListener("blur", release);
    };
  }, [beginChapterNavigation, bugOpen, glideBy, glideTo, mobileComments, nextHref, pages.length, panelView, previousHref, router, scrollToPage, showStrip, stopGlide, titleId]);

  // Switching the view relays every image on the screen, so the page the reader
  // was on has to be found again afterwards. Without that a mid-chapter switch
  // drops them at the top of the chapter, which reads as having lost their place
  // rather than as having changed a setting.
  const choosePageView = (value: PageView) => {
    if (value === pageView) return;
    const anchor = page;
    setPageView(pageKind, value);
    setMobileChaptersOpen(false);
    window.requestAnimationFrame(() => window.requestAnimationFrame(() => scrollToPage(anchor)));
  };
  // Two buttons rather than a select, because there are exactly two ways to read
  // and both belong on screen: a select hides the alternative behind a click, so
  // a reader never told the other one exists has no way to find it. Neither is
  // drawn in the accent -- the one red thing in this panel is the next chapter,
  // and a second would split its single call to action in two.
  const pageViewControl = (
    <>
      <dt className="flex items-center gap-2 text-[#89867f]"><GalleryVertical className="h-4 w-4" />{t("pageView")}</dt>
      <dd className="mt-3">
        <div className="flex border border-white/15" role="group" aria-label={t("pageView")}>
          {(["pages", "strip"] as const).map((value) => (
            <button key={value} type="button" onClick={() => choosePageView(value)} aria-pressed={pageView === value}
              className={`flex h-11 flex-1 items-center justify-center gap-2 text-sm focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31] ${pageView === value ? "bg-white/[0.12] font-medium text-[#e8e4dc]" : "text-[#89867f] hover:bg-white/[0.05] hover:text-[#c9c4bb]"}`}>
              {value === "pages" ? <Rows3 className="h-4 w-4" /> : <Scroll className="h-4 w-4" />}
              {t(value === "pages" ? "pageViewPages" : "pageViewStrip")}
            </button>
          ))}
        </div>
      </dd>
    </>
  );

  const openComments = () => {
    setInfoOpen(true);
    setPanelView("comments");
    window.requestAnimationFrame(() => backToInfoRef.current?.focus());
  };
  const closeComments = () => {
    setPanelView("info");
    window.requestAnimationFrame(() => commentsRowRef.current?.focus());
  };
  // The row the discussion now hides behind, and the only place in the reader
  // that opens it. The count appears once the thread has been fetched and then
  // stays: counting without fetching would need an endpoint that does not exist,
  // and the reader is the last page on the site that should spend a request on a
  // number nobody has asked to see.
  const commentsRow = (
    <button type="button" ref={commentsRowRef} onClick={openComments} className="flex h-11 w-full items-center gap-2 border border-white/15 px-3 text-left text-[#d7d1c8] hover:border-white/35 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]" aria-label={t("openComments")}>
      <MessageCircle className="h-4 w-4 shrink-0" />{t("comments")}
      <span className="ml-auto flex shrink-0 items-center gap-2 text-[#89867f]">
        {commentCount !== null && <span className="tabular-nums text-xs">{commentCount}</span>}
        <ChevronRight className="h-4 w-4" aria-hidden />
      </span>
    </button>
  );

  // What the URL cannot say. `/read/12/3456` is two ids and a lookup before
  // triage can start; this is the same chapter in the words the report will be
  // read in. Capped to what the endpoint accepts.
  const bugContext = [
    titleName,
    chapterLabel,
    chapterLanguage,
    pages.length > 0 ? `${t("pageShort")} ${page}/${pages.length}` : null,
    currentSource ? [currentSource.source_name, currentSource.translator].filter(Boolean).join(" / ") : null,
  ].filter(Boolean).join(" · ").slice(0, 300);
  // One definition, two homes: both sit on the same dark chrome, so the row
  // that reads correctly in the panel reads correctly in the sheet.
  const bugReportRow = bugConfig?.enabled ? (
    <button type="button" onClick={() => { setMobileChaptersOpen(false); setBugOpen(true); }} aria-label={t("reportProblemAria")}
      className="flex h-11 w-full items-center gap-2 border border-white/15 px-3 text-left text-[#d7d1c8] hover:border-white/35 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]">
      <Bug className="h-4 w-4 shrink-0" aria-hidden />{t("reportProblem")}
    </button>
  ) : null;

  // Right reveals what came before, left what comes next -- the card enters
  // from the edge the reader is pulling away from, the way a sheet of paper
  // underneath would.
  const swipeDx = drag?.dx ?? 0;
  // The direction outlives the distance: a drag on its way back to rest is at
  // zero pixels and still belongs to the edge it came from.
  const swipeDir = drag?.dir ?? 0;
  const swipeBack = swipeDir > 0;
  const swipeChapter = swipeDir > 0 ? languagePreviousChapter : drag !== null || hint ? continuation : null;
  const swipeHref = swipeDir > 0 ? previousHref : swipeDir < 0 ? nextHref : null;
  const swipeArmed = drag !== null && swipeHref !== null
    && Math.abs(swipeDx) >= Math.max(80, (typeof window === "undefined" ? 400 : window.innerWidth) * 0.22);
  // Half speed with a ceiling while there is somewhere to go; a wall that gives
  // a little and then gives less while there is not.
  const swipeTravel = drag === null ? 0 : (() => {
    const reach = Math.abs(swipeDx);
    const eased = swipeHref
      ? Math.min(reach * 0.5, SWIPE_TRAVEL)
      : Math.min(reach <= 60 ? reach * 0.5 : 30 + (reach - 60) * 0.2, SWIPE_WALL);
    return drag.phase === "commit" ? swipeDir * SWIPE_TRAVEL : swipeDir * eased;
  })();
  const swipeReveal = drag?.phase === "commit" ? 1 : Math.min(Math.abs(swipeDx) / SWIPE_REVEAL, 1);
  const swipeMotion = reduceMotion ? "none"
    : drag?.phase === "commit" ? `transform ${SWIPE_COMMIT_MS}ms ease-out`
    : drag?.phase === "drag" ? "none"
    : `transform ${SWIPE_SETTLE_MS}ms cubic-bezier(.2,.8,.2,1)`;
  const swipeCardStyle: React.CSSProperties = {
    top: "50%",
    width: "min(72vw, 300px)",
    transform: `translateY(-50%) ${drag !== null
      ? `translateX(${(swipeBack ? -1 : 1) * 100 * (1 - swipeReveal)}%)`
      : hint ? "translateX(calc(100% - 16px))" : "translateX(100%)"}`,
    transition: swipeMotion,
  };
  if (swipeBack) swipeCardStyle.left = 0; else swipeCardStyle.right = 0;

  const chapterLink = (chapter: Chapter) => chapter.external_url || `/read/${titleId}/${chapter.id}`;

  return (
    <div className="min-h-screen bg-[#090b0a] text-[#e8e4dc] selection:bg-[#b9382f] selection:text-white">
      <a href="#reader-pages" className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[80] focus:bg-[#e8dfcf] focus:px-4 focus:py-2 focus:text-[#111]">{t("skipToPages")}</a>

      {/* Slid out rather than unmounted, and by transform alone: the header is
          sticky, so it holds its slot at the head of the document and nothing
          below it moves. A bar that took its 56px with it would shove the
          artwork up under the reader's eye at the very moment they asked to be
          left alone with it. `invisible` goes along with the transform so the
          bar off the top of the screen is out of the tab order too. */}
      <header data-reader-chrome className={`sticky top-0 z-50 flex h-14 items-center justify-between border-b border-white/10 bg-[#090b0a] px-4 xl:hidden ${chromeAnimated ? "transition-[transform,visibility] duration-200" : ""} ${immersive ? "invisible -translate-y-full" : ""}`}>
        <Link href={`/title/${titleId}`} className="flex max-w-[45%] items-center gap-1 truncate text-sm text-[#c9c4bb] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]"><ChevronLeft className="h-4 w-4 shrink-0" />{titleName}</Link>
        <button type="button" onClick={() => setMobileChaptersOpen(!mobileChaptersOpen)} className="flex items-center gap-2 text-sm font-medium text-[#e64a40] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]" aria-expanded={mobileChaptersOpen}><List className="h-4 w-4" />{chapterLabel}</button>
        <label className="flex items-center gap-2 text-[11px] text-[#8e8b84]">
          <span className="hidden sm:inline">{t("readingLanguage")}</span>
          <select value={readingLanguage} onChange={(event) => changeReadingLanguage(event.target.value)} className="h-9 max-w-28 border border-white/15 bg-[#111412] px-2 text-xs text-[#d8d3ca] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]" aria-label={t("readingLanguage")}>
            {availableLanguages.map((language) => <option key={language} value={language}>{languageLabel(language, locale)}</option>)}
          </select>
        </label>
      </header>

      {mobileChaptersOpen && <nav ref={mobileChapterListRef} data-reader-chrome className="fixed inset-x-0 top-14 z-[49] max-h-[60vh] overflow-y-auto border-b border-white/10 bg-[#0b0d0c] p-3 shadow-[0_18px_36px_rgba(0,0,0,.45)] xl:hidden" aria-label={t("chaptersAria", { language: chapterLanguage })}>
        {/* The 375px header has a language select and a chapter button and no
            room for a third control, so the translation and the page view live
            one tap in — in the sheet the reader already opens to change what
            they are reading. */}
        <dl className="sticky top-0 z-10 -mx-3 -mt-3 mb-2 border-b border-white/10 bg-[#0b0d0c] p-3 text-sm"><div>{translationBlock}</div><div className="mt-5">{pageViewControl}</div></dl>
        {/* Below the sticky block rather than inside it: the list is what the
            sheet is for, and a third control pinned above it would take a
            chapter's worth of a 60vh panel from every reader who opened this to
            do the one thing it is named after. It is still the first thing in
            view when the sheet opens, and it scrolls away like a chapter. */}
        {bugReportRow && <div className="mb-2 pb-2">{bugReportRow}</div>}
        {chaptersInLanguage.map((chapter) => {
        const active = chapter.id === currentChapter?.id;
        const read = isRead(chapter);
        return <Link ref={active ? mobileActiveChapterRef : undefined} key={chapter.id} href={chapterLink(chapter)} scroll={chapter.external_url ? undefined : false} target={chapter.external_url ? "_blank" : undefined} rel={chapter.external_url ? "noopener noreferrer" : undefined} onClick={() => { setMobileChaptersOpen(false); if (!chapter.external_url && !active) beginChapterNavigation("chapter", chapterLink(chapter)); }} className={`flex min-h-11 items-center justify-between gap-2 border-b border-white/[0.06] px-3 text-sm ${active ? "text-[#f05a50]" : read ? "text-[#8a867f]" : "text-[#bbb6ad]"}`}><span>{t("chapter")} {chapter.chapter_number}</span><span className="flex shrink-0 items-center gap-2">{read && !active && <Check className="h-3.5 w-3.5" role="img" aria-label={t("chapterRead")} />}{chapter.external_url && <ExternalLink className="h-3.5 w-3.5" />}</span></Link>;
      })}</nav>}

      <aside className={`fixed inset-y-0 left-0 z-40 hidden border-r border-white/10 bg-[#0a0c0b] xl:flex xl:flex-col ${chromeRestored ? "transition-[width] duration-300" : ""} ${leftOpen ? "w-[310px]" : "w-16"}`} aria-label={t("chapterNavigation")}>
        <div className="flex h-20 items-center justify-between border-b border-white/10 px-5">
          {/* The site wordmark, not a second one: `brand-mark` is the same rule the
              header uses, so the name is defined in one place. Only the accent is
              overridden — reader chrome is darker than the rest of the site, and
              `--primary` sits at 3:1 against it where the header's ground gives it
              enough contrast. */}
          {leftOpen && <Link href="/" className="brand-mark [&>span]:text-[#d33b31]">Manga<span>Libre</span></Link>}
          <button onClick={() => setChaptersOpen(!leftOpen)} className="ml-auto grid h-10 w-10 place-items-center border border-white/10 text-[#aaa69f] hover:border-white/30 hover:text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]" aria-label={leftOpen ? t("collapseChapters") : t("expandChapters")}>{leftOpen ? <PanelLeftClose className="h-4 w-4" /> : <List className="h-4 w-4" />}</button>
        </div>
        {leftOpen && <>
          <div className="px-5 py-5"><p className="text-sm font-medium text-[#e64a40]">{chapterLabel}</p><p className="mt-1 truncate text-xs text-[#77746f]">{titleName}</p></div>
          <nav ref={desktopChapterListRef} className="min-h-0 flex-1 overflow-y-auto border-y border-white/10 py-2 [scrollbar-color:#494641_transparent] [scrollbar-width:thin]">
            {chaptersInLanguage.map((chapter) => {
              const active = chapter.id === currentChapter?.id;
              // Read chapters recede rather than get decorated: in a list this
              // long what the reader is looking for is the first row that is
              // still bright, and the check keeps that legible without colour.
              const read = isRead(chapter);
              return <Link ref={active ? desktopActiveChapterRef : undefined} key={chapter.id} href={chapterLink(chapter)} scroll={chapter.external_url ? undefined : false} target={chapter.external_url ? "_blank" : undefined} rel={chapter.external_url ? "noopener noreferrer" : undefined} onClick={() => { if (!chapter.external_url && !active) beginChapterNavigation("chapter", chapterLink(chapter)); }} aria-current={active ? "page" : undefined} className={`flex min-h-11 items-center justify-between gap-2 border-l-2 px-5 text-sm transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-inset focus-visible:outline-[#d33b31] ${active ? "border-[#d33b31] bg-[#351512] text-[#f05a50]" : read ? "border-transparent text-[#8a867f] hover:bg-white/[0.04] hover:text-[#d8d3ca]" : "border-transparent text-[#a8a49d] hover:bg-white/[0.04] hover:text-white"}`}><span>{t("chapter")} {chapter.chapter_number}</span><span className="flex shrink-0 items-center gap-2">{read && !active && <Check className="h-3.5 w-3.5" role="img" aria-label={t("chapterRead")} />}{chapter.external_url && <ExternalLink className="h-3.5 w-3.5" aria-label={t("externalChapter")} />}</span></Link>;
            })}
          </nav>
          <Link href={`/title/${titleId}`} className="m-5 flex h-12 items-center justify-center gap-2 border border-white/15 text-sm text-[#d8d3ca] hover:border-white/30 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]"><ChevronLeft className="h-4 w-4" />{t("backToTitle")}</Link>
        </>}
      </aside>

      <main id="reader-pages" className={`min-h-screen pb-28 ${chromeRestored ? "transition-[margin] duration-300" : ""} ${leftOpen ? "xl:ml-[310px]" : "xl:ml-16"} ${rightOpen ? "xl:mr-[324px]" : "xl:mr-16"}`}>
        {/* Two backdrops, because these are two different objects. Manga pages
            are sheets and get the paper table: a cream mat, margins, and a card
            each. A webtoon is one drawing cut into files only because files have
            to end somewhere, so it gets no mat, no margins and no seams -- and a
            white ground, which is both what the artwork's own gutters are and
            what any sub-pixel rounding between two slices leaks, so the leak has
            nothing to show against. 800px is the width webtoons are drawn at;
            past it the strip is upscaled and goes soft. */}
        {/* One column, two things to read: the chapter, or what people said
            about it. Neither is unmounted when the other is showing -- a
            half-typed comment and a thread scrolled halfway down are worth more
            than the memory, and a display:none section never crosses the lazy
            observer, so the hidden one costs no request either. */}
        <div className={mobileComments ? "hidden xl:block" : undefined} style={drag !== null ? { transform: `translateX(${swipeTravel}px)`, transition: swipeMotion } : undefined}>
        <div className={`mx-auto w-full ${showStrip ? "max-w-[800px] bg-white" : "max-w-[900px] bg-[#d8c4a3] sm:px-5 sm:py-5 lg:px-8 lg:py-8"}`}>
          {currentChapter?.external_url ? <ReaderState icon={<ExternalLink className="h-9 w-9" />} title={t("externalTitle")} body={t("externalBody")}><a href={currentChapter.external_url} target="_blank" rel="noopener noreferrer" className="mt-8 inline-flex h-12 items-center gap-3 bg-[#b7352d] px-6 text-sm font-medium text-white hover:bg-[#c83c33] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#8e271f]">{t("openExternal")}<ExternalLink className="h-4 w-4" /></a></ReaderState>
          : pagesError ? <ReaderState icon={<BookOpen className="h-9 w-9" />} title={t("pagesUnavailableTitle")} body={pagesError === "pagesUnavailable" ? t("pagesUnavailable", { source: sourceSubject }) : t("chapterMissing")}><Link href={`/title/${titleId}`} className="mt-7 inline-flex h-11 items-center border border-[#6b5e4e] px-5 text-sm font-medium hover:bg-black/5 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#8e271f]">{t("backToChapters")}</Link></ReaderState>
          // Nothing between two slices of the strip: no gap, no card, and flex
          // rather than inline boxes so there is no whitespace to collapse either.
          // The images stay `block` and auto-height, which is what holds a slice at
          // its own aspect ratio -- an `aspect-ratio` box would round the other way
          // and crop the art. The reserved minimum height stays: without it the
          // unloaded strip has no height at all, every slice crosses the observer
          // band at once and the counter jumps to the end. On white it reads as
          // paper still arriving, not as a hole.
          : pages.length ? <div className={`flex flex-col ${showStrip ? "" : "gap-4 sm:gap-5"}`}>
            <YandexAd blockId={READER_AD_BLOCK_IDS[0]} placement="reader" previewLabel="Читалка · верх" lazy />
            {pages.map((src, index) => {
              const pageNumber = index + 1;
              const inlineIndex = inlineAdPositions.indexOf(pageNumber);
              return <Fragment key={src}>
                <figure id={`page-${pageNumber}`} data-page={pageNumber} ref={(node) => { pageRefs.current[index] = node; }} className={`min-h-[35vh] ${immersive ? "" : "scroll-mt-14"} xl:scroll-mt-0 ${showStrip ? "" : "overflow-hidden bg-[#eadfc8] sm:rounded-[10px] sm:border sm:border-[#b69c76] sm:p-3 sm:shadow-[0_10px_28px_rgba(63,43,23,.18)]"}`}><ReaderPageImage src={src} alt={t("pageAlt", { page: pageNumber, total: pages.length })} loading={index <= page - 1 + PRELOAD_AHEAD ? "eager" : "lazy"} decoding={index ? "async" : "sync"} failedLabel={t("pageFailed")} retryLabel={t("pageRetry")} refreshSource={() => refreshPages().then((fresh) => fresh[index] ?? null)} /></figure>
                {inlineIndex >= 0 && <YandexAd blockId={READER_AD_BLOCK_IDS[inlineIndex + 1]} placement="reader" previewLabel={`Читалка · после страницы ${pageNumber}`} lazy />}
              </Fragment>;
            })}
            <YandexAd blockId={READER_AD_BLOCK_IDS[4]} placement="reader" previewLabel="Читалка · низ" lazy />
          </div>
          : <ReaderState icon={<BookOpen className="h-9 w-9" />} title={t("emptyTitle")} body={t("emptyBody", { source: sourceSubject })}><Link href={`/title/${titleId}`} className="mt-7 inline-flex h-11 items-center border border-[#6b5e4e] px-5 text-sm font-medium hover:bg-black/5">{t("chaptersList")}</Link></ReaderState>}
        </div>
        {/* What used to be eight hundred pixels of discussion at the foot of
            every chapter is now four rows: the chapter is finished, here is the
            next one, and the discussion is one tap away if it is wanted. It also
            gives the chapter an end to arrive at, which is what the pull gesture
            needs and what the progress bar is measured against. */}
        {currentChapter && !currentChapter.external_url && pages.length > 0 && (
          <div className="px-4 pb-4 pt-10 xl:hidden">
            <div className="mx-auto max-w-[520px]">
              <p className="text-center text-sm text-[#89867f]">{t("chapterFinished", { number: currentChapter.chapter_number })}</p>
              {nextHref && continuation ? (
                // The fill is the pull: keep dragging up once the artwork has run
                // out and this button loads itself, so the gesture and the control
                // it stands in for are visibly the same thing.
                <Link href={nextHref} scroll={false} aria-busy={nextChapterPending} aria-disabled={chapterNavigationPending} onClick={() => beginChapterNavigation("next", nextHref)} className={`relative mt-4 flex h-12 items-center justify-center overflow-hidden bg-[#b7352d] px-4 text-sm font-medium text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#d33b31] ${chapterNavigationPending ? "pointer-events-none opacity-75" : ""}`}>
                  <span aria-hidden className="absolute inset-y-0 left-0 bg-[#d33b31]" style={{ width: `${pull * 100}%` }} />
                  <span className="relative flex min-w-0 items-center gap-2"><span className="truncate">{nextChapterPending ? t("loadingChapter") : `${t("nextChapter")} · ${t("chapter")} ${continuation.chapter_number}`}</span>{nextChapterPending ? <LoaderCircle className="h-4 w-4 shrink-0 animate-spin motion-reduce:animate-none" aria-hidden /> : <ChevronRight className="h-4 w-4 shrink-0" aria-hidden />}</span>
                </Link>
              ) : (
                <p className="mt-4 flex h-12 items-center justify-center border border-white/10 text-sm text-[#89867f]">{t("lastChapter")}</p>
              )}
              <button type="button" onClick={openMobileComments} className="mt-3 flex h-12 w-full items-center justify-center gap-2 border border-white/15 text-sm text-[#d7d1c8] hover:border-white/35 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]">
                <MessageCircle className="h-4 w-4" aria-hidden />{t("comments")}
                {commentCount !== null && <span className="tabular-nums text-xs text-[#89867f]">{commentCount}</span>}
              </button>
            </div>
          </div>
        )}
        </div>
        {/* The same thread in the two places it can live: the side panel from
            xl up, this column below it. Never both at once -- two live threads
            on one screen means two composers, two sort orders, and a comment
            posted in one of them that never appears in the other -- and the
            hidden one costs nothing, because a display:none section never
            crosses the lazy observer and so never asks for the thread at all.
            Neither needs a header of its own: the thread names itself, and the
            way back is the same bar that was already along the bottom. */}
        {currentChapter && !currentChapter.external_url && <>
          <div className="hidden border-t border-white/10 px-8 py-9 xl:block">
            <div className="flex max-w-[900px] flex-wrap items-center gap-x-6 gap-y-4">
              <div className="min-w-0">
                <p className="text-lg font-semibold">{t("chapterDiscussion")}</p>
                <p className="mt-1 text-sm leading-6 text-[#89867f]">{t("chapterDiscussionHint")}</p>
              </div>
              <button type="button" onClick={openComments} className="ml-auto flex h-11 shrink-0 items-center gap-2 border border-white/15 px-5 text-sm text-[#d7d1c8] hover:border-white/35 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]"><MessageCircle className="h-4 w-4" />{t("openCommentsShort")}</button>
            </div>
          </div>
          <div data-reader-chrome className={`${mobileComments ? "" : "hidden"} xl:hidden`}>
            <CommentsSection target={{ type: "chapter", id: currentChapter.id }} lazy tone="reader" onCount={setCommentCount} />
          </div>
        </>}
      </main>

      {/* The destination, riding in from the edge the finger came from. It is
          decoration for a gesture that already has a button in the bar below, so
          it is hidden from assistive technology and takes no taps of its own. */}
      {(drag !== null || hint) && (
        <div aria-hidden className="pointer-events-none fixed z-40 xl:hidden" style={swipeCardStyle}>
          <div className={`border border-white/10 bg-[#0b0d0c] p-5 shadow-[0_18px_36px_rgba(0,0,0,.45)] ${swipeBack ? "border-l-0" : "border-r-0"}`}>
            {swipeChapter ? <>
              <p className="text-[11px] uppercase tracking-[0.08em] transition-colors" style={{ color: swipeArmed ? "#e8e4dc" : "#89867f" }}>{swipeBack ? t("previousChapter") : t("nextChapter")}</p>
              <p className="mt-2 text-xl font-semibold leading-tight text-[#e8e4dc]">{t("chapter")} {swipeChapter.chapter_number}</p>
              {swipeChapter.name && <p className="mt-1 line-clamp-2 text-[13px] leading-5 text-[#9b978f]">{swipeChapter.name}</p>}
            </> : <p className="text-[13px] leading-5 text-[#9b978f]">{swipeBack ? t("firstChapter") : t("lastChapter")}</p>}
          </div>
          {swipeArmed && <span className="absolute inset-y-0 w-[3px] bg-[#d33b31]" style={swipeBack ? { right: 0 } : { left: 0 }} />}
        </div>
      )}

      <aside className={`fixed inset-y-0 right-0 z-40 hidden border-l border-white/10 bg-[#0b0d0c] xl:flex xl:flex-col ${chromeRestored ? "transition-[width] duration-300" : ""} ${rightOpen ? "w-[324px]" : "w-16"}`} aria-label={panelView === "comments" ? t("comments") : t("readingInfo")}>
        {rightOpen ? <div className="flex h-full min-h-0 flex-col">
          {/* Both views stay mounted. A reader who steps back to check which team
              they are reading must not lose a half-typed comment, and the thread
              they had scrolled through should still be where they left it. */}
          <div className={`${panelView === "comments" ? "hidden" : "flex"} min-h-0 flex-1 flex-col px-6 py-7`}>
            {/* Everything the reader only reads or sets scrolls; the two controls
                they act on -- the next chapter and the collapse -- stay pinned to
                the foot of the panel. The panel used to be short enough to fit a
                900px screen, so it simply stacked and the collapse button went
                off the bottom the moment another row was added. */}
            <div className="min-h-0 flex-1 overflow-y-auto [scrollbar-color:#494641_transparent] [scrollbar-width:thin]">
            <div className="flex items-start gap-4 border-b border-white/10 pb-6">{title?.cover_image && <img src={title.cover_image} alt="" className="h-32 w-20 object-cover" />}<div className="min-w-0 pt-1"><h1 className="text-2xl font-semibold leading-tight tracking-[-0.03em]">{titleName}</h1></div></div>
            <div className="border-b border-white/10 py-5 [&_.btn]:h-11 [&_.btn]:w-full [&_.btn]:justify-center [&_.btn]:border-white/20 [&_.btn]:bg-transparent [&_.btn]:text-[#e8e4dc] [&_.btn:hover]:border-white/40 [&_.btn:hover]:bg-white/[0.05] [&_.btn-secondary]:shadow-none">
              <AddToLibraryButton titleId={titleId} />
            </div>
            <dl className="space-y-6 border-b border-white/10 py-7 text-sm"><div><dt className="flex items-center gap-2 text-[#89867f]"><Languages className="h-4 w-4" />{t("readingLanguage")}</dt><dd className="mt-3"><select value={readingLanguage} onChange={(event) => changeReadingLanguage(event.target.value)} className="h-11 w-full border border-white/15 bg-[#111412] px-3 text-sm text-[#e8e4dc] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]" aria-label={t("chooseTranslation")}>{availableLanguages.map((language) => <option key={language} value={language}>{languageLabel(language, locale)}</option>)}</select></dd><dd className="mt-2 text-xs leading-5 text-[#77746f]">{t("onlyAvailableLanguages")}</dd></div><div>{translationBlock}</div><div>{pageViewControl}</div><div>{commentsRow}</div>{bugReportRow && <div>{bugReportRow}</div>}</dl>
            </div>
            <div className="mt-6 border-t border-white/10 pt-6"><p className="text-sm text-[#89867f]">{t("nextChapter")}</p><p className="mt-2 text-xl font-semibold">{continuation ? `${t("chapter")} ${continuation.chapter_number}` : t("lastChapter")}{handoffName && <span className="font-normal text-[#89867f]"> · {handoffName}</span>}</p>{handoff && <p className="mt-2 text-xs leading-5 text-[#89867f]">{t("handoffHint")}</p>}{nextHref && <Link href={nextHref} scroll={false} aria-busy={nextChapterPending} aria-disabled={chapterNavigationPending} onClick={() => beginChapterNavigation("next", nextHref)} className={`mt-5 flex h-12 items-center justify-between bg-[#b7352d] px-5 text-sm font-medium hover:bg-[#c83c33] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31] ${chapterNavigationPending ? "pointer-events-none opacity-75" : ""}`}>{nextChapterPending ? t("loadingChapter") : t("nextChapter")}{nextChapterPending ? <LoaderCircle className="h-4 w-4 animate-spin motion-reduce:animate-none" aria-hidden /> : <ChevronRight className="h-4 w-4" />}</Link>}</div>
            <button onClick={() => setInfoOpen(false)} className="mt-6 flex h-11 items-center justify-center gap-2 border border-white/15 text-sm text-[#b8b3aa] hover:border-white/30 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]"><PanelRightClose className="h-4 w-4" />{t("collapsePanel")}</button>
          </div>
          <div className={`${panelView === "comments" ? "flex" : "hidden"} min-h-0 flex-1 flex-col`}>
            {/* The way back sits at the top and never scrolls away: this view has
                no other exit, and the next chapter it gives up room for is still
                one arrow away in the bar along the bottom. */}
            <div className="flex h-14 shrink-0 items-center gap-3 border-b border-white/10 px-4">
              <button ref={backToInfoRef} onClick={closeComments} className="grid h-10 w-10 shrink-0 place-items-center border border-white/15 text-[#aaa69f] hover:border-white/35 hover:text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]" aria-label={t("backToInfo")}><ArrowLeft className="h-4 w-4" /></button>
              <span className="text-sm font-medium text-[#e8e4dc]">{t("comments")}</span>
              {commentCount !== null && <span className="ml-auto shrink-0 tabular-nums text-xs text-[#89867f]">{commentCount}</span>}
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto px-4 py-5 [scrollbar-color:#494641_transparent] [scrollbar-width:thin]">
              {currentChapter && !currentChapter.external_url && <CommentsSection target={{ type: "chapter", id: currentChapter.id }} lazy tone="panel" onCount={setCommentCount} />}
            </div>
          </div>
        </div> : <button onClick={() => setInfoOpen(true)} className="m-auto grid h-11 w-11 place-items-center border border-white/15 text-[#aaa69f] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]" aria-label={t("expandInfo")}><Languages className="h-4 w-4" /></button>}
      </aside>

      <footer data-reader-chrome className={`fixed inset-x-0 bottom-0 z-50 h-[76px] border-t border-white/10 bg-[#090b0a]/95 px-4 xl:px-6 ${chromeAnimated ? "transition-[left,right,transform,visibility] duration-200" : chromeRestored ? "transition-[left,right]" : ""} ${immersive && !mobileComments ? "invisible translate-y-full xl:visible xl:translate-y-0" : ""} ${leftOpen ? "xl:left-[310px]" : "xl:left-16"} ${rightOpen ? "xl:right-[324px]" : "xl:right-16"}`}>
        <div className="mx-auto flex h-full max-w-[900px] items-center gap-3 xl:gap-4"><NavButton href={previousHref} label={t("previousChapter")} pending={previousChapterPending} disabled={chapterNavigationPending} onNavigate={() => { if (previousHref) beginChapterNavigation("previous", previousHref); }}>{previousChapterPending ? <LoaderCircle className="h-4 w-4 animate-spin motion-reduce:animate-none" /> : <ArrowLeft className="h-4 w-4" />}</NavButton><div className="min-w-0 flex-1">{mobileComments ? (
          // The bar keeps its shape across both views -- same arrows, same four
          // squares, nothing moving sideways when the column swaps -- and only
          // the middle says which of the two is showing.
          <div className="flex items-center gap-2 text-sm text-[#d8d3ca]"><MessageCircle className="h-4 w-4 shrink-0 text-[#89867f]" aria-hidden /><span className="truncate">{t("comments")}</span>{commentCount !== null && <span className="ml-auto shrink-0 tabular-nums text-xs text-[#89867f]">{commentCount}</span>}</div>
        ) : (<><div className="mb-2 flex items-center gap-2 text-xs text-[#9b978f]">{/* The language is named in the header, by the control that sets it, and
                  the bar below xl is four squares and one line: spending that line on
                  a second copy only bought an ellipsis through the chapter. */}
              <span className="truncate">{chapterLabel}<span className="hidden xl:inline"> · {chapterLanguage}</span>{currentSource ? <span className="hidden xl:inline"> · {sourceLabel(currentSource)}</span> : null}</span>
          {/* A page number in the strip names a boundary the reader cannot see and
              cannot check. The percentage names the one thing they can. */}
          {pages.length > 0 && !showStrip
          ? <span className="ml-auto flex shrink-0 items-center gap-1 tabular-nums text-[#d8d3ca]">{t("pageShort")} {page}<span className="text-[#77746f]">/ {pages.length}</span></span>
          : <span className="ml-auto shrink-0 tabular-nums">{progress}%</span>}</div>
          {/* Two readings of one bar, and they agree: the fill is how far the strip
              has been scrolled, the handle is which page that lands on. The input is
              transparent and sits over the bar, so the control the reader drags is
              the progress bar they were already watching. */}
          <div className="relative"><div className="h-1 bg-white/10"><div className="h-full bg-[#d33b31] transition-[width]" style={{ width: `${progress}%` }} /></div>
            {pages.length > 1 && <input type="range" min={1} max={pages.length} step={1} value={page} onChange={(event) => scrollToPage(Number(event.target.value))} aria-label={t("goToPage")} aria-valuetext={t("pageAlt", { page, total: pages.length })} className="absolute inset-x-0 -top-[22px] h-11 w-full cursor-pointer appearance-none bg-transparent focus:outline-none [&::-webkit-slider-runnable-track]:h-11 [&::-webkit-slider-runnable-track]:bg-transparent [&::-webkit-slider-thumb]:mt-[15px] [&::-webkit-slider-thumb]:h-3.5 [&::-webkit-slider-thumb]:w-3.5 [&::-webkit-slider-thumb]:appearance-none [&::-webkit-slider-thumb]:rounded-full [&::-webkit-slider-thumb]:border-2 [&::-webkit-slider-thumb]:border-[#090b0a] [&::-webkit-slider-thumb]:bg-[#e8dfcf] [&::-moz-range-track]:h-11 [&::-moz-range-track]:bg-transparent [&::-moz-range-thumb]:h-3.5 [&::-moz-range-thumb]:w-3.5 [&::-moz-range-thumb]:appearance-none [&::-moz-range-thumb]:rounded-full [&::-moz-range-thumb]:border-2 [&::-moz-range-thumb]:border-[#090b0a] [&::-moz-range-thumb]:bg-[#e8dfcf] focus-visible:[&::-webkit-slider-thumb]:ring-2 focus-visible:[&::-webkit-slider-thumb]:ring-[#d33b31] focus-visible:[&::-moz-range-thumb]:ring-2 focus-visible:[&::-moz-range-thumb]:ring-[#d33b31]" />}
          </div></>)}</div><NavButton href={nextHref} label={t("nextChapter")} pending={nextChapterPending} disabled={chapterNavigationPending} onNavigate={() => { if (nextHref) beginChapterNavigation("next", nextHref); }}>{nextChapterPending ? <LoaderCircle className="h-4 w-4 animate-spin motion-reduce:animate-none" /> : <ArrowRight className="h-4 w-4" />}</NavButton>
        {currentChapter && !currentChapter.external_url && <>
          <span aria-hidden className="h-6 w-px shrink-0 bg-white/10 xl:hidden" />
          {/* The one place on a phone where the size of the discussion can be
              read, and the square has to stay 44px wide for it: this bar is
              four squares and a line, and a button that grew a digit would
              shove the whole row sideways the moment the count arrived. So
              the number goes under the icon rather than beside it. */}
          <button type="button" onClick={mobileComments ? closeMobileComments : openMobileComments} aria-label={mobileComments ? t("backToPages") : commentCount === null ? t("openComments") : t("openCommentsCounted", { count: commentCount })} className="grid h-11 w-11 shrink-0 place-items-center border border-white/15 text-[#d7d1c8] hover:border-white/35 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31] xl:hidden">
            {mobileComments ? <X className="h-4 w-4" /> : (
              <span className="flex flex-col items-center leading-none">
                <MessageCircle className="h-4 w-4" aria-hidden />
                {/* Three digits stop being legible at this size, and no
                    chapter thread that big needs an exact number on a bar. */}
                {commentCount !== null && <span aria-hidden className="mt-1 tabular-nums text-[10px] text-[#9b978f]">{commentCount > 99 ? "99+" : commentCount}</span>}
              </span>
            )}
          </button>
        </>}</div>
      </footer>

      {rewardNotice && <div className="fixed bottom-[88px] left-1/2 z-[70] flex w-[min(calc(100%_-_2rem),390px)] -translate-x-1/2 items-center gap-4 border border-[#4f4a40] bg-[#151a17] px-4 py-3 text-[#e9e7d9] shadow-[0_12px_32px_rgba(0,0,0,.35)] motion-reduce:transition-none" role="status" aria-live="polite"><div className="min-w-0 flex-1"><strong className="block text-sm font-medium">{t("rewardEarned", { amount: rewardNotice.amount })}</strong><span className="mt-1 block text-xs tabular-nums text-[#aaa99f]">{t("rewardBalance", { balance: rewardNotice.balance })}</span></div><button type="button" onClick={() => setRewardNotice(null)} className="grid h-11 w-11 shrink-0 place-items-center border border-white/15 text-[#aaa99f] hover:border-white/35 hover:text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d56447]" aria-label={t("dismissReward")}><X className="h-4 w-4" /></button></div>}

      {/* The same form the rest of the site opens, carrying what the rest of
          the site cannot know. It portals out of the reader, so the 76px bar
          and the panels are no more in its way than the artwork is. */}
      {bugConfig?.enabled && (
        <BugReportDialog open={bugOpen} onOpenChange={setBugOpen} maxLength={bugConfig.max_length} context={bugContext} />
      )}
    </div>
  );
}

function ReaderState({ icon, title, body, children }: { icon: React.ReactNode; title: string; body: string; children: React.ReactNode }) {
  return <section className="grid min-h-[70vh] place-items-center bg-[#eadfc8] px-6 text-center text-[#171513]" role="status"><div className="max-w-lg text-[#9a312a]">{icon}<h1 className="mt-6 text-3xl font-semibold tracking-[-0.03em] text-[#171513]">{title}</h1><p className="mx-auto mt-4 max-w-md leading-7 text-[#5d554a]">{body}</p>{children}</div></section>;
}

function NavButton({ href, label, pending, disabled, onNavigate, children }: { href: string | null; label: string; pending: boolean; disabled: boolean; onNavigate: () => void; children: React.ReactNode }) {
  return href ? <Link href={href} scroll={false} aria-label={label} aria-busy={pending} aria-disabled={disabled} onClick={onNavigate} className={`grid h-11 w-11 shrink-0 place-items-center border border-white/15 hover:border-white/35 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31] ${disabled ? "pointer-events-none opacity-60" : ""}`}>{children}</Link> : <span aria-hidden className="grid h-11 w-11 shrink-0 place-items-center border border-white/10 text-white/20">{children}</span>;
}
