"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { FormEvent, useEffect, useState, useTransition } from "react";
import { ChevronDown, SlidersHorizontal, X } from "lucide-react";
import { TITLE_LANGUAGE_LABELS, useTitleLanguage, type TitleLanguage } from "@/lib/title-language";
import { localize, useUiLocale } from "@/stores/ui-locale";

type GenreOption = { id: number; name: string; slug: string };
interface CatalogFiltersProps { values: Record<string, string>; genres: GenreOption[]; mobileOnly?: boolean; desktopOnly?: boolean }
const fieldClass = "h-11 w-full appearance-none border border-[#d2c3a8]/25 bg-[#151715] px-3 pr-9 text-sm text-[#ddd4c5] outline-none transition-colors placeholder:text-[#716b63] hover:border-[#d2c3a8]/40 focus-visible:border-[#a83a37] focus-visible:ring-2 focus-visible:ring-[#a83a37]/35";
const keys = ["sort", "order", "type", "status", "title_language", "genre", "tag", "year", "age", "min_rating", "min_chapters", "page"];

export function CatalogFilters({ values, genres, mobileOnly, desktopOnly }: CatalogFiltersProps) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { setLanguage } = useTitleLanguage();
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [draft, setDraft] = useState(values);
  const [open, setOpen] = useState(false);
  const [isPending, startTransition] = useTransition();
  useEffect(() => setDraft(values), [values]);
  const set = (key: string, value: string) => setDraft((current) => ({ ...current, [key]: value }));
  const navigate = (next: Record<string, string>) => {
    const params = new URLSearchParams(searchParams.toString());
    keys.forEach((key) => params.delete(key));
    Object.entries(next).forEach(([key, value]) => value && params.set(key, value));
    if (next.title_language) setLanguage(next.title_language as TitleLanguage);
    startTransition(() => router.push(`/catalog?${params.toString()}`));
  };
  const submit = (event: FormEvent) => { event.preventDefault(); navigate(draft); setOpen(false); };
  const clear = () => {
    const cleared = Object.fromEntries(Object.keys(values).map((key) => [key, key === "sort" ? "rating" : key === "order" ? "desc" : ""]));
    setDraft(cleared); navigate(cleared); setOpen(false);
  };
  const controls = (
    <form onSubmit={submit} className="space-y-5" aria-busy={isPending}>
      <FilterGroup title={l("Язык тайтлов", "Title language")}><Select value={draft.title_language} onChange={(value) => set("title_language", value)}><option value="">{l("Любой язык", "Any language")}</option>{Object.entries(TITLE_LANGUAGE_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</Select></FilterGroup>
      <FilterGroup title={l("Сортировка", "Sort")}><Select value={draft.sort} onChange={(value) => set("sort", value)}><option value="rating">{l("По рейтингу", "By rating")}</option><option value="created_at">{l("По дате добавления", "By date added")}</option><option value="title">{l("По названию", "By title")}</option><option value="year">{l("По году", "By year")}</option></Select><Select value={draft.order} onChange={(value) => set("order", value)}><option value="desc">{l("По убыванию", "Descending")}</option><option value="asc">{l("По возрастанию", "Ascending")}</option></Select></FilterGroup>
      <FilterGroup title={l("Жанр", "Genre")}><GenreSelect value={draft.genre} empty={l("Все жанры", "All genres")} genres={genres} onChange={(value) => set("genre", value)} /></FilterGroup>
      <FilterGroup title={l("Тип", "Type")}><Select value={draft.type} onChange={(value) => set("type", value)}><option value="">{l("Все типы", "All types")}</option><option value="manga">Manga</option><option value="manhwa">Manhwa</option><option value="manhua">Manhua</option></Select></FilterGroup>
      <FilterGroup title={l("Теги", "Tags")}><GenreSelect value={draft.tag} empty={l("Все теги", "All tags")} genres={genres} onChange={(value) => set("tag", value)} /></FilterGroup>
      <FilterGroup title={l("Статус", "Status")}><Select value={draft.status} onChange={(value) => set("status", value)}><option value="">{l("Все статусы", "All statuses")}</option><option value="ongoing">{l("Продолжается", "Ongoing")}</option><option value="completed">{l("Завершена", "Completed")}</option><option value="hiatus">{l("Пауза", "Hiatus")}</option><option value="cancelled">{l("Отменена", "Cancelled")}</option></Select></FilterGroup>
      <FilterGroup title={l("Возрастной рейтинг", "Content rating")}><Select value={draft.age} onChange={(value) => set("age", value)}><option value="">{l("Любой", "Any")}</option><option value="safe">{l("Без взрослого контента", "No adult content")}</option><option value="adult">18+</option></Select></FilterGroup>
      <FilterGroup title={l("Минимальный рейтинг", "Minimum rating")}><Select value={draft.min_rating} onChange={(value) => set("min_rating", value)}><option value="">{l("Любой", "Any")}</option>{[9,8,7,6].map((value) => <option key={value} value={value}>{l("От", "From")} {value}</option>)}</Select></FilterGroup>
      <FilterGroup title={l("Год выпуска", "Release year")}><input className={fieldClass} type="number" min="1900" max="2100" inputMode="numeric" placeholder={l("Например, 2024", "For example, 2024")} value={draft.year} onChange={(e) => set("year", e.target.value)} /></FilterGroup>
      <FilterGroup title={l("Количество глав", "Chapter count")}><Select value={draft.min_chapters} onChange={(value) => set("min_chapters", value)}><option value="">{l("Любое", "Any")}</option>{[1,10,50,100].map((value) => <option key={value} value={value}>{l("От", "From")} {value}</option>)}</Select></FilterGroup>
      <div className="grid grid-cols-2 gap-3 border-t border-[#d2c3a8]/15 pt-5"><button className="h-11 bg-[#a33734] px-3 text-sm font-medium text-[#fff8eb] transition-colors hover:bg-[#b94540] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#d78a80] disabled:cursor-wait disabled:opacity-60" type="submit" disabled={isPending}>{isPending ? l("Применяем…", "Applying…") : l("Применить", "Apply")}</button><button className="h-11 border border-[#a33734]/70 px-3 text-sm text-[#d9cebc] transition-colors hover:bg-[#a33734]/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#d78a80] disabled:opacity-60" type="button" disabled={isPending} onClick={clear}>{l("Очистить", "Clear")}</button></div>
    </form>
  );
  if (mobileOnly) return <div className="border border-[#d2c3a8]/20 bg-[#131513]"><button type="button" className="flex min-h-12 w-full items-center justify-between px-4 text-left text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#a83a37]" aria-expanded={open} aria-controls="catalog-mobile-filters" onClick={() => setOpen((value) => !value)}><span className="flex items-center gap-2"><SlidersHorizontal className="h-4 w-4" aria-hidden="true" />{l("Фильтры каталога", "Catalog filters")}</span>{open ? <X className="h-4 w-4" aria-hidden="true" /> : <ChevronDown className="h-4 w-4" aria-hidden="true" />}</button>{open && <div id="catalog-mobile-filters" className="border-t border-[#d2c3a8]/15 p-4">{controls}</div>}</div>;
  if (desktopOnly) return <aside className="sticky top-24 hidden max-h-[calc(100vh-7rem)] overflow-y-auto border-l border-[#d2c3a8]/20 pl-7 pr-1 lg:block" aria-label={l("Фильтры каталога", "Catalog filters")}><h2 className="mb-6 font-serif text-2xl font-normal text-[#e7ddca]">{l("Фильтр", "Filter")}</h2>{controls}</aside>;
  return null;
}

function FilterGroup({ title, children }: { title: string; children: React.ReactNode }) { return <fieldset className="space-y-2"><legend className="mb-2 text-sm font-medium text-[#c4b9a7]">{title}</legend>{children}</fieldset>; }
function Select({ value, onChange, children }: { value: string; onChange: (value: string) => void; children: React.ReactNode }) { return <div className="relative"><select className={fieldClass} value={value} onChange={(e) => onChange(e.target.value)}>{children}</select><ChevronDown className="pointer-events-none absolute right-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#9d9487]" aria-hidden="true" /></div>; }
function GenreSelect({ value, empty, genres, onChange }: { value: string; empty: string; genres: GenreOption[]; onChange: (value: string) => void }) { return <Select value={value} onChange={onChange}><option value="">{empty}</option>{genres.map((item) => <option key={item.id} value={item.slug}>{item.name}</option>)}</Select>; }
