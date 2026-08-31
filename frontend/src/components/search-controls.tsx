"use client";

import { useRouter } from "next/navigation";
import { FormEvent, useEffect, useState, useTransition } from "react";
import { SearchAutocomplete } from "@/components/search-autocomplete";

interface SearchControlsProps {
  initialQuery: string;
  initialType: string;
}

export function SearchControls({ initialQuery, initialType }: SearchControlsProps) {
  const router = useRouter();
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
          placeholder="Введите название"
          value={query}
          onChange={setQuery}
          onSubmit={(value) => navigate(value, type)}
          onSelect={(title) => router.push(`/title/${title.id}`)}
        />
        <button className="btn btn-primary" type="submit" disabled={isPending || !query.trim()}>
          {isPending ? "Ищем…" : "Найти"}
        </button>
      </div>

      <div className="flex flex-wrap gap-2" aria-label="Тип произведения">
        {[
          ["", "Все типы"],
          ["manga", "Манга"],
          ["manhwa", "Манхва"],
          ["manhua", "Маньхуа"],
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
    </form>
  );
}
