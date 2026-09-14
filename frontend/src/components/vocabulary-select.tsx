"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, Minus, Plus, Search, X } from "lucide-react";
import type { VocabularyEntry } from "@/types/types";
import { localize, useUiLocale, type UiLocale } from "@/stores/ui-locale";

// A native <select> cannot multi-select usably, and there are ninety-one
// options behind each of these two controls. What replaces it is a chip tray
// over a disclosure: the tray says what is currently asked for and is where a
// label is removed, the disclosure is where one is added.
//
// The list opens in the flow of the form rather than as a floating popover.
// The desktop rail is `overflow-y-auto`, so an absolutely positioned panel
// would be clipped by its own sidebar the moment it grew past the bottom
// edge -- an inline panel is the same interaction with none of that.
const PROMOTED = 12;
const CHIP_LIMIT = 6;
const rowClass =
  "flex h-9 w-full items-center gap-2 px-3 text-left text-sm transition-colors hover:bg-[#d2c3a8]/8 focus-visible:outline-none focus-visible:bg-[#d2c3a8]/10";

export function displayName(entry: VocabularyEntry, locale: UiLocale) {
  return locale === "en" ? entry.name_en || entry.name : entry.name_ru || entry.name;
}

/**
 * The count is an order of magnitude, not a figure to read.
 *
 * "Романтика 36991" beside a checkbox in a narrow dark rail is seven digits of
 * noise answering a question nobody asked precisely: the reader wants to know
 * whether a tag is broad or nearly empty before spending a pick on it.
 */
function roundCount(value: number, locale: UiLocale) {
  if (value < 1000) return String(value);
  const thousands = value / 1000;
  const shown = thousands < 10 ? thousands.toFixed(1).replace(/\.0$/, "") : String(Math.round(thousands));
  return locale === "en" ? `${shown}k` : `${shown} тыс.`;
}

// Type-ahead crosses the language line on purpose: the vocabulary is half
// Russian and half English, the reader's keyboard is not, and "gore" should
// find the row whichever label the interface is currently showing.
function matches(entry: VocabularyEntry, query: string) {
  const needle = query.trim().toLowerCase();
  if (!needle) return true;
  return [entry.name_ru, entry.name_en, entry.name, entry.slug].some((value) =>
    (value || "").toLowerCase().includes(needle),
  );
}

interface VocabularySelectProps {
  entries: VocabularyEntry[];
  selected: string[];
  excluded: string[];
  onChange: (selected: string[], excluded: string[]) => void;
  /** What the trigger says while nothing is picked. */
  placeholder: string;
  /** Names the disclosure for a screen reader: "Жанр", "Теги". */
  label: string;
}

