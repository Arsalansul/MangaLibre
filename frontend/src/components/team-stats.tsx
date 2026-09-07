"use client";

import { useUiLocale } from "@/stores/ui-locale";

/** 1 тайтл / 2 тайтла / 5 тайтлов — the reason this cannot be a template string. */
function pluralRu(count: number, one: string, few: string, many: string) {
  const mod100 = count % 100;
  if (mod100 >= 11 && mod100 <= 14) return many;
  const mod10 = count % 10;
  if (mod10 === 1) return one;
  if (mod10 >= 2 && mod10 <= 4) return few;
  return many;
}

interface TeamStatsProps {
  className?: string;
  titlesCount: number;
  chaptersCount: number;
}

export function TeamStats({ className, titlesCount, chaptersCount }: TeamStatsProps) {
  const locale = useUiLocale((state) => state.locale);

  const titles =
    locale === "en"
      ? `${titlesCount} ${titlesCount === 1 ? "title" : "titles"}`
      : `${titlesCount} ${pluralRu(titlesCount, "тайтл", "тайтла", "тайтлов")}`;
  const chapters =
    locale === "en"
      ? `${chaptersCount} ${chaptersCount === 1 ? "chapter" : "chapters"}`
      : `${chaptersCount} ${pluralRu(chaptersCount, "глава", "главы", "глав")}`;

  return <p className={className}>{`${titles} · ${chapters}`}</p>;
}
