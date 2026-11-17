"use client";

import Link from "next/link";
import { Info, Star } from "lucide-react";
import type { Title } from "@/types/types";
import { TYPE_LABELS } from "@/types/types";
import { getLocalizedTitle, useTitleDisplayLanguage } from "@/lib/title-language";
import { localize, useUiLocale } from "@/stores/ui-locale";
import { LibraryStatusControl } from "@/components/library-status-control";

interface TitleCardProps { title: Title; featured?: boolean }

export function TitleCard({ title, featured = false }: TitleCardProps) {
  const language = useTitleDisplayLanguage();
  const locale = useUiLocale((state) => state.locale);
  const displayTitle = getLocalizedTitle(title, language);
  const cover = title.cover_image || "https://placehold.co/600x840/171917/b8aa93?text=MangaLibre";
  const typeLabel = title.type ? (locale === "en" ? title.type[0].toUpperCase() + title.type.slice(1) : TYPE_LABELS[title.type] ?? title.type) : localize(locale, "Манга", "Manga");
  const genre = title.genres?.[0]?.name ?? typeLabel;

  return (
    <article className={`group min-w-0 ${featured ? "col-span-2 row-span-2" : ""}`}>
        <div className={`relative bg-[#191b19] ${featured ? "aspect-[4/5] sm:aspect-[3/4]" : "aspect-[3/4]"}`}>
          <Link href={`/title/${title.id}`} className="block h-full overflow-hidden focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#d56447] focus-visible:ring-offset-4 focus-visible:ring-offset-[#101211]" aria-label={localize(locale, `Открыть «${displayTitle}»`, `Open “${displayTitle}”`)}>
          <img src={cover} alt={`${localize(locale, "Обложка", "Cover")} «${displayTitle}»`} className="h-full w-full object-cover transition-transform duration-500 ease-out group-hover:scale-[1.025]" loading="lazy" />
          <div className="absolute inset-x-0 bottom-0 h-24 bg-gradient-to-t from-black/80 to-transparent opacity-0 transition-opacity duration-300 group-hover:opacity-100" aria-hidden="true" />
          {title.rating > 0 && (
            <div className="absolute left-2 top-2 flex items-center gap-1 bg-[#111310]/90 px-2 py-1 text-xs font-medium tabular-nums text-[#eadfc9]">
              <Star className="h-3 w-3 fill-[#b4433e] text-[#b4433e]" aria-hidden="true" />{title.rating.toFixed(1)}
              {title.rating_seed_source && <span title={localize(locale, `Начальные данные: ${title.rating_seed_source}`, `Initial data: ${title.rating_seed_source}`)}><Info className="h-3 w-3 text-[#a9a194]" aria-label={localize(locale, `Начальные данные: ${title.rating_seed_source}`, `Initial data: ${title.rating_seed_source}`)} /></span>}
            </div>
          )}
          <span className="absolute right-2 top-2 bg-[#8f302e]/95 px-2 py-1 text-[10px] font-semibold uppercase tracking-[0.08em] text-[#fff5e6]">{typeLabel}</span>
          </Link>
          <LibraryStatusControl titleId={title.id} title={displayTitle} />
        </div>
        <div className={featured ? "pt-4" : "pt-3"}>
          <h2 className={`line-clamp-2 font-serif font-normal leading-tight text-[#e8dfd0] transition-colors group-hover:text-[#c95a54] ${featured ? "text-2xl sm:text-3xl" : "text-base"}`}><Link href={`/title/${title.id}`} className="focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#d56447] focus-visible:ring-offset-2 focus-visible:ring-offset-[#101211]">{displayTitle}</Link></h2>
          <p className="mt-1.5 truncate text-xs text-[#8f887d]">{[genre, title.year].filter(Boolean).join(" · ")}</p>
        </div>
    </article>
  );
}
