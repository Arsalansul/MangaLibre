/**
 * Choose only from titles the reader still explicitly marks as active.
 * Local progress is a position inside that set, never evidence that a title
 * completed, dropped or postponed later should become active again.
 */
export function selectHomeContinuation(candidates, latestTitleId = null) {
  const active = candidates.filter(({ entry }) => entry.status === "reading");
  if (!active.length) return null;

  return (latestTitleId === null
    ? undefined
    : active.find(({ entry }) => entry.title_id === latestTitleId))
    ?? active.find(({ progress }) => progress.read_logical_chapters.length > 0)
    ?? active[0];
}
