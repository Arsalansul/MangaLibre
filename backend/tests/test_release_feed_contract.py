"""What it means for a source to have an updates page."""

import pytest

from app.services.chapter_providers.base import (
    FeedEntry,
    ReleaseFeedProvider,
    SourceChapter,
    SourceTitleCandidate,
)


class _ChaptersOnly:
    """A source that answers about one title at a time and nothing else."""

    key = "example-chapters-only"

    async def get_chapters(self, source_title_id, *, languages, limit=100, offset=0):
        raise NotImplementedError


class _WithFeed(_ChaptersOnly):
    """A source that can also say what it has just published."""

    key = "example-with-feed"

    async def latest_releases(self, *, page: int = 1):
        return (
            FeedEntry(
                candidate=SourceTitleCandidate(
                    source_id=f"work-{page}", title="Кайдзю №8", cover_url=None
                ),
            ),
        )


def test_having_the_method_is_the_whole_answer():
    # Not a flag to set and not a registry to keep in step: a source either
    # knows how to read an updates page or it does not, and the walker asks the
    # object itself rather than a second list that can fall out of date.
    assert isinstance(_WithFeed(), ReleaseFeedProvider)
    assert not isinstance(_ChaptersOnly(), ReleaseFeedProvider)


@pytest.mark.asyncio
async def test_a_feed_that_names_no_chapters_says_so_with_an_empty_tuple():
    # Most feeds report works, not releases. The walker must be able to tell
    # "this feed told us nothing about chapters" from "this feed told us the
    # title has no chapters", so the default is empty rather than None -- the
    # first is a fact about the feed, the second would be a claim about the
    # work that no feed ever makes.
    entry = (await _WithFeed().latest_releases())[0]
    assert entry.chapters == ()
    assert entry.candidate.source_id == "work-1"


def test_a_feed_entry_carries_the_candidate_a_row_is_made_of():
    # The fields a candidate row needs live in one place, so filing one is a
    # copy of `entry.candidate` rather than three fields moved by hand.
    entry = FeedEntry(
        candidate=SourceTitleCandidate(
            source_id="01J76XYD4QRG8G6N69W99GE8K0",
            title="Кайдзю №8",
            cover_url="https://example.test/cover.jpg",
        ),
        chapters=(
            SourceChapter(source_id="chapter-1", chapter_number="130", language="ru"),
        ),
    )
    assert entry.candidate.title == "Кайдзю №8"
    assert entry.chapters[0].chapter_number == "130"
    with pytest.raises(Exception):
        # Frozen on purpose: a walker hands the same entry to the classifier
        # and to the refresh, and neither may edit what the other reads.
        entry.chapters = ()
