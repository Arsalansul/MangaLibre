"""What the catalogue matcher treats as evidence that two cards are one work."""
from types import SimpleNamespace

from app.services.authors import author_key, author_keys, author_names
from app.services.title_match import (
    AUTHOR_AGREE,
    AUTO_ACCEPT_SCORE,
    NAME_EXACT,
    comparable_text,
    confident_leader,
    dominant_script,
    group_key_for,
    match_local_titles,
    normalized_name,
    rank_matches,
    same_work,
)
from app.services.mwx_metadata import metadata_snapshot


def index(*entries):
    name_index = {}
    for title_id, *names in entries:
        for name in names:
            name_index.setdefault(normalized_name(name), set()).add(title_id)
    return name_index


def snapshot(names, authors=()):
    return {"alt_titles": list(names), "authors": list(authors)}


def test_author_field_is_split_into_people():
    assert author_names("WATANABE Jun") == ["WATANABE Jun"]
    assert author_names("Story: Oda, Art & Nakamura") == ["Oda", "Nakamura"]


def test_what_a_name_carries_in_brackets_is_not_part_of_it():
    # The catalogue writes the native spelling there, disambiguates people who
    # share a name, and the scrapers leave page furniture behind. A source
    # naming the same person writes the name alone, and the two must meet.
    assert author_key("Jung") == author_key("Jung (정)")
    assert author_key("HoDuYongSa") == author_key("Hoduyongsa (호두용사)")
    assert author_key("Xavier Mayne") == author_key("Xavier Mayne [Add]")
    # A name that is nothing but a bracket still names someone.
    assert author_key("(マンガ)") == author_key("マンガ")
    assert author_key("Aruko") != author_key("Naruhodo")


def test_a_source_saying_nothing_produces_no_author():
    # Left as a person, these join every title whose source has no author data.
    assert author_names("Updating") == []
    assert author_names("-") == []
    assert author_names(None) == []


def test_a_source_describing_the_work_in_the_author_field_produces_no_author():
    # MANGAFREAK fills the field with the publication status for every title it
    # has. Kept, it would make one prolific "author" of a few thousand works
    # that have nothing to do with each other -- the same false signal as a
    # placeholder, only harder to notice because it reads like a sentence.
    assert author_names("This is ON-GOING series") == []
    for status in ["Ongoing", "ON-GOING", "on going", "Completed", "Hiatus",
                   "Cancelled", "Выходит", "Завершён"]:
        assert author_names(status) == [], status
    # The status survives being mixed in with real people: the field is split
    # first, so only the fragment that is not a name is dropped.
    assert author_names("WATANABE Jun, ongoing") == ["WATANABE Jun"]


def test_the_filter_for_sentences_does_not_reach_people():
    # Every one of these is somebody. A rule matching on substrings would take
    # `ONE` out of `finished`, and one matching single words would take a
    # scanlation group called after an ordinary word.
    for name in ["ONE", "Boichi", "WATANABE Jun", "MATSUMOTO Naoya",
                 "Isa Yuki", "Ono Natsume", "Ise Katsura", "Manga Club",
                 "Art of War", "The Seriesly Good Scans"]:
        assert author_names(name) == [name], name
    assert author_names("Story: Oda, Art & Nakamura") == ["Oda", "Nakamura"]


def test_a_name_compares_the_same_in_either_order():
    assert author_key("YOU Ling") == author_key("Ling You") == author_key("you, ling")
    assert author_key("YOU Ling") != author_key("YOU Ming")


