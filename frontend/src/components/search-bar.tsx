"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { Search } from "lucide-react";
import { localize, useUiLocale } from "@/stores/ui-locale";

export function SearchBar() {
  const router = useRouter();
  const locale = useUiLocale((state) => state.locale);
  const [query, setQuery] = useState("");

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (query.trim()) {
      router.push(`/search?q=${encodeURIComponent(query.trim())}`);
    }
  };

  return (
    <form className="relative" onSubmit={handleSubmit}>
      <Search className="absolute left-4 top-1/2 -translate-y-1/2 w-5 h-5 text-muted-foreground" />
      <input
        type="text"
        placeholder={localize(locale, "Поиск по названию, жанру, автору...", "Search by title, genre, or author...")}
        className="input w-full pl-12 pr-4 py-3 text-base"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
      />
    </form>
  );
}
