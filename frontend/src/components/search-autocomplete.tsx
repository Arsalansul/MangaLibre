"use client";

import { searchTitles } from "@/lib/api";
import type { Title } from "@/types/types";
import { Search } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { getLocalizedTitle, useTitleLanguage } from "@/lib/title-language";
import { useTranslations } from "@/stores/ui-locale";

const MIN_QUERY_LENGTH = 2;
const DEBOUNCE_MS = 200;
const SUGGESTION_LIMIT = 6;

interface SearchAutocompleteProps {
  value: string;
  onChange: (value: string) => void;
  onSubmit: (value: string) => void;
  onSelect: (title: Title) => void;
  className?: string;
  inputClassName?: string;
  placeholder?: string;
}

export function SearchAutocomplete({
  value,
  onChange,
  onSubmit,
  onSelect,
  className = "",
  inputClassName = "",
  placeholder,
}: SearchAutocompleteProps) {
  const { t } = useTranslations();
  const listboxId = useId();
  const titleLanguage = useTitleLanguage((state) => state.language);
  const requestId = useRef(0);
  const [suggestions, setSuggestions] = useState<Title[]>([]);
  const [activeIndex, setActiveIndex] = useState(-1);
  const [focused, setFocused] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
  const [settledQuery, setSettledQuery] = useState("");
  const normalizedQuery = value.trim();
  const eligible = normalizedQuery.length >= MIN_QUERY_LENGTH;
  const open = focused && eligible && (
    loading || error || suggestions.length > 0 || settledQuery === normalizedQuery
  );

  useEffect(() => {
    setActiveIndex(-1);
    setError(false);
    setSettledQuery("");

    if (!eligible) {
      requestId.current += 1;
      setSuggestions([]);
      setLoading(false);
      return;
    }

    const controller = new AbortController();
    const currentRequest = ++requestId.current;
    const timeout = window.setTimeout(() => {
      setLoading(true);
      searchTitles({
        q: normalizedQuery,
        page: 1,
        page_size: SUGGESTION_LIMIT,
        signal: controller.signal,
      })
        .then((response) => {
          if (currentRequest === requestId.current) {
            setSuggestions(response.items);
            setSettledQuery(normalizedQuery);
          }
        })
        .catch((requestError) => {
          if (currentRequest === requestId.current && requestError?.code !== "ERR_CANCELED") {
            setSuggestions([]);
            setError(true);
          }
        })
        .finally(() => {
          if (currentRequest === requestId.current) setLoading(false);
        });
    }, DEBOUNCE_MS);

    return () => {
      window.clearTimeout(timeout);
      controller.abort();
    };
  }, [eligible, normalizedQuery]);

  const choose = (title: Title) => {
    setFocused(false);
    setSuggestions([]);
    onSelect(title);
  };

  return (
    <div className={`relative ${className}`}>
      <Search className="pointer-events-none absolute left-3 top-1/2 z-10 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
      <input
        type="search"
        role="combobox"
        aria-label={t("searchLabel")}
        aria-autocomplete="list"
        aria-expanded={open}
        aria-controls={listboxId}
        aria-activedescendant={activeIndex >= 0 ? `${listboxId}-${activeIndex}` : undefined}
        autoComplete="off"
        placeholder={placeholder ?? t("searchPlaceholder")}
        className={inputClassName}
        value={value}
        onChange={(event) => {
          setFocused(true);
          onChange(event.target.value);
        }}
        onFocus={() => setFocused(true)}
        onBlur={() => setFocused(false)}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown" && suggestions.length) {
            event.preventDefault();
            setActiveIndex((index) => (index + 1) % suggestions.length);
          } else if (event.key === "ArrowUp" && suggestions.length) {
            event.preventDefault();
            setActiveIndex((index) => (index <= 0 ? suggestions.length - 1 : index - 1));
          } else if (event.key === "Escape") {
            setFocused(false);
            setActiveIndex(-1);
          } else if (event.key === "Enter") {
            event.preventDefault();
            if (activeIndex >= 0 && suggestions[activeIndex]) choose(suggestions[activeIndex]);
            else if (normalizedQuery) onSubmit(normalizedQuery);
          }
        }}
      />

      {open && (
        <div
          id={listboxId}
          role="listbox"
          aria-label={t("searchSuggestions")}
          className="absolute left-0 right-0 top-full z-50 mt-1 overflow-hidden rounded-md border border-border bg-background shadow-lg"
        >
          {loading ? (
            <p className="px-3 py-3 text-sm text-muted-foreground" role="status">{t("searching")}</p>
          ) : error ? (
            <p className="px-3 py-3 text-sm text-muted-foreground" role="alert">{t("searchError")}</p>
          ) : suggestions.length ? (
            <ul className="py-1">
              {suggestions.map((title, index) => (
                <li
                  id={`${listboxId}-${index}`}
                  key={title.id}
                  role="option"
                  aria-selected={activeIndex === index}
                  className={`cursor-pointer px-3 py-2 text-sm ${activeIndex === index ? "bg-primary/15 text-primary" : "hover:bg-muted"}`}
                  onMouseDown={(event) => event.preventDefault()}
                  onMouseEnter={() => setActiveIndex(index)}
                  onClick={() => choose(title)}
                >
                  <span className="block truncate font-medium">{getLocalizedTitle(title, titleLanguage)}</span>
                  {(title.year || title.type) && (
                    <span className="block text-xs text-muted-foreground">
                      {[title.type, title.year].filter(Boolean).join(" · ")}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          ) : (
            <p className="px-3 py-3 text-sm text-muted-foreground" role="status">{t("searchEmpty")}</p>
          )}
        </div>
      )}
    </div>
  );
}