def test_one_person_spelled_in_two_romanisations_is_one_person():
    # Every site picks Hepburn or Kunrei without saying which, so the same
    # mangaka arrives under two spellings and fails to recognise himself.
    for hepburn, kunrei in [("Tsukushi Akihito", "TUKUSHI Akihito"),
                            ("Matsuena Shun", "MATSUENA Syun"),
                            ("Souryou Fuyumi", "SOURYO Fuyumi"),
                            ("Oshimi Shuuzou", "Oshimi Shuzo"),
                            ("Aikawa Yuu", "AIKAWA Yu"),
                            ("Ooshima Towa", "OSHIMA Towa")]:
        assert author_keys([hepburn]) & author_keys([kunrei]), hepburn
    # Folding spellings must not fold people together.
    assert not author_keys(["Oda Eiichirou"]) & author_keys(["Oda Eiichi"])


def test_a_name_divided_differently_is_the_same_name():
    # Sources disagree about where the parts of a name divide, and a sorted set
    # of words cannot see past it.
    assert author_keys(["NARUHO DO"]) & author_keys(["Naruhodo"])
    assert author_keys(["Im-aeju"]) & author_keys(["Im Ae-Ju"])
    assert not author_keys(["Im Ae-Ju"]) & author_keys(["Im Ae-Jun"])


def test_bracket_content_is_not_indexed_as_a_name():
    provider = SimpleNamespace(language="en", capabilities=SimpleNamespace(supported_languages={"en"}), spec={})
    result = metadata_snapshot(provider, {"title": "Montage (WATANABE Jun)", "author": "WATANABE Jun"})
    assert "WATANABE Jun" not in result["alt_titles"]
    assert "Montage" in result["alt_titles"]
    assert result["authors"] == ["WATANABE Jun"]


def test_a_long_shared_name_still_matches_on_its_own():
    matches = match_local_titles(snapshot(["Frieren at the Funeral"]),
                                index((7, "Frieren at the Funeral")), {})
    assert matches == {7}


def test_a_short_name_alone_does_not_merge_unrelated_titles():
    # Every one of these is a different work that happens to be called "Hero".
    name_index = index((1, "Hero"), (2, "Hero"), (3, "Hero"))
    assert match_local_titles(snapshot(["Hero"]), name_index, {}) == {1, 2, 3}
    assert match_local_titles(snapshot(["Hero"], ["YOU Ling"]), name_index,
                              {2: {author_key("Ling You")}}) == {2}


def test_a_short_name_outside_the_latin_alphabet_stays_strong():
    assert match_local_titles(snapshot(["ワンピース"]), index((4, "ワンピース")), {}) == {4}


def test_an_author_the_source_does_not_know_leaves_the_case_open():
    # Narrowing to nothing would create a second copy of a title we already
    # have, which is the one outcome the queue exists to prevent.
    name_index = index((1, "Again"), (2, "Again"))
    assert match_local_titles(snapshot(["Again"], ["Nobody At All"]), name_index,
                              {1: {author_key("Someone Else")}}) == {1, 2}


def local(title_id, name, authors=(), description=None, genres=(), status=None, alt=()):
    return SimpleNamespace(
        id=title_id, title=name, localized_titles={}, alt_titles=list(alt),
        authors=[SimpleNamespace(name=value) for value in authors],
        genres=[SimpleNamespace(name=value) for value in genres],
        description=description, status=status,
    )


def card(name, authors=(), description=None, genres=(), status=None, alt=()):
    return {"title": name, "alt_titles": [name, *alt], "authors": list(authors),
            "description": description, "genres": list(genres), "status": status}


SUMMARY = ("A pharmacist is taken into the imperial rear palace and keeps solving "
           "poisonings she was never asked about.")


def test_an_exact_name_alone_never_decides():
    # It is precisely the evidence that caused the collision.
    ranked = rank_matches(card("Frieren at the Funeral"),
                          [local(1, "Frieren at the Funeral"), local(2, "Frieren at the Funeral")])
    assert [match.score for match in ranked] == [NAME_EXACT, NAME_EXACT]
    assert confident_leader(ranked) is None


