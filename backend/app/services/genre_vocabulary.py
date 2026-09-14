# -*- coding: utf-8 -*-
"""The catalogue's closed genre and tag vocabulary.

Importers speak different languages and spell the same label several ways, and
the slug function used to mint a fresh row for every spelling -- which is how
one vocabulary grew to a hundred and ninety-four rows, half of them Cyrillic
duplicates and typos of the other half. The list below is the whole vocabulary;
``MERGE`` records every spelling that has ever meant one of its entries, so a
scraper sending "сверъестественное" lands on Сверхъестественное instead of
founding a new genre.
"""

# kind is "genre" for the 26 the site itself seeded and "tag" for everything
# the importers brought in. Keeping the split exactly at the seed list is what
# lets the Genre control stay short enough to read.
CANON = {
    # -- genres ------------------------------------------------------------
    "action":          ("genre", u"Экшен",                u"Action"),
    "adventure":       ("genre", u"Приключения",          u"Adventure"),
    "comedy":          ("genre", u"Комедия",              u"Comedy"),
    "drama":           ("genre", u"Драма",                u"Drama"),
    "fantasy":         ("genre", u"Фэнтези",              u"Fantasy"),
    "horror":          ("genre", u"Ужасы",                u"Horror"),
    "romance":         ("genre", u"Романтика",            u"Romance"),
    "sci-fi":          ("genre", u"Фантастика",           u"Sci-Fi"),
    "slice-of-life":   ("genre", u"Повседневность",       u"Slice of Life"),
    "sports":          ("genre", u"Спорт",                u"Sports"),
    "thriller":        ("genre", u"Триллер",              u"Thriller"),
    "mystery":         ("genre", u"Детектив",             u"Mystery"),
    "psychological":   ("genre", u"Психология",           u"Psychological"),
    "supernatural":    ("genre", u"Сверхъестественное",   u"Supernatural"),
    "historical":      ("genre", u"История",              u"Historical"),
    "martial-arts":    ("genre", u"Боевые искусства",     u"Martial Arts"),
    "school-life":     ("genre", u"Школьная жизнь",       u"School Life"),
    "isekai":          ("genre", u"Исекай",               u"Isekai"),
    "reincarnation":   ("genre", u"Реинкарнация",         u"Reincarnation"),
    "magic":           ("genre", u"Магия",                u"Magic"),
    "game":            ("genre", u"Игра",                 u"Game"),
    "harem":           ("genre", u"Гарем",                u"Harem"),
    "shounen":         ("genre", u"Сёнэн",                u"Shounen"),
    "shoujo":          ("genre", u"Сёдзё",                u"Shoujo"),
    "seinen":          ("genre", u"Сэйнэн",               u"Seinen"),
    "josei":           ("genre", u"Дзёсэй",               u"Josei"),
    # -- tags --------------------------------------------------------------
    "award-winning":     ("tag", u"Отмеченное наградами",   u"Award Winning"),
    "long-strip":        ("tag", u"Вертикальная лента",     u"Long Strip"),
    "web-comic":         ("tag", u"Веб-комикс",             u"Web Comic"),
    "full-color":        ("tag", u"Полноцветная",           u"Full Color"),
    "monsters":          ("tag", u"Монстры",                u"Monsters"),
    "ninja":             ("tag", u"Ниндзя",                 u"Ninja"),
    "gore":              ("tag", u"Жестокость",             u"Gore"),
    "demons":            ("tag", u"Демоны",                 u"Demons"),
    "sexual-violence":   ("tag", u"Сексуальное насилие",    u"Sexual Violence"),
    "vampires":          ("tag", u"Вампиры",                u"Vampires"),
    "tragedy":           ("tag", u"Трагедия",               u"Tragedy"),
    "adaptation":        ("tag", u"Адаптация",              u"Adaptation"),
    "medical":           ("tag", u"Медицина",               u"Medical"),
    "boys-love":         ("tag", u"Boys' Love",             u"Boys' Love"),
    "crossdressing":     ("tag", u"Переодевание",           u"Crossdressing"),
    "oneshot":           ("tag", u"Ваншот",                 u"Oneshot"),
    "mecha":             ("tag", u"Меха",                   u"Mecha"),
    "anthology":         ("tag", u"Антология",              u"Anthology"),
    "survival":          ("tag", u"Выживание",              u"Survival"),
    "ghosts":            ("tag", u"Призраки",               u"Ghosts"),
    "animals":           ("tag", u"Животные",               u"Animals"),
    "zombies":           ("tag", u"Зомби",                  u"Zombies"),
    "4-koma":            ("tag", u"Ёнкома",                 u"4-Koma"),
    "military":          ("tag", u"Военное",                u"Military"),
    "office-workers":    ("tag", u"Офисные работники",      u"Office Workers"),
    "philosophical":     ("tag", u"Философия",              u"Philosophical"),
    "crime":             ("tag", u"Криминал",               u"Crime"),
    "police":            ("tag", u"Полиция",                u"Police"),
    "cooking":           ("tag", u"Кулинария",              u"Cooking"),
    "incest":            ("tag", u"Инцест",                 u"Incest"),
    "mafia":             ("tag", u"Мафия",                  u"Mafia"),
    "delinquents":       ("tag", u"Хулиганы",               u"Delinquents"),
    "samurai":           ("tag", u"Самураи",                u"Samurai"),
    "aliens":            ("tag", u"Инопланетяне",           u"Aliens"),
    "virtual-reality":   ("tag", u"Виртуальная реальность", u"Virtual Reality"),
    "video-games":       ("tag", u"Видеоигры",              u"Video Games"),
    "genderswap":        ("tag", u"Смена пола",             u"Genderswap"),
    "traditional-games": ("tag", u"Настольные игры",        u"Traditional Games"),
    "post-apocalyptic":  ("tag", u"Постапокалипсис",        u"Post-Apocalyptic"),
    "girls-love":        ("tag", u"Girls' Love",            u"Girls' Love"),
    "doujinshi":         ("tag", u"Додзинси",               u"Doujinshi"),
    "music":             ("tag", u"Музыка",                 u"Music"),
    "mahjong":           ("tag", u"Маджонг",                u"Mahjong"),
    "reverse-harem":     ("tag", u"Обратный гарем",         u"Reverse Harem"),
    "loli":              ("tag", u"Лоли",                   u"Loli"),
    "monster-girls":     ("tag", u"Девушки-монстры",        u"Monster Girls"),
    "magical-girls":     ("tag", u"Махо-сёдзё",             u"Magical Girls"),
    "gyaru":             ("tag", u"Гяру",                   u"Gyaru"),
    "time-travel":       ("tag", u"Путешествия во времени", u"Time Travel"),
    "wuxia":             ("tag", u"Уся",                    u"Wuxia"),
    "official-colored":  ("tag", u"Официальный цвет",       u"Official Colored"),
    "superhero":         ("tag", u"Супергерои",             u"Superhero"),
    "self-published":    ("tag", u"Самиздат",               u"Self-Published"),
    "shota":             ("tag", u"Шота",                   u"Shota"),
    "villainess":        ("tag", u"Злодейка",               u"Villainess"),
    "fan-colored":       ("tag", u"Фанатский цвет",         u"Fan Colored"),
    "ecchi":             ("tag", u"Этти",                   u"Ecchi"),
    "manhua":            ("tag", u"Маньхуа",                u"Manhua"),
    "manhwa":            ("tag", u"Манхва",                 u"Manhwa"),
    "webtoon":           ("tag", u"Вебтун",                 u"Webtoon"),
    "overpowered-mc":    ("tag", u"Сильный протагонист",    u"Overpowered MC"),
    "mature":            ("tag", u"Для взрослых",           u"Mature"),
    "smut":              ("tag", u"Откровенное",            u"Smut"),
    "erotica":           ("tag", u"Эротика",                u"Erotica"),
    "super-power":       ("tag", u"Суперсилы",              u"Super power"),
}

