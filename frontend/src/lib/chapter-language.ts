import type { Chapter } from "@/types/types";

const LANGUAGE_ORDER = ["ru", "en", "ja", "ko", "zh"];

export function chapterLanguageLabel(language: string): string {
  return language.toUpperCase();
}

/** Count chapter numbers, not translation releases, for every language. */
export function chapterLanguages(chapters: Chapter[]): Array<{ language: string; count: number }> {
  const numbers = new Map<string, Set<string>>();
  for (const chapter of chapters) {
    const language = chapter.language.toLowerCase();
    if (!numbers.has(language)) numbers.set(language, new Set());
    numbers.get(language)!.add(chapter.chapter_number.trim());
  }
  return [...numbers.entries()]
    .map(([language, chapterNumbers]) => ({ language, count: chapterNumbers.size }))
    .sort((left, right) => {
      const leftOrder = LANGUAGE_ORDER.indexOf(left.language);
      const rightOrder = LANGUAGE_ORDER.indexOf(right.language);
      return (leftOrder < 0 ? LANGUAGE_ORDER.length : leftOrder) - (rightOrder < 0 ? LANGUAGE_ORDER.length : rightOrder)
        || left.language.localeCompare(right.language);
    });
}

export function maxChapterCount(chapters: Chapter[]): number {
  return Math.max(0, ...chapterLanguages(chapters).map(({ count }) => count));
}
