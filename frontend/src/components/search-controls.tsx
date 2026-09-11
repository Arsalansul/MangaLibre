"use client";

import { useRouter } from "next/navigation";
import { FormEvent, useEffect, useState, useTransition } from "react";
import { SearchAutocomplete } from "@/components/search-autocomplete";
import { localize, useUiLocale } from "@/stores/ui-locale";

interface SearchControlsProps {
  initialQuery: string;
  initialType: string;
}

export function SearchControls({ initialQuery, initialType }: SearchControlsProps) {
  const router = useRouter();
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [query, setQuery] = useState(initialQuery);
  const [type, setType] = useState(initialType);
  const [isPending, startTransition] = useTransition();

  useEffect(() => setQuery(initialQuery), [initialQuery]);
  useEffect(() => setType(initialType), [initialType]);

  const navigate = (nextQuery: string, nextType: string) => {
    const params = new URLSearchParams();
    if (nextQuery) params.set("q", nextQuery);
    if (nextType) params.set("type", nextType);
    startTransition(() => router.push(`/search?${params.toString()}`));
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    navigate(query.trim(), type);
  };

  return (
    <form onSubmit={submit} className="mb-6 space-y-3" aria-busy={isPending}>
      <div className="flex gap-2">
        <SearchAutocomplete
          className="flex-1"
          inputClassName="input w-full py-2 pl-9 pr-3"
          placeholder={l("Введите название", "Enter a title")}
          value={query}
          onChange={setQuery}
          onSubmit={(value) => navigate(value, type)}
          onSelect={(title) => router.push(`/title/${title.id}`)}
          onAdvancedSearch={(value) => router.push(`/search?q=${encodeURIComponent(value)}&external=1`)}
        />
        <button className="btn btn-primary" type="submit" disabled={isPending || !query.trim()}>
          {isPending ? l("Ищем…", "Searching…") : l("Найти", "Search")}
        </button>
      </div>

      <div className="flex flex-wrap gap-2" aria-label={l("Тип произведения", "Title type")}>
        {[
          ["", l("Все типы", "All types")],
          ["manga", l("Манга", "Manga")],
          ["manhwa", l("Манхва", "Manhwa")],
          ["manhua", l("Маньхуа", "Manhua")],
        ].map(([value, label]) => (
          <button
            key={value}
            type="button"
            disabled={isPending}
            onClick={() => {
              setType(value);
              navigate(query.trim(), value);
            }}
            className={`btn text-sm ${type === value ? "btn-primary" : ""}`}
            aria-pressed={type === value}
          >
            {label}
          </button>
        ))}
      </div>

      {query.trim() ? <button
        type="button"
        className="text-sm font-medium text-[var(--link)] hover:underline"
        onClick={() => router.push(`/search?q=${encodeURIComponent(query.trim())}&external=1`)}
      >{l("Расширенный поиск по источникам", "Advanced search in sources")}</button> : null}
    </form>
  );
}