# Junk slug -> the canonical slug(s) that replace it. A list means the row
# jammed several labels into one string and every title wearing it gets all of
# them. The value side is checked against CANON, so a typo here is caught.
MERGE = {
    # English rows that are the same tag spelled twice
    u"vampire":         ["vampires"],
    u"one-shot":        ["oneshot"],
    u"webtoons":        ["webtoon"],
    u"lolicon":         ["loli"],
    u"shotacon":        ["shota"],
    u"gender-bender":   ["genderswap"],
    u"adult":           ["mature"],
    u"suspense":        ["thriller"],
    u"youkai":          ["supernatural"],
    # The Yuri / Shoujo Ai / Yaoi / Shounen Ai split. Three scrapers disagreed
    # about which name the same book wears, so the split no longer carries the
    # explicit-versus-romantic meaning it is supposed to. MangaDex collapsed it
    # for the same reason; we follow.
    u"yuri":            ["girls-love"],
    u"shoujo-ai":       ["girls-love"],
    u"yaoi":            ["boys-love"],
    u"shounen-ai":      ["boys-love"],
    u"boys'-love":      ["boys-love"],
    u"girls'-love":     ["girls-love"],
    # Cyrillic rows the slug function minted instead of matching
    u"боевик":                 ["action"],
    u"экшн":                   ["action"],
    u"экшен":                  ["action"],
    u"экщн":                   ["action"],
    u"драма":                  ["drama"],
    u"лрама":                  ["drama"],
    u"комедия":                ["comedy"],
    u"приключения":            ["adventure"],
    u"приключение":            ["adventure"],
    u"романтика":              ["romance"],
    u"роматика":               ["romance"],
    u"романика":               ["romance"],
    u"роматинка":              ["romance"],
    u"фэнтези":                ["fantasy"],
    u"фентези":                ["fantasy"],
    u"фэнтази":                ["fantasy"],
    u"фэнетези":               ["fantasy"],
    u"героическое-фэнтези":    ["fantasy"],
    u"фантастика":             ["sci-fi"],
    u"научная-фантастика":     ["sci-fi"],
    u"научна-фантастика":      ["sci-fi"],
    u"космос":                 ["sci-fi"],
    u"киберпанк":              ["sci-fi"],
    u"повседневность":         ["slice-of-life"],
    u"повседневная-жизнь":     ["slice-of-life"],
    u"школьная-жизнь":         ["school-life"],
    u"школьняа-жизнь":         ["school-life"],
    u"школа":                  ["school-life"],
    u"сёнэн":                  ["shounen"],
    u"сёнен":                  ["shounen"],
    u"сенен":                  ["shounen"],
    u"сенэн":                  ["shounen"],
    u"сенён":                  ["shounen"],
    u"сёэнэн":                 ["shounen"],
    u"сёдзё":                  ["shoujo"],
    u"сёдзе":                  ["shoujo"],
    u"седзе":                  ["shoujo"],
    u"сэйнэн":                 ["seinen"],
    u"сэйнен":                 ["seinen"],
    u"сейнен":                 ["seinen"],
    u"сейнэн":                 ["seinen"],
    u"сэйэн":                  ["seinen"],
    u"дзёсэй":                 ["josei"],
    u"дзёсей":                 ["josei"],
    u"дзесэй":                 ["josei"],
    u"история":                ["historical"],
    u"истоирия":               ["historical"],
    u"исторический":           ["historical"],
    u"боевые-искусства":       ["martial-arts"],
    u"самурайский-боевик":     ["samurai"],
    u"психология":             ["psychological"],
    u"спихология":             ["psychological"],
    u"спорт":                  ["sports"],
    u"спрорт":                 ["sports"],
    u"триллер":                ["thriller"],
    u"ужасы":                  ["horror"],
    u"детектив":               ["mystery"],
    u"гарем":                  ["harem"],
    u"игра":                   ["game"],
    u"музыка":                 ["music"],
    u"меха":                   ["mecha"],
    u"сборник":                ["anthology"],
    u"додзинси":               ["doujinshi"],
    u"вампиры":                ["vampires"],
    u"трагедия":               ["tragedy"],
    u"постапокалиптика":       ["post-apocalyptic"],
    u"военное":                ["military"],
    u"веб":                    ["web-comic"],
    u"гендерная-интрига":      ["genderswap"],
    u"ваншот":                 ["oneshot"],
    u"эротика":                ["erotica"],
    u"непристойности":         ["smut"],
    u"эччи":                   ["ecchi"],
    u"этти":                   ["ecchi"],
    u"для-взрослых":           ["mature"],
    u"зрелое":                 ["mature"],
    u"зрелое-(mature)":        ["mature"],
    u"супер-сила":             ["super-power"],
    u"юри":                    ["girls-love"],
    u"сёдзё-ай":               ["girls-love"],
    u"сёдзе-ай":               ["girls-love"],
    # "Мистика" on RU sites means the occult, not the whodunnit that
    # "Детектив" already covers, so it lands on Сверхъестественное.
    u"мистика":                ["supernatural"],
    u"сверхъестественное":     ["supernatural"],
    u"сверхестественное":      ["supernatural"],
    u"сверъестественное":      ["supernatural"],
    u"сверхъественное":        ["supernatural"],
    u"сверхъествественное":    ["supernatural"],
    u"сверхъестествнное":      ["supernatural"],
    # Rows where the importer wrote a whole genre line into one cell
    u"action-drama-romance":   ["action", "drama", "romance"],
    u"комедия-сёнэн":          ["comedy", "shounen"],
}


