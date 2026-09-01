"use client";

import { create } from "zustand";
import type { Title } from "@/types/types";

export type TitleLanguage = "ru" | "en" | "ja" | "ko" | "zh";

export const TITLE_LANGUAGE_LABELS: Record<TitleLanguage, string> = {
  ru: "Русский",
  en: "English",
  ja: "日本語",
  ko: "한국어",
  zh: "中文",
};

interface TitleLanguageState {
  language: TitleLanguage;
  hydrated: boolean;
  setLanguage: (language: TitleLanguage) => void;
  load: () => void;
}

export const useTitleLanguage = create<TitleLanguageState>((set) => ({
  language: "ru",
  hydrated: false,
  setLanguage: (language) => {
    if (typeof window !== "undefined") {
      localStorage.setItem("title_language", language);
      document.documentElement.dataset.titleLanguage = language;
    }
    set({ language, hydrated: true });
  },
  load: () => {
    if (typeof window === "undefined") return;
    const saved = localStorage.getItem("title_language") as TitleLanguage | null;
    const language = saved && saved in TITLE_LANGUAGE_LABELS ? saved : "ru";
    document.documentElement.dataset.titleLanguage = language;
    set({ language, hydrated: true });
  },
}));

export function getLocalizedTitle(title: Title, language: TitleLanguage): string {
  return (
    title.localized_titles?.[language] ||
    title.localized_titles?.ru ||
    title.localized_titles?.en ||
    title.title
  );
}