export function VocabularySelect({
  entries,
  selected,
  excluded,
  onChange,
  placeholder,
  label,
}: VocabularySelectProps) {
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const container = useRef<HTMLDivElement | null>(null);
  const search = useRef<HTMLInputElement | null>(null);

  const bySlug = useMemo(() => new Map(entries.map((entry) => [entry.slug, entry])), [entries]);
  const sorted = useMemo(
    () =>
      [...entries].sort((a, b) =>
        displayName(a, locale).localeCompare(displayName(b, locale), locale),
      ),
    [entries, locale],
  );
  const promoted = useMemo(
    () => [...entries].sort((a, b) => b.count - a.count).slice(0, PROMOTED),
    [entries],
  );
  const found = useMemo(() => sorted.filter((entry) => matches(entry, query)), [sorted, query]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      if (!container.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  useEffect(() => {
    if (open) search.current?.focus();
    else setQuery("");
  }, [open]);

  const toggleInclude = (slug: string) =>
    onChange(
      selected.includes(slug) ? selected.filter((item) => item !== slug) : [...selected, slug],
      excluded.filter((item) => item !== slug),
    );
  const toggleExclude = (slug: string) =>
    onChange(
      selected.filter((item) => item !== slug),
      excluded.includes(slug) ? excluded.filter((item) => item !== slug) : [...excluded, slug],
    );
  const drop = (slug: string) =>
    onChange(selected.filter((item) => item !== slug), excluded.filter((item) => item !== slug));

  const chips = [
    ...selected.map((slug) => ({ slug, negative: false })),
    ...excluded.map((slug) => ({ slug, negative: true })),
  ];
  const shown = chips.slice(0, CHIP_LIMIT);
  const hidden = chips.length - shown.length;

  const row = (entry: VocabularyEntry) => {
    const included = selected.includes(entry.slug);
    const isExcluded = excluded.includes(entry.slug);
    return (
      <li key={entry.id} className="flex items-center">
        <button
          type="button"
          className={`${rowClass} min-w-0 flex-1 ${included ? "text-[#f0e6d4]" : isExcluded ? "text-[#8b8278] line-through" : "text-[#cfc5b5]"}`}
          aria-pressed={included}
          onClick={() => toggleInclude(entry.slug)}
        >
          <span
            aria-hidden="true"
            className={`flex h-4 w-4 flex-none items-center justify-center border text-[10px] ${
              included
                ? "border-[#a83a37] bg-[#a33734] text-[#fff8eb]"
                : isExcluded
                  ? "border-dashed border-[#6f6960] text-[#9a8f84]"
                  : "border-[#d2c3a8]/30"
            }`}
          >
            {included ? "✓" : isExcluded ? "–" : ""}
          </span>
          <span className="min-w-0 flex-1 truncate">{displayName(entry, locale)}</span>
          <span className="flex-none tabular-nums text-xs text-[#8f877b]">
            {roundCount(entry.count, locale)}
          </span>
        </button>
        <button
          type="button"
          className={`flex h-9 w-8 flex-none items-center justify-center transition-colors hover:bg-[#d2c3a8]/8 focus-visible:outline-none focus-visible:bg-[#d2c3a8]/10 ${isExcluded ? "text-[#9a8f84]" : "text-[#6f6960] hover:text-[#9a8f84]"}`}
          aria-pressed={isExcluded}
          aria-label={`${l("Исключить", "Exclude")} ${displayName(entry, locale)}`}
          title={l("Исключить", "Exclude")}
          onClick={() => toggleExclude(entry.slug)}
        >
          {isExcluded ? <Plus className="h-3.5 w-3.5" aria-hidden="true" /> : <Minus className="h-3.5 w-3.5" aria-hidden="true" />}
        </button>
      </li>
    );
  };

  return (
    <div className="space-y-2" ref={container}>
      {chips.length > 0 && (
        <ul className="flex flex-wrap gap-1.5">
          {shown.map(({ slug, negative }) => {
            const entry = bySlug.get(slug);
            return (
              <li key={`${negative ? "-" : "+"}${slug}`}>
                <button
                  type="button"
                  onClick={() => drop(slug)}
                  // Excluded chips are never red: red is this palette's "on,
                  // chosen" and an excluded tag is the opposite of chosen.
                  className={`flex h-7 max-w-full items-center gap-1.5 px-2 text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#a83a37]/35 ${
                    negative
                      ? "border border-dashed border-[#6f6960] text-[#9a8f84] line-through hover:border-[#8c847a]"
                      : "border border-[#a83a37]/55 bg-[#a33734]/15 text-[#ecdfcb] hover:bg-[#a33734]/25"
                  }`}
                >
                  <span className="truncate">{entry ? displayName(entry, locale) : slug}</span>
                  <X className="h-3 w-3 flex-none no-underline" aria-hidden="true" />
                  <span className="sr-only">{l("Убрать", "Remove")}</span>
                </button>
              </li>
            );
          })}
          {hidden > 0 && (
            <li>
              <button
                type="button"
                onClick={() => setOpen(true)}
                className="flex h-7 items-center px-2 text-xs text-[#9d9487] underline-offset-2 hover:text-[#cfc5b5] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#a83a37]/35"
              >
                {l(`+${hidden} ещё`, `+${hidden} more`)}
              </button>
            </li>
          )}
        </ul>
      )}

      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        className="flex h-11 w-full items-center justify-between border border-[#d2c3a8]/25 bg-[#151715] px-3 text-left text-sm text-[#ddd4c5] transition-colors hover:border-[#d2c3a8]/40 focus-visible:border-[#a83a37] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#a83a37]/35"
      >
        <span className={chips.length ? "text-[#ddd4c5]" : "text-[#9d9487]"}>
          {chips.length ? l(`Выбрано: ${chips.length}`, `${chips.length} selected`) : placeholder}
        </span>
        <ChevronDown
          className={`h-4 w-4 flex-none text-[#9d9487] transition-transform ${open ? "rotate-180" : ""}`}
          aria-hidden="true"
        />
      </button>

      {open && (
        <div className="border border-[#d2c3a8]/25 bg-[#131513]">
          <div className="relative border-b border-[#d2c3a8]/15">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#9d9487]" aria-hidden="true" />
            <input
              ref={search}
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              aria-label={`${l("Поиск", "Search")}: ${label}`}
              placeholder={l("Начните вводить…", "Start typing…")}
              className="h-10 w-full bg-transparent pl-9 pr-3 text-sm text-[#ddd4c5] outline-none placeholder:text-[#9d9487]"
            />
          </div>
          <div className="max-h-[50vh] overflow-y-auto lg:max-h-[280px]">
            {found.length === 0 ? (
              <p className="px-3 py-4 text-sm text-[#9d9487]">{l("Ничего не найдено", "Nothing found")}</p>
            ) : query.trim() ? (
              <ul>{found.map(row)}</ul>
            ) : (
              <>
                <p className="px-3 pb-1 pt-3 text-xs uppercase tracking-[0.08em] text-[#8f877b]">
                  {l("Часто выбирают", "Commonly picked")}
                </p>
                <ul>{promoted.map(row)}</ul>
                <p className="border-t border-[#d2c3a8]/10 px-3 pb-1 pt-3 text-xs uppercase tracking-[0.08em] text-[#8f877b]">
                  {l("Все", "All")}
                </p>
                <ul>{sorted.map(row)}</ul>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
