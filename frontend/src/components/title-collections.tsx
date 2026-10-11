"use client";

import { useState } from "react";
import Link from "next/link";
import { useQuery } from "react-query";
import { Bookmark } from "lucide-react";
import { fetchTitleCollections } from "@/lib/api";
import { localize, useUiLocale } from "@/stores/ui-locale";
import type { CollectionSummary } from "@/types/types";

export function TitleCollections({ titleId }: { titleId: number }) {
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [expanded, setExpanded] = useState(false);
  const { data, isLoading } = useQuery(
    ["title-collections", titleId],
    () => fetchTitleCollections(titleId),
    { staleTime: 300_000 },
  );

  if (isLoading) return <LoadingState />;
  const collections = data?.items ?? [];
  if (!collections.length) return null;
  const visible = expanded ? collections : collections.slice(0, 3);

  return (
    <section className="border-y border-border/70 py-7" aria-labelledby="title-collections-heading">
      <div className="mb-5 flex items-end justify-between gap-4">
        <div>
          <h2 id="title-collections-heading" className="font-serif text-2xl font-normal text-foreground sm:text-3xl">
            {l("В коллекциях читателей", "In readers’ collections")}
          </h2>
          <p className="mt-1 text-sm text-muted-foreground">
            {l("Подборки, в которых есть этот тайтл", "Curated lists featuring this title")}
          </p>
        </div>
        {collections.length > 3 && (
          <button className="shrink-0 text-sm text-primary hover:underline" onClick={() => setExpanded((value) => !value)}>
            {expanded ? l("Свернуть", "Show less") : l(`Показать ещё (${collections.length - 3})`, `Show more (${collections.length - 3})`)}
          </button>
        )}
      </div>
      <div className="flex snap-x snap-mandatory gap-3 overflow-x-auto pb-3 md:grid md:grid-cols-3 md:overflow-visible md:pb-0">
        {visible.map((collection) => <CompactCollectionCard key={collection.id} collection={collection} />)}
      </div>
    </section>
  );
}

function CompactCollectionCard({ collection }: { collection: CollectionSummary }) {
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const covers = collection.preview_titles.slice(0, 3);
  return (
    <Link
      href={`/collections/${collection.slug}`}
      className="group w-[82vw] max-w-[360px] shrink-0 snap-start border border-border/70 bg-card/40 p-3 transition-colors hover:border-primary/60 md:w-auto md:max-w-none"
    >
      <div className="mb-3 grid h-28 grid-cols-3 gap-px overflow-hidden bg-muted/20">
        {covers.map((cover) => cover.cover_image && <img key={cover.id} src={cover.cover_image} alt="" className="h-full w-full object-cover" />)}
        {!covers.length && <span className="col-span-3 grid place-items-center font-serif text-sm text-muted-foreground">MangaLibre</span>}
      </div>
      <h3 className="line-clamp-2 min-h-12 font-serif text-lg leading-6 text-foreground group-hover:text-primary">{collection.name}</h3>
      <div className="mt-3 flex items-center justify-between gap-3 text-xs text-muted-foreground">
        <span className="truncate">@{collection.owner.username} · {collection.item_count} {l("тайтлов", "titles")}</span>
        <span className="flex shrink-0 items-center gap-1"><Bookmark className="h-3.5 w-3.5" />{collection.save_count}</span>
      </div>
    </Link>
  );
}

function LoadingState() {
  return (
    <section className="border-y border-border/70 py-7" aria-hidden="true">
      <div className="mb-5 h-8 w-64 animate-pulse bg-muted/30" />
      <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
        {[0, 1, 2].map((item) => <div key={item} className="h-48 animate-pulse border border-border/50 bg-muted/20" />)}
      </div>
    </section>
  );
}
