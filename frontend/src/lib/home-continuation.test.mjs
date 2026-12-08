import assert from "node:assert/strict";
import test from "node:test";

import { selectHomeContinuation } from "./home-continuation.mjs";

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

test("a library without active reading leaves the discovery hero alone", () => {
  assert.equal(selectHomeContinuation([
    candidate(1, "completed", [11]),
    candidate(2, "dropped", [21]),
    candidate(3, "on_hold"),
    candidate(4, "plan_to_read"),
  ], 2), null);
});
