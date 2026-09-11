"""What the MangaDex cover proxy accepts into an outbound request.

The route pastes both path segments into a URL it then fetches, so the shapes it
accepts are the whole security boundary: anything looser turns a cover proxy
into a general-purpose fetcher for whatever a visitor puts in the path.
"""
import pytest

from app.api.covers import _COVER_FILE


@pytest.mark.parametrize("file_name", [
    # What the API actually hands out: the cover's own UUID, and the resized
    # variants with their doubled extension.
    "172015c3-60ea-4332-b773-446036814b87.jpg",
    "172015c3-60ea-4332-b773-446036814b87.jpg.256.jpg",
    "76e659b9-1e1a-4c0c-b1d1-9da0d98408e4.png.512.jpg",
])
def test_the_file_names_mangadex_hands_out_are_accepted(file_name):
    assert _COVER_FILE.match(file_name)


@pytest.mark.parametrize("file_name", [
    "../../../etc/passwd",
    "172015c3-60ea-4332-b773-446036814b87.jpg/../../x.jpg",
    "172015c3-60ea-4332-b773-446036814b87.svg",
    "172015c3-60ea-4332-b773-446036814b87.jpg.9999.jpg",
    "cover.jpg",
    "",
])
def test_anything_else_is_refused(file_name):
    assert _COVER_FILE.match(file_name) is None
