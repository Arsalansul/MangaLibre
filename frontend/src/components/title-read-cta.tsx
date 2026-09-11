"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useQuery } from "react-query";
import { ArrowRight, BookOpen } from "lucide-react";
import { fetchReadProgress, fetchTitleChapters } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { languageCoverage } from "@/lib/chapter-language";
import { localize, useUiLocale } from "@/stores/ui-locale";
import type { Chapter, TitleSource } from "@/types/types";

// Both written by the reader: the translation it chose, and the chapter it was
// last opened on. Same keys the chapter list and the home hero read back.
const TRANSLATION_KEY = "webmanga:translation:";
const LAST_CHAPTER_KEY = "webmanga:last-chapter:";

interface StoredPlace {
  translation: string | null;
  lastChapterId: number | null;
}

/**
 * The one button the title page leads with, in whichever of its two jobs applies.
 *
 * A reader on chapter forty-two is not offered chapter one. The label swaps to
 * "Продолжить" and names the chapter it will open, because the button in the
 * chapters tab points at the first *unread* chapter while this one points at the
 * last *opened* one -- and on the same page two buttons that disagree have to say
 * so out loud. The two differ because a chapter is marked read the moment it is
 * opened: whoever read three pages and left has the rest of that chapter waiting,
 * and sending them to the next one would silently skip it. Erring towards a
 * chapter already seen costs a click; erring the other way costs a chapter.
 */
export function TitleReadCta({ titleId, chapters, sources }: { titleId: number; chapters: Chapter[]; sources: TitleSource[] }) {
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const { isAuthenticated } = useAuth();
  // Null until the browser has been asked. The server has no way to know any of
  // this, so it paints "Читать с начала" -- right for every first-time visitor
  // and every crawler -- and the swap happens on the first client frame.
  const [stored, setStored] = useState<StoredPlace | null>(null);

  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(`${LAST_CHAPTER_KEY}${titleId}`);
      const parsed = Number(raw);
      setStored({
        translation: window.localStorage.getItem(`${TRANSLATION_KEY}${titleId}`),
        lastChapterId: raw && Number.isInteger(parsed) ? parsed : null,
      });
    } catch {
      // Storage can be unavailable; the button simply stays on its first job.
      setStored({ translation: null, lastChapterId: null });
    }
  }, [titleId]);

  // The server sends whichever translation covers the most of the title, which
  // is not necessarily the one the reader picked. Asked for under the chapter
  // list's own query key, so opening the tab afterwards costs no second request.
  const serverTranslation = chapters[0]?.translation_key ?? null;
  const wantsOther = Boolean(stored?.translation && stored.translation !== serverTranslation);
  const { data: chosenChapters } = useQuery(
    ["chapters", titleId, stored?.translation ?? null],
    () => fetchTitleChapters(titleId, { source: stored?.translation ?? undefined }),
    { enabled: wantsOther },
  );
  const list = chosenChapters ?? chapters;

  // The language tabs open on the first language the title has in reading order,
  // so that is the language this button has to mean too: a Russian reader sent
  // to an English chapter one was the old behaviour of taking `chapters[0]` off
  // a list that mixes every language together.
  const language = languageCoverage(chapters, sources)[0]?.language;
  const inLanguage = list.filter((chapter) => chapter.language.toLowerCase() === language);
  const reading = inLanguage.length ? inLanguage : list;

  const lastChapterId = stored?.lastChapterId ?? null;
  const lastHere = lastChapterId === null ? null : reading.find((chapter) => chapter.id === lastChapterId) ?? null;
  // A chapter read under another translation is not in this list at all, and
  // `for_chapter` is the ask that returns the list it does belong to.
  const { data: chaptersForLast } = useQuery(
    ["chapters", titleId, "for-chapter", lastChapterId],
    () => fetchTitleChapters(titleId, { forChapter: lastChapterId ?? undefined }),
    { enabled: lastChapterId !== null && !lastHere && (!wantsOther || chosenChapters !== undefined) },
  );
  const lastChapter = lastHere
    ?? (lastChapterId === null ? null : chaptersForLast?.find((chapter) => chapter.id === lastChapterId) ?? null);

  const { data: readProgress } = useQuery(
    ["read-progress", titleId],
    () => fetchReadProgress(titleId),
    { enabled: isAuthenticated, refetchOnMount: "always" },
  );
  // Progress names logical chapters, the identity every translation shares.
  const readIds = new Set(readProgress?.read_logical_chapters ?? []);
  const isRead = (chapter: Chapter) => Boolean(chapter.logical_chapter_id && readIds.has(chapter.logical_chapter_id));
  const started = readIds.size > 0;
  const firstUnread = started ? reading.find((chapter) => !isRead(chapter)) ?? null : null;
  // Nothing left to continue to, so the only thing left is to read it again --
  // and the label goes back to where it started rather than to a dead end.
  const finished = started && reading.length > 0 && reading.every(isRead);
  // Where the reader was, or -- on a device that has never opened this title --
  // where the server says they got to.
  const resume = finished ? null : lastChapter ?? firstUnread;
  const target = resume ?? reading[0] ?? null;
  if (!target) return null;

  const label = resume
    ? `${l("Продолжить", "Continue")} · ${l("Гл.", "Ch.")} ${resume.chapter_number}`
    : l("Читать с начала", "Read from the beginning");

  return (
    <Link
      href={target.external_url || `/read/${titleId}/${target.id}`}
      target={target.external_url ? "_blank" : undefined}
      rel={target.external_url ? "noopener noreferrer" : undefined}
      // One fixed box for both labels: the swap lands a frame after hydration,
      // and a button that resizes then would shove "В библиотеку" sideways
      // under a cursor already on its way to it.
      className="btn btn-primary inline-flex min-w-[13.5rem] max-w-full items-center justify-center gap-2 border border-transparent"
    >
      {resume ? null : <BookOpen className="h-4 w-4 shrink-0" aria-hidden />}
      <span className="truncate">{label}</span>
      {/* The same arrow the chapters tab puts on its "Читать" pill, so continuing
          looks like continuing everywhere on the page. */}
      {resume ? <ArrowRight className="h-4 w-4 shrink-0" aria-hidden /> : null}
    </Link>
  );
}
