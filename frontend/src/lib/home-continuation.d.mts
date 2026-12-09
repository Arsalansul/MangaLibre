import type { Chapter, LibraryEntry, ReadProgress } from "@/types/types";

export type HomeContinuationCandidate = {
  entry: LibraryEntry;
  progress: ReadProgress;
};

export function selectHomeContinuation(
  candidates: HomeContinuationCandidate[],
  latestTitleId?: number | null,
): HomeContinuationCandidate | null;

export function rankHomeContinuations(
  candidates: HomeContinuationCandidate[],
  latestTitleId?: number | null,
): HomeContinuationCandidate[];

export function isLastAvailableChapterRead(
  progress: ReadProgress,
  chapters: Chapter[],
): boolean;
