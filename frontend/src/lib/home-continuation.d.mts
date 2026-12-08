import type { LibraryEntry, ReadProgress } from "@/types/types";

export type HomeContinuationCandidate = {
  entry: LibraryEntry;
  progress: ReadProgress;
};

export function selectHomeContinuation(
  candidates: HomeContinuationCandidate[],
  latestTitleId?: number | null,
): HomeContinuationCandidate | null;
