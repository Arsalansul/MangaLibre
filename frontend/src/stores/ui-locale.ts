"use client";

import { create } from "zustand";

export type UiLocale = "ru" | "en";

export const UI_LOCALE_LABELS: Record<UiLocale, string> = { ru: "Русский", en: "English" };

const messages = {
  ru: { catalog: "Каталог", popular: "Популярное", library: "Моя библиотека", language: "Язык", profile: "Профиль", login: "Войти", logout: "Выйти", openMenu: "Открыть меню", closeMenu: "Закрыть меню", mainNavigation: "Основная навигация", mobileNavigation: "Мобильная навигация", homeAria: "MangaLibre — главная", searchPlaceholder: "Поиск по названию...", searchLabel: "Поиск по названию", openSearch: "Открыть поиск", closeSearch: "Закрыть поиск", searchSuggestions: "Подсказки поиска", searching: "Ищем…", searchError: "Не удалось загрузить подсказки", searchEmpty: "Подсказок не найдено", advancedSearch: "Расширенный поиск по источникам", continueReading: "Продолжить чтение", discoverStory: "Открыть новую историю", inLibrary: "В вашей библиотеке", chapter: "Глава", chaptersRead: "Прочитано глав: {read} из {total}", mangadexSelection: "Тайтл из актуальной подборки MangaDex.", openTitle: "Открыть тайтл", open: "Открыть", continue: "Продолжить", nextStory: "Ваша следующая история начинается здесь", catalogUnavailable: "Каталог временно недоступен. Уже сохранённые тайтлы остаются в библиотеке.", goToCatalog: "Перейти в каталог", viewAll: "Смотреть всё", popularPending: "Популярные тайтлы появятся после обновления каталога.", newArrivals: "Новые поступления", entireCatalog: "Весь каталог", arrivalsPending: "Новые поступления пока не загружены.", team: "Команда", teams: "Команды", teamsMenu: "Меню команд", telegram: "Наш Telegram" },
  en: { catalog: "Catalog", popular: "Popular", library: "My library", language: "Language", profile: "Profile", login: "Sign in", logout: "Sign out", openMenu: "Open menu", closeMenu: "Close menu", mainNavigation: "Main navigation", mobileNavigation: "Mobile navigation", homeAria: "MangaLibre — home", searchPlaceholder: "Search by title...", searchLabel: "Search by title", openSearch: "Open search", closeSearch: "Close search", searchSuggestions: "Search suggestions", searching: "Searching…", searchError: "Could not load suggestions", searchEmpty: "No suggestions found", advancedSearch: "Advanced search in sources", continueReading: "Continue reading", discoverStory: "Discover a new story", inLibrary: "In your library", chapter: "Chapter", chaptersRead: "Chapters read: {read} of {total}", mangadexSelection: "A title from the latest MangaDex selection.", openTitle: "Open title", open: "Open", continue: "Continue", nextStory: "Your next story starts here", catalogUnavailable: "The catalog is temporarily unavailable. Saved titles remain in your library.", goToCatalog: "Go to catalog", viewAll: "View all", popularPending: "Popular titles will appear after the catalog is updated.", newArrivals: "New arrivals", entireCatalog: "Full catalog", arrivalsPending: "New arrivals have not been loaded yet.", team: "Team", teams: "Teams", teamsMenu: "Teams menu", telegram: "Our Telegram" },
} as const;

export type UiMessageKey = keyof typeof messages.ru;
interface UiLocaleState { locale: UiLocale; hydrated: boolean; setLocale: (locale: UiLocale) => void; load: () => void }

function applyLocale(locale: UiLocale) {
  document.documentElement.lang = locale;
  document.documentElement.dataset.locale = locale;
}

export const useUiLocale = create<UiLocaleState>((set) => ({
  locale: "ru",
  hydrated: false,
  setLocale: (locale) => {
    if (typeof window !== "undefined") { localStorage.setItem("ui_locale", locale); applyLocale(locale); }
    set({ locale, hydrated: true });
  },
  load: () => {
    if (typeof window === "undefined") return;
    const locale: UiLocale = localStorage.getItem("ui_locale") === "en" ? "en" : "ru";
    applyLocale(locale);
    set({ locale, hydrated: true });
  },
}));

export function translate(locale: UiLocale, key: UiMessageKey, values?: Record<string, string | number>) {
  let message: string = messages[locale][key];
  for (const [name, value] of Object.entries(values ?? {})) message = message.replace(`{${name}}`, String(value));
  return message;
}

export function useTranslations() {
  const locale = useUiLocale((state) => state.locale);
  return { locale, t: (key: UiMessageKey, values?: Record<string, string | number>) => translate(locale, key, values) };
}

export function localize(locale: UiLocale, ru: string, en: string) {
  return locale === "en" ? en : ru;
}
