"use client";

import { useState } from "react";
import Link from "next/link";
import { useQuery } from "react-query";
import { fetchRelatedTitles } from "@/lib/api";
import { LocalizedTitle } from "@/components/localized-title";
import { localize, useUiLocale } from "@/stores/ui-locale";

const RELATIONS: Record<string, [string, string]> = {
  prequel: ["Предыстория", "Prequel"], sequel: ["Продолжение", "Sequel"],
  spin_off: ["Спин-офф", "Spin-off"], side_story: ["Побочная история", "Side story"],
  adaptation: ["Адаптация", "Adaptation"], alternate_story: ["Альтернативная история", "Alternate story"],
  main_story: ["Основная история", "Main story"], doujinshi: ["Додзинси", "Doujinshi"],
};

export function RelatedTitles({ titleId }: { titleId: number }) {
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [expanded, setExpanded] = useState(false);
  const { data } = useQuery(["related-titles", titleId], () => fetchRelatedTitles(titleId), {
    staleTime: 300_000,
    refetchInterval: (response) => response?.refresh_pending ? (response.retry_after_ms ?? 1500) : false,
  });
  const items = data?.items ?? [];
  if (!items.length) return null;
  const visible = expanded ? items : items.slice(0, 8);
  return <section className="border-b border-border/70 pb-7" aria-labelledby="related-heading">
    <div className="mb-4 flex items-center justify-between gap-3"><h2 id="related-heading" className="font-serif text-2xl">{l("Связанные произведения", "Related works")}</h2>{items.length > 8 && <button className="text-sm text-primary hover:underline" onClick={() => setExpanded((value) => !value)}>{expanded ? l("Свернуть", "Show less") : l("Показать все", "Show all")}</button>}</div>
    <div className="flex gap-3 overflow-x-auto pb-2">
      {visible.map(({ title, relation_type }) => <Link key={`${relation_type}-${title.id}`} href={`/title/${title.id}`} className="group flex w-44 shrink-0 gap-3 border border-border/70 bg-card/40 p-2 hover:border-primary/50">
        <img src={title.cover_image || "https://placehold.co/96x136/171917/b8aa93?text=MangaLibre"} alt="" className="h-20 w-14 shrink-0 object-cover" />
        <span className="min-w-0"><span className="mb-1 block text-[11px] uppercase tracking-wide text-primary">{localize(locale, ...(RELATIONS[relation_type] ?? [relation_type, relation_type]))}</span><span className="line-clamp-3 text-sm font-medium group-hover:text-primary"><LocalizedTitle title={title} /></span></span>
      </Link>)}
    </div>
  </section>;
}
