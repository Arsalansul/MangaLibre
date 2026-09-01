"use client";

import { useUiLocale } from "@/stores/ui-locale";

const EN: Record<string, string> = {
  "Манга": "Manga",
  "Манхва": "Manhwa",
  "Маньхуа": "Manhua",
  "Продолжается": "Ongoing",
  "Завершена": "Completed",
  "Пауза": "Hiatus",
  "Отменена": "Cancelled",
};

export function UiMetadataValue({ value }: { value: string }) {
  const locale = useUiLocale((state) => state.locale);
  return <>{locale === "en" ? EN[value] ?? value : value}</>;
}