def test_the_author_the_source_names_wins_the_pair():
    ranked = rank_matches(
        card("Silverwing Chronicle", ["YOU Ling"]),
        [local(1, "Silverwing Chronicle", ["Someone Else"]),
         local(2, "Silverwing Chronicle", ["Ling You"])])
    assert [match.title_id for match in ranked] == [2, 1]
    assert ranked[0].signals["authors"] == "match"
    assert ranked[1].signals["authors"] == "differ"
    assert confident_leader(ranked) == 2


def test_a_name_short_enough_to_be_shared_cannot_reach_the_threshold():
    # "Hero" is four latin characters: an agreeing author is the only reason
    # this pair is even a pair, and it is not reason enough to merge unasked.
    ranked = rank_matches(card("Hero", ["YOU Ling"]),
                          [local(1, "Hero", ["Ling You"]), local(2, "Hero")])
    assert ranked[0].signals["name"] == "weak"
    assert ranked[0].score < AUTO_ACCEPT_SCORE
    assert confident_leader(ranked) is None


def test_the_same_summary_carries_a_decision_on_its_own():
    ranked = rank_matches(card("Kusuriya", description=SUMMARY),
                          [local(1, "Kusuriya", description=SUMMARY), local(2, "Kusuriya")])
    assert ranked[0].signals["description"] == "match"
    assert ranked[1].signals["description"] == "unknown"
    assert confident_leader(ranked) == 1


def test_a_colouring_is_not_what_a_source_naming_the_work_plainly_means():
    # The pair with nothing to choose between it: a colouring carries the
    # original's name, author and summary, so every other signal is a tie.
    ranked = rank_matches(
        card("Toriko", ["Shimabukuro Mitsutoshi"], description=SUMMARY),
        [local(1, "Toriko", ["Shimabukuro Mitsutoshi"], description=SUMMARY),
         local(2, "Toriko (Official Colored)", ["Shimabukuro Mitsutoshi"], description=SUMMARY)])
    assert [match.title_id for match in ranked] == [1, 2]
    assert ranked[1].signals["edition"] == "differ"
    assert confident_leader(ranked) == 1


def test_a_bracket_the_source_did_not_ask_for_loses_to_the_plain_row():
    # No vocabulary to learn: every site invents its own word for a release,
    # and what separates the two rows is that the catalogue holds both.
    for qualifier in ("(Book Version)", "(Oneshot)", "(Promo)", "(SEASON 3)", "[Magazine]"):
        ranked = rank_matches(
            card("unOrdinary", ["Uru-chan"], description=SUMMARY),
            [local(1, "unOrdinary", ["Uru-chan"], description=SUMMARY),
             local(2, f"unOrdinary {qualifier}", ["Uru-chan"], description=SUMMARY)])
        assert [match.title_id for match in ranked] == [1, 2], qualifier
        assert ranked[1].signals["edition"] == "differ"


def test_a_source_that_asks_for_the_bracket_gets_it():
    ranked = rank_matches(
        card("Ruri Dragon (Oneshot)", ["Masaoki Shindo"], description=SUMMARY),
        [local(1, "Ruri Dragon", ["Masaoki Shindo"], description=SUMMARY),
         local(2, "Ruri Dragon (Oneshot)", ["Masaoki Shindo"], description=SUMMARY)])
    assert [match.title_id for match in ranked] == [2, 1]


def test_a_release_with_no_counterpart_is_never_pushed_below_a_rival():
    # The row wearing a bracket may simply be the only one the catalogue has,
    # and the bracket says nothing at all until a plain row exists to say it
    # against.
    ranked = rank_matches(
        card("Pulse", ["Ratana Satis"], description=SUMMARY),
        [local(1, "Pulse (Ratana Satis)", ["Ratana Satis"], description=SUMMARY),
         local(2, "Pulse Beat", ["Somebody Else"], description="A different story.")])
    assert [match.title_id for match in ranked] == [1, 2]
    assert all("edition" not in match.signals for match in ranked)


