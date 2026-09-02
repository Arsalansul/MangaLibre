"use client";

import { useEffect, useState } from "react";
import { fetchSimilarTitles } from "@/lib/api";
import { TitleCard } from "@/components/title-card";
import { localize, useUiLocale } from "@/stores/ui-locale";
import type { Title } from "@/types/types";

export function SimilarTitles({ titleId }: { titleId: number }) {
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [titles, setTitles] = useState<Title[]>([]);

  useEffect(() => {
    let alive = true;
    fetchSimilarTitles(titleId)
      .then((response) => { if (alive) setTitles(response.items); })
      .catch(() => { if (alive) setTitles([]); });
    return () => { alive = false; };
  }, [titleId]);

  if (!titles.length) return null;

  return (
    <section className="mb-10 border-y border-border/70 py-7" aria-labelledby="similar-titles-heading">
      <div className="mb-5 flex items-baseline justify-between gap-4">
        <h2 id="similar-titles-heading" className="font-serif text-2xl font-normal text-foreground sm:text-3xl">{l("Похожие", "Similar")}</h2>
        <span className="text-xs text-muted-foreground">{l("По настроению и жанрам", "By mood and genres")}</span>
      </div>
      <div className="flex snap-x snap-mandatory gap-3 overflow-x-auto pb-3 sm:gap-4 md:grid md:grid-cols-6 md:overflow-visible md:pb-0">
        {titles.map((title) => <div key={title.id} className="w-[42vw] max-w-[178px] shrink-0 snap-start md:w-auto md:max-w-none"><TitleCard title={title} /></div>)}
      </div>
    </section>
  );
}