def alias_key(value: str) -> str:
    """Fold a label to the form it is looked up by.

    Case, punctuation and runs of whitespace all carry no meaning here:
    "Boys' Love", "boys-love" and "BOYS  LOVE" are one label spelled three ways.
    """
    folded = value
    for char in "-/_":
        folded = folded.replace(char, " ")
    # The apostrophe travels in three shapes and is dropped in a fourth, so it
    # cannot tell two labels apart: "Boys' Love" and "Boys Love" are one tag.
    for char in "'‘’":
        folded = folded.replace(char, "")
    return " ".join(folded.lower().split())


def iter_aliases():
    """Yield ``(alias key, canonical slug)`` for every spelling we accept."""
    for slug, (_kind, name_ru, name_en) in CANON.items():
        for spelling in (slug, name_ru, name_en):
            yield alias_key(spelling), slug
    for spelling, targets in MERGE.items():
        # A row that jammed several labels into one string has no single
        # canonical home, so it cannot serve as an alias -- the merge splits it
        # instead, and a scraper sending it again gets nothing.
        if len(targets) == 1:
            yield alias_key(spelling), targets[0]


def _check() -> None:
    for slug, targets in MERGE.items():
        assert slug not in CANON, ("merge source is canonical", slug)
        for target in targets:
            assert target in CANON, ("merge target is not canonical", slug, target)
    names = [name_ru for _kind, name_ru, _en in CANON.values()]
    assert len(set(names)) == len(names), "two canonical rows share a Russian name"
    seen: dict[str, str] = {}
    for key, slug in iter_aliases():
        assert seen.setdefault(key, slug) == slug, ("one alias, two genres", key, slug, seen[key])


_check()