def test_a_bracket_the_catalogue_does_not_answer_is_not_read_as_a_release():
    # "(Volume)" on a card is as likely to be an author or a shelf label as a
    # release, and nothing in the catalogue says it back, so it decides nothing.
    ranked = rank_matches(
        card("The Villainess Turns the Hourglass (Volume)", ["Antstudio"],
             description=SUMMARY),
        [local(1, "The Villainess Turns the Hourglass", ["Antstudio"], description=SUMMARY),
         local(2, "The Villainess Turns the Hourglass (Book Version)", ["Antstudio"],
               description=SUMMARY)])
    assert all("edition" not in match.signals for match in ranked)


def test_two_different_releases_are_not_told_apart_by_guesswork():
    # Neither is the plain row, so the source naming the work plainly has said
    # nothing about which of the two it meant.
    ranked = rank_matches(
        card("Hero", ["Oda"], description=SUMMARY),
        [local(1, "Hero (Magazine)", ["Oda"], description=SUMMARY),
         local(2, "Hero (Book Version)", ["Oda"], description=SUMMARY)])
    assert all("edition" not in match.signals for match in ranked)


def test_a_source_naming_the_colouring_means_the_colouring():
    ranked = rank_matches(
        card("Toriko (Official Colored)", ["Shimabukuro Mitsutoshi"], description=SUMMARY),
        [local(1, "Toriko", ["Shimabukuro Mitsutoshi"], description=SUMMARY),
         local(2, "Toriko (Official Colored)", ["Shimabukuro Mitsutoshi"], description=SUMMARY)])
    assert confident_leader(ranked) == 2


def test_an_edition_neither_side_mentions_is_not_reported():
    # An administrator reading a card is told about editions only when one of
    # the two raised the question.
    ranked = rank_matches(card("Kusuriya"), [local(1, "Kusuriya"), local(2, "Kusuriya")])
    assert "edition" not in ranked[0].signals


def test_two_colourings_of_one_work_are_named_as_one_work():
    # What the summary rule cannot reach: the two agree so completely that
    # agreement stops being evidence. The catalogue's own title settles it.
    plain = local(1, "Made in Abyss", ["Tsukushi Akihito"], description="Riko descends.")
    colour = local(2, "Made In Abyss (Fan Colored)", ["Tsukushi Akihito"],
                   description="A girl goes down into the Abyss to find her mother.")
    assert same_work(plain, colour) is not None


def test_a_reprint_that_is_a_different_work_is_not_offered_as_a_copy():
    # An anthology reprinting a work, and the novel a manga was drawn from,
    # share a name and an author and are still two works.
    work = local(1, "Kusuriya no Hitorigoto", ["Hyuuga Natsu"], description="One thing.")
    for other in (local(2, "Kusuriya no Hitorigoto (Anthology)", ["Hyuuga Natsu"],
                        description="Another thing entirely."),
                  local(3, "Kusuriya no Hitorigoto (Light Novel)", ["Hyuuga Natsu"],
                        description="Another thing entirely.")):
        assert same_work(work, other) is None
        assert same_work(other, work) is None


def test_a_colouring_of_someone_elses_work_is_not_a_copy_of_this_one():
    plain = local(1, "Made in Abyss", ["Tsukushi Akihito"], description="Riko descends.")
    other = local(2, "Made In Abyss (Fan Colored)", ["Somebody Else"], description="Riko descends.")
    assert same_work(plain, other) is None


def test_a_summary_the_sites_wrote_differently_is_not_held_against_the_title():
    # A quarter of genuinely identical works describe themselves differently.
    ranked = rank_matches(
        card("Silverwing Chronicle", ["YOU Ling"], description="Two friends open a bakery."),
        [local(1, "Silverwing Chronicle", ["Ling You"], description=SUMMARY),
         local(2, "Silverwing Chronicle")])
    assert ranked[0].title_id == 1 and ranked[0].signals["description"] == "differ"
    assert ranked[0].score >= NAME_EXACT + AUTHOR_AGREE


