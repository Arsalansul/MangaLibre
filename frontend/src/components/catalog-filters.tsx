"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { FormEvent, useEffect, useId, useMemo, useRef, useState, useTransition } from "react";
import { ChevronDown, SlidersHorizontal, X } from "lucide-react";
import { CHAPTER_LANGUAGE_LABELS } from "@/lib/chapter-language";
import { fetchCatalogTotal } from "@/lib/api";
import { localize, useUiLocale } from "@/stores/ui-locale";
import { VocabularySelect } from "@/components/vocabulary-select";
import type { VocabularyEntry, VocabularyMatch } from "@/types/types";

export interface CatalogFilterValues {
  sort: string;
  order: string;
  type: string;
  status: string;
  chapter_language: string;
  genre: string[];
  tag: string[];
  exclude_genre: string[];
  exclude_tag: string[];
  match: VocabularyMatch;
  year: string;
  age: string;
  min_rating: string;
  min_rating_count: string;
  min_chapters: string;
}

interface CatalogFiltersProps {
  values: CatalogFilterValues;
  genres: VocabularyEntry[];
  mobileOnly?: boolean;
  desktopOnly?: boolean;
}

const fieldClass = "h-11 w-full appearance-none border border-[#d2c3a8]/25 bg-[#151715] px-3 pr-9 text-sm text-[#ddd4c5] outline-none transition-colors placeholder:text-[#9d9487] hover:border-[#d2c3a8]/40 focus-visible:border-[#a83a37] focus-visible:ring-2 focus-visible:ring-[#a83a37]/35";
const keys = ["sort", "order", "type", "status", "chapter_language", "title_language", "genre", "tag", "exclude_genre", "exclude_tag", "match", "year", "age", "min_rating", "min_rating_count", "min_chapters", "page"];
const EMPTY: CatalogFilterValues = {
  sort: "rating", order: "desc", type: "", status: "", chapter_language: "",
  genre: [], tag: [], exclude_genre: [], exclude_tag: [], match: "all",
  year: "", age: "safe", min_rating: "", min_rating_count: "", min_chapters: "",
};

// `toLocaleString()` groups differently on the server than in the browser, and
// this number is rendered in both.
function groupDigits(value: number) {
  return String(value).replace(/\B(?=(\d{3})+(?!\d))/g, " ");
}

/** How many controls the reader has actually moved. */
function activeCount(values: CatalogFilterValues) {
  return (
    values.genre.length + values.tag.length + values.exclude_genre.length + values.exclude_tag.length +
    [
      values.type,
      values.status,
      values.chapter_language,
      values.year,
      values.min_rating,
      values.sort === "rating" ? values.min_rating_count : "",
      values.min_chapters,
    ]
      .filter(Boolean).length +
    (values.age === "adult" ? 1 : 0)
  );
}

