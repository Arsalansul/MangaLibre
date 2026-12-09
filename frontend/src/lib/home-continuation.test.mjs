import assert from "node:assert/strict";
import test from "node:test";

import {
  isLastAvailableChapterRead,
  rankHomeContinuations,
  selectHomeContinuation,
} from "./home-continuation.mjs";

const candidate = (id, status, read = []) => ({
  entry: { id, title_id: id, status },
  progress: { read_logical_chapters: read },
});

test("an old unfinished chapter cannot reactivate a completed title", () => {
  const completed = candidate(1, "completed", [11]);
  assert.equal(selectHomeContinuation([completed], 1), null);
});

test("active reading with progress is selected", () => {
  const reading = candidate(2, "reading", [21]);
  assert.equal(selectHomeContinuation([candidate(1, "completed", [11]), reading]), reading);
});

test("active reading without progress can start from its first chapter", () => {
  const reading = candidate(2, "reading");
  assert.equal(selectHomeContinuation([reading]), reading);
});

test("planned titles follow the reading shelf", () => {
  const planned = candidate(4, "plan_to_read");
  assert.equal(selectHomeContinuation([
    candidate(1, "completed", [11]),
    candidate(2, "dropped", [21]),
    candidate(3, "on_hold"),
    planned,
  ], 2), planned);
});

test("reading titles stay ahead of planned titles", () => {
  const planned = candidate(1, "plan_to_read");
  const reading = candidate(2, "reading");
  assert.deepEqual(rankHomeContinuations([planned, reading], 1), [reading, planned]);
});

test("a library without reading or planned titles leaves the discovery hero alone", () => {
  assert.equal(selectHomeContinuation([
    candidate(1, "completed", [11]),
    candidate(2, "dropped", [21]),
    candidate(3, "on_hold"),
  ], 2), null);
});

test("a title is finished for the hero when its last available chapter was read", () => {
  const progress = candidate(1, "reading", [11, 12]).progress;
  const chapters = [
    { id: 101, logical_chapter_id: 11 },
    { id: 102, logical_chapter_id: 12 },
  ];
  assert.equal(isLastAvailableChapterRead(progress, chapters), true);
});

test("an earlier gap does not revive a title after its last chapter was read", () => {
  const progress = candidate(1, "reading", [12]).progress;
  const chapters = [
    { id: 101, logical_chapter_id: 11 },
    { id: 102, logical_chapter_id: 12 },
  ];
  assert.equal(isLastAvailableChapterRead(progress, chapters), true);
});

test("the next active title remains available after a finished lead is skipped", () => {
  const finished = candidate(1, "reading", [11]);
  const next = candidate(2, "reading", [21]);
  assert.deepEqual(rankHomeContinuations([finished, next], 1), [finished, next]);
});

test("a title with an unread last chapter remains eligible", () => {
  const progress = candidate(1, "reading", [11]).progress;
  const chapters = [
    { id: 101, logical_chapter_id: 11 },
    { id: 102, logical_chapter_id: 12 },
  ];
  assert.equal(isLastAvailableChapterRead(progress, chapters), false);
});