def test_genres_and_status_can_break_a_tie_but_not_make_a_decision():
    ranked = rank_matches(
        card("Silverwing Chronicle", genres=["Drama", "Romance"], status="ongoing"),
        [local(1, "Silverwing Chronicle"),
         local(2, "Silverwing Chronicle", genres=["drama", "romance"], status="ongoing")])
    assert [match.title_id for match in ranked] == [2, 1]
    assert confident_leader(ranked) is None


def test_a_lone_candidate_is_taken_whatever_it_scores():
    assert confident_leader(rank_matches(card("Hero"), [local(9, "Hero")])) == 9
    assert confident_leader([]) is None


def test_a_second_candidate_that_is_almost_as_good_keeps_the_case_open():
    both = [local(1, "Silverwing Chronicle", ["Ling You"]),
            local(2, "Silverwing Chronicle", ["Ling You"])]
    ranked = rank_matches(card("Silverwing Chronicle", ["YOU Ling"]), both)
    assert ranked[0].score >= AUTO_ACCEPT_SCORE
    assert confident_leader(ranked) is None


def test_two_sites_spelling_one_work_differently_land_in_the_same_group():
    assert (group_key_for({"title": "Kusuriya no Hitorigoto"}, None)
            == group_key_for({"title": "Kusuriya No Hitorigoto!"}, None)
            == group_key_for(None, "kusuriya-no-hitorigoto"))


def test_a_card_with_no_name_at_all_is_grouped_with_nothing():
    assert group_key_for({"title": ""}, "") is None
    assert group_key_for(None, None) is None


def test_a_text_is_read_as_the_alphabet_most_of_it_is_written_in():
    assert dominant_script("Yasuo Takagi") == "latin"
    assert dominant_script("Такаги Ясуо") == "cyrillic"
    # A stray latin word in a Russian summary does not make it a latin one.
    assert dominant_script("Герой по имени Ling") == "cyrillic"
    assert dominant_script("薬屋のひとりごと") == "cjk"
    assert dominant_script("2017 -- ???") is None and dominant_script(None) is None


def test_two_alphabets_are_not_compared_at_all():
    # A Russian summary and an English one share no trigrams whatever they say,
    # and one person spelled two ways is still one person.
    assert comparable_text("Yasuo Takagi", "Такаги Ясуо") is False
    assert comparable_text("Yasuo Takagi", "Ling You") is True
    # Nothing said on one side is nothing to compare either way.
    assert comparable_text(None, "Ling You") is False


def test_a_russian_card_does_not_contradict_an_english_title():
    ranked = rank_matches(
        card("Nevermore", ["Такаги Ясуо"],
             description="Герой по имени Линг возвращается."),
        [local(1, "Nevermore", ["Yasuo Takagi"], description=SUMMARY),
         local(2, "Nevermore", ["Ling You"], description=SUMMARY)])
    # The source says nothing this catalogue can read, so it says nothing.
    assert all(match.signals["authors"] == "unknown" for match in ranked)
    assert all(match.signals["description"] == "unknown" for match in ranked)
    # Nothing is held against either candidate, so the pair stays a question.
    assert all(match.score == NAME_EXACT for match in ranked)


def test_one_person_spelled_two_ways_is_not_a_disagreement():
    # The bracket and the alphabet are both stripped out of the comparison, so
    # what is left either names the same person or does not.
    ranked = rank_matches(
        card("Silverwing Chronicle", ["YOU Ling [Add]"], description="Two friends open a bakery."),
        [local(1, "Silverwing Chronicle", ["Ling You (凌悠)"], description=SUMMARY),
         local(2, "Silverwing Chronicle", ["Jun Watanabe"], description=SUMMARY)])
    assert ranked[0].title_id == 1 and ranked[0].signals["authors"] == "match"
    assert ranked[1].signals["authors"] == "differ"
