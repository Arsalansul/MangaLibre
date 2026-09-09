import type { Chapter, TitleSource } from "@/types/types";

/** The languages chapters are published in here, for filter menus. */
export const CHAPTER_LANGUAGE_LABELS: Record<string, string> = {
  ru: "Русский",
  en: "English",
  ja: "日本語",
  ko: "한국어",
  zh: "中文",
};

/** Reading order for those same languages: the menu order is the list order. */
const LANGUAGE_ORDER = Object.keys(CHAPTER_LANGUAGE_LABELS);

export function chapterLanguageLabel(language: string): string {
  return language.toUpperCase();
}

/**
 * Every language the title has, and how far its fullest translation got.
 *
 * The count answers "how much of this story can I read in Russian", which is a
 * fact about the title -- so it must not move when the reader switches teams.
 * `chapters` is one translation's worth and can only ever be a floor; `sources`
 * reports every translation, and the widest of them is the honest number.
 */
export function languageCoverage(chapters: Chapter[], sources: TitleSource[] = []): Array<{ language: string; count: number }> {
  const counts = new Map<string, number>();
  const widen = (language: string, count: number) =>
    counts.set(language, Math.max(counts.get(language) ?? 0, count));

  const numbers = new Map<string, Set<string>>();
  for (const chapter of chapters) {
    const language = chapter.language.toLowerCase();
    if (!numbers.has(language)) numbers.set(language, new Set());
    numbers.get(language)!.add(chapter.chapter_number.trim());
  }
  for (const [language, chapterNumbers] of numbers) widen(language, chapterNumbers.size);
  for (const source of sources) widen(source.language.toLowerCase(), source.chapters_count);

  return [...counts.entries()]
    .map(([language, count]) => ({ language, count }))
    .sort((left, right) => {
      const leftOrder = LANGUAGE_ORDER.indexOf(left.language);
      const rightOrder = LANGUAGE_ORDER.indexOf(right.language);
      return (leftOrder < 0 ? LANGUAGE_ORDER.length : leftOrder) - (rightOrder < 0 ? LANGUAGE_ORDER.length : rightOrder)
        || left.language.localeCompare(right.language);
    });
}

export function maxChapterCount(chapters: Chapter[], sources: TitleSource[] = []): number {
  return Math.max(0, ...languageCoverage(chapters, sources).map(({ count }) => count));
}