export function CatalogFilters({ values, genres, mobileOnly, desktopOnly }: CatalogFiltersProps) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [draft, setDraft] = useState(values);
  const [open, setOpen] = useState(false);
  const [preview, setPreview] = useState<number | null>(null);
  const [isPending, startTransition] = useTransition();
  const ratingCountId = useId();
  useEffect(() => setDraft(values), [values]);

  const genreOptions = useMemo(() => genres.filter((entry) => entry.kind === "genre"), [genres]);
  const tagOptions = useMemo(() => genres.filter((entry) => entry.kind !== "genre"), [genres]);
  const picked = draft.genre.length + draft.tag.length;

  const set = <K extends keyof CatalogFilterValues>(key: K, value: CatalogFilterValues[K]) =>
    setDraft((current) => ({ ...current, [key]: value }));

  // The reader picks labels one at a time and cannot tell an AND of four from
  // an AND of five until they apply it and find nothing. Answering on the
  // button turns that into something they can see before spending the click.
  const signature = JSON.stringify(draft);
  const request = useRef(0);
  useEffect(() => {
    const id = ++request.current;
    setPreview(null);
    const timer = window.setTimeout(() => {
      fetchCatalogTotal({
        type: draft.type || undefined,
        status: draft.status || undefined,
        year: draft.year ? Number(draft.year) : undefined,
        genre: draft.genre,
        tag: draft.tag,
        exclude_genre: draft.exclude_genre,
        exclude_tag: draft.exclude_tag,
        match: draft.match,
        age: draft.age === "adult" ? "adult" : "safe",
        min_rating: draft.min_rating ? Number(draft.min_rating) : undefined,
        min_rating_count: draft.sort === "rating" && draft.min_rating_count ? Number(draft.min_rating_count) : undefined,
        min_chapters: draft.min_chapters ? Number(draft.min_chapters) : undefined,
        chapter_language: draft.chapter_language || undefined,
      })
        .then((total) => { if (id === request.current) setPreview(total); })
        .catch(() => undefined);
    }, 350);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signature]);

  const navigate = (next: CatalogFilterValues) => {
    const params = new URLSearchParams(searchParams.toString());
    keys.forEach((key) => params.delete(key));
    const put = (key: string, value: string) => { if (value) params.set(key, value); };
    put("sort", next.sort); put("order", next.order); put("type", next.type);
    put("status", next.status); put("chapter_language", next.chapter_language);
    put("year", next.year); put("age", next.age); put("min_rating", next.min_rating);
    if (next.sort === "rating") put("min_rating_count", next.min_rating_count);
    put("min_chapters", next.min_chapters);
    (["genre", "tag", "exclude_genre", "exclude_tag"] as const).forEach((key) =>
      next[key].forEach((slug) => params.append(key, slug)),
    );
    // Omitted when it is the default: `match=all` in a shared link would say a
    // choice was made where none was.
    if (next.match === "any" && next.genre.length + next.tag.length > 1) params.set("match", "any");
    startTransition(() => router.push(`/catalog?${params.toString()}`));
  };
  const submit = (event: FormEvent) => { event.preventDefault(); navigate(draft); setOpen(false); };
  const clear = () => { setDraft(EMPTY); navigate(EMPTY); setOpen(false); };
  const active = activeCount(draft);

  const controls = (
    <form onSubmit={submit} className="space-y-5" aria-busy={isPending}>
      <FilterGroup title={l("Жанр", "Genre")}>
        <VocabularySelect
          entries={genreOptions}
          selected={draft.genre}
          excluded={draft.exclude_genre}
          onChange={(selected, excluded) => setDraft((current) => ({ ...current, genre: selected, exclude_genre: excluded }))}
          placeholder={l("Все жанры", "All genres")}
          label={l("Жанр", "Genre")}
        />
      </FilterGroup>
      <FilterGroup title={l("Теги", "Tags")}>
        <VocabularySelect
          entries={tagOptions}
          selected={draft.tag}
          excluded={draft.exclude_tag}
          onChange={(selected, excluded) => setDraft((current) => ({ ...current, tag: selected, exclude_tag: excluded }))}
          placeholder={l("Все теги", "All tags")}
          label={l("Теги", "Tags")}
        />
        {picked > 1 && (
          // Only above one pick: with a single label the two modes are the
          // same query, and a control that changes nothing teaches nothing.
          <div className="mt-3 grid grid-cols-2 border border-[#d2c3a8]/25" role="group" aria-label={l("Как учитывать выбранное", "How selected labels combine")}>
            {(["all", "any"] as const).map((mode) => (
              <button
                key={mode}
                type="button"
                aria-pressed={draft.match === mode}
                onClick={() => set("match", mode)}
                className={`h-9 text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#a83a37]/45 ${
                  draft.match === mode ? "bg-[#a33734]/20 text-[#efe3d0]" : "text-[#a49b8e] hover:bg-[#d2c3a8]/8"
                }`}
              >
                {mode === "all" ? l("Все выбранные", "All selected") : l("Любое из выбранных", "Any selected")}
              </button>
            ))}
          </div>
        )}
        {picked > 1 && draft.match === "any" && (
          <p className="mt-2 text-xs leading-5 text-[#9d9487]">
            {l("Сверху — тайтлы с наибольшим числом совпадений.", "Titles matching the most labels come first.")}
          </p>
        )}
      </FilterGroup>
      <FilterGroup title={l("Тип", "Type")}><Select value={draft.type} onChange={(value) => set("type", value)}><option value="">{l("Все типы", "All types")}</option><option value="manga">Manga</option><option value="manhwa">Manhwa</option><option value="manhua">Manhua</option></Select></FilterGroup>
      <FilterGroup title={l("Статус", "Status")}><Select value={draft.status} onChange={(value) => set("status", value)}><option value="">{l("Все статусы", "All statuses")}</option><option value="ongoing">{l("Продолжается", "Ongoing")}</option><option value="completed">{l("Завершена", "Completed")}</option><option value="hiatus">{l("Пауза", "Hiatus")}</option><option value="cancelled">{l("Отменена", "Cancelled")}</option></Select></FilterGroup>
      <FilterGroup title={l("Язык глав", "Chapter language")}><Select value={draft.chapter_language} onChange={(value) => set("chapter_language", value)}><option value="">{l("Любой язык глав", "Any chapter language")}</option>{Object.entries(CHAPTER_LANGUAGE_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</Select></FilterGroup>
      <FilterGroup title={l("Возрастной рейтинг", "Content rating")}><Select value={draft.age} onChange={(value) => set("age", value)}><option value="safe">{l("Без взрослого контента", "No adult content")}</option><option value="adult">18+</option></Select></FilterGroup>
      <FilterGroup title={l("Минимальный рейтинг", "Minimum rating")}><Select value={draft.min_rating} onChange={(value) => set("min_rating", value)}><option value="">{l("Любой", "Any")}</option>{[9,8,7,6].map((value) => <option key={value} value={value}>{l("От", "From")} {value}</option>)}</Select></FilterGroup>
      <FilterGroup title={l("Год выпуска", "Release year")}><input className={fieldClass} type="number" min="1900" max="2100" inputMode="numeric" placeholder={l("Например, 2024", "For example, 2024")} value={draft.year} onChange={(e) => set("year", e.target.value)} /></FilterGroup>
      <FilterGroup title={l("Количество глав", "Chapter count")}><Select value={draft.min_chapters} onChange={(value) => set("min_chapters", value)}><option value="">{l("Любое", "Any")}</option>{[1,10,50,100].map((value) => <option key={value} value={value}>{l("От", "From")} {value}</option>)}</Select></FilterGroup>
      <FilterGroup title={l("Сортировка", "Sort")}>
        <Select
          value={draft.sort}
          onChange={(value) => setDraft((current) => ({
            ...current,
            sort: value,
            min_rating_count: value === "rating" ? current.min_rating_count : "",
          }))}
        >
          <option value="rating">{l("По рейтингу", "By rating")}</option>
          <option value="created_at">{l("По дате добавления", "By date added")}</option>
          <option value="title">{l("По названию", "By title")}</option>
          <option value="year">{l("По году", "By year")}</option>
        </Select>
        <Select value={draft.order} onChange={(value) => set("order", value)}><option value="desc">{l("По убыванию", "Descending")}</option><option value="asc">{l("По возрастанию", "Ascending")}</option></Select>
        {draft.sort === "rating" && (
          <div className="space-y-2 pt-1">
            <label className="block text-xs font-medium text-[#aaa193]" htmlFor={ratingCountId}>
              {l("Минимальное количество оценок", "Minimum number of ratings")}
            </label>
            <input
              id={ratingCountId}
              className={`${fieldClass} pr-3 tabular-nums`}
              type="text"
              inputMode="numeric"
              pattern="[0-9]*"
              autoComplete="off"
              value={draft.min_rating_count}
              onChange={(event) => set("min_rating_count", event.target.value.replace(/\D/g, ""))}
              aria-describedby={`${ratingCountId}-hint`}
            />
            <p id={`${ratingCountId}-hint`} className="text-xs leading-5 text-[#8f887d]">
              {l("Показывать тайтлы с указанным числом оценок или больше.", "Show titles with at least this many ratings.")}
            </p>
          </div>
        )}
      </FilterGroup>
      <div className="grid grid-cols-2 gap-3 border-t border-[#d2c3a8]/15 pt-5">
        <button className="h-11 bg-[#a33734] px-3 text-sm font-medium tabular-nums text-[#fff8eb] transition-colors hover:bg-[#b94540] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#d78a80] disabled:cursor-wait disabled:opacity-60" type="submit" disabled={isPending}>
          {isPending
            ? l("Применяем…", "Applying…")
            : preview === null
              ? l("Применить", "Apply")
              : l(`Применить · ${groupDigits(preview)}`, `Apply · ${groupDigits(preview)}`)}
        </button>
        <button className="h-11 border border-[#a33734]/70 px-3 text-sm tabular-nums text-[#d9cebc] transition-colors hover:bg-[#a33734]/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#d78a80] disabled:opacity-60" type="button" disabled={isPending || active === 0} onClick={clear}>
          {active > 0 ? l(`Очистить (${active})`, `Clear (${active})`) : l("Очистить", "Clear")}
        </button>
      </div>
    </form>
  );
  if (mobileOnly) return <div className="border border-[#d2c3a8]/20 bg-[#131513]"><button type="button" className="flex min-h-12 w-full items-center justify-between px-4 text-left text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#a83a37]" aria-expanded={open} aria-controls="catalog-mobile-filters" onClick={() => setOpen((value) => !value)}><span className="flex items-center gap-2"><SlidersHorizontal className="h-4 w-4" aria-hidden="true" />{l("Фильтры каталога", "Catalog filters")}{active > 0 && <span className="tabular-nums text-[#a49b8e]">({active})</span>}</span>{open ? <X className="h-4 w-4" aria-hidden="true" /> : <ChevronDown className="h-4 w-4" aria-hidden="true" />}</button>{open && <div id="catalog-mobile-filters" className="border-t border-[#d2c3a8]/15 p-4">{controls}</div>}</div>;
  if (desktopOnly) return <aside className="sticky top-24 hidden max-h-[calc(100vh-7rem)] min-w-0 overflow-y-auto border-l border-[#d2c3a8]/20 pl-7 pr-2 lg:block xl:pl-8" aria-label={l("Фильтры каталога", "Catalog filters")}><h2 className="mb-6 font-serif text-2xl font-normal text-[#e7ddca]">{l("Фильтр", "Filter")}</h2>{controls}</aside>;
  return null;
}

function FilterGroup({ title, children }: { title: string; children: React.ReactNode }) { return <fieldset className="space-y-2"><legend className="mb-2 text-sm font-medium text-[#c4b9a7]">{title}</legend>{children}</fieldset>; }
function Select({ value, onChange, children }: { value: string; onChange: (value: string) => void; children: React.ReactNode }) { return <div className="relative"><select className={fieldClass} value={value} onChange={(e) => onChange(e.target.value)}>{children}</select><ChevronDown className="pointer-events-none absolute right-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#9d9487]" aria-hidden="true" /></div>; }
