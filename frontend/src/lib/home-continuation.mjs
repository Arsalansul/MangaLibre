/**
 * Prefer titles the reader still explicitly marks as active, then titles they
 * plan to read. Local progress is a position inside those shelves, never
 * evidence that a completed, dropped or postponed title should become active.
 */
export function rankHomeContinuations(candidates, latestTitleId = null) {
  const active = candidates.filter(({ entry }) => entry.status === "reading");
  const planned = candidates.filter(({ entry }) => entry.status === "plan_to_read");

  const latest = latestTitleId === null
    ? undefined
    : active.find(({ entry }) => entry.title_id === latestTitleId);
  const withProgress = active.filter(({ progress }) => progress.read_logical_chapters.length > 0);
  const withoutProgress = active.filter(({ progress }) => progress.read_logical_chapters.length === 0);

  return [latest, ...withProgress, ...withoutProgress, ...planned].filter(
    (candidate, index, ranked) => candidate && ranked.indexOf(candidate) === index,
  );
}

export function selectHomeContinuation(candidates, latestTitleId = null) {
  return rankHomeContinuations(candidates, latestTitleId)[0] ?? null;
}

export function isLastAvailableChapterRead(progress, chapters) {
  const last = chapters.at(-1);
  return last?.logical_chapter_id != null
    && progress.read_logical_chapters.includes(last.logical_chapter_id);
}
