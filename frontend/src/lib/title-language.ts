"use client";

import type { Title } from "@/types/types";
import { useUiLocale } from "@/stores/ui-locale";

export type TitleLanguage = "ru" | "en" | "ja" | "ko" | "zh";

/**
 * The language a title's name is shown in.
 *
 * There is one language control on the site and it is the site language: a
 * reader who puts the interface into English has told us which language they
 * read in, and answering with Russian names ignores them. This used to be a
 * store of its own -- with no control anywhere to set it, so it sat on its
 * initial "ru" for the life of the tab and every name on every page came out
 * Russian however the header was switched.
 */
export function useTitleDisplayLanguage(): TitleLanguage {
  return useUiLocale((state) => state.locale);
}

/**
 * Where to look next when a title carries no name in the wanted language.
 *
 * Not "any other language": a Cyrillic name serves nobody reading the site in
 * English. `title.title` is the catalogue's own name -- Latin script,
 * romanised where the original is not -- so English falls through to it before
 * it will take a Russian name, while Russian tries English first, which for
 * most rows is the same string as the base name anyway.
 */
const FALLBACK_ORDER: Record<TitleLanguage, TitleLanguage[]> = {
  ru: ["ru", "en"],
  en: ["en"],
  ja: ["ja", "en"],
  ko: ["ko", "en"],
  zh: ["zh", "en"],
};

export function getLocalizedTitle(title: Title, language: TitleLanguage): string {
  for (const code of FALLBACK_ORDER[language] ?? [language]) {
    const name = title.localized_titles?.[code]?.trim();
    if (name) return name;
  }
  return title.title || title.localized_titles?.ru || title.localized_titles?.en || "";
}
