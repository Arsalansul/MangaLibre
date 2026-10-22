"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef } from "react";
import { useQuery, useQueryClient } from "react-query";
import { LoaderCircle } from "lucide-react";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ChapterList } from "@/components/chapter-list";
import { CommentsSection } from "@/components/comments-section";
import { RelatedTitles } from "@/components/related-titles";
import { SimilarTitles } from "@/components/similar-titles";
import { TitleCollections } from "@/components/title-collections";
import { ReviewsSection } from "@/components/reviews-section";
import { UiText } from "@/components/ui-text";
import type { Chapter, Comment, TitleSource } from "@/types/types";
import { maxChapterCount } from "@/lib/chapter-language";
import { fetchTitleChapters, fetchTitleSources, requestTitleChapterRefresh } from "@/lib/api";
import { localize, useUiLocale } from "@/stores/ui-locale";

const VALID = new Set(["info", "chapters", "comments", "reviews"]);

export function TitleTabs({ titleId, chapters, sources, comments, reviewCount, rating, ratingCount }: { titleId: number; chapters: Chapter[]; sources: TitleSource[]; comments: Comment[]; reviewCount: number; rating: number; ratingCount: number }) {
  const router = useRouter(); const pathname = usePathname(); const search = useSearchParams();
  const queryClient = useQueryClient();
  const locale = useUiLocale((state) => state.locale);
  // A mapped MWX source may already have one stale chapter, so `refresh_pending`
  // alone cannot tell us that the browser-triggered background refresh
  // request is still running. Briefly watch the cheap DB-backed source counts;
  // the provider itself remains protected by the 30-minute backend claim.
  const mwxRefreshWatchUntil = useRef(
    sources.some((source) => source.source_key.startsWith("mwx-")) ? Date.now() + 90_000 : 0,
  );
  const requested = search.get("tab") ?? "info"; const active = VALID.has(requested) ? requested : "info";
  const change = (tab: string) => { const params = new URLSearchParams(search.toString()); if (tab === "info") params.delete("tab"); else params.set("tab", tab); router.replace(`${pathname}${params.size ? `?${params}` : ""}`, { scroll: false }); };
  // Server rendering only reads the saved snapshot. A real browser asks for a
  // refresh after hydration, so sitemap crawlers cannot turn page rendering
  // into provider work. Backend claims make Strict Mode and extra tabs cheap.
  useEffect(() => {
    void requestTitleChapterRefresh(titleId).catch(() => undefined);
  }, [titleId]);
  // This observer lives above TabsContent so chapter progress remains visible
  // while the reader is looking at information, comments, or reviews.
  const { data: liveSources = sources } = useQuery(
    ["title-sources", titleId],
    () => fetchTitleSources(titleId),
    {
      initialData: sources,
      refetchOnMount: "always",
      refetchInterval: (data) => (
        data?.some((source) => source.refresh_pending) || Date.now() < mwxRefreshWatchUntil.current
      ) ? 2000 : false,
    },
  );
  const sourcesPending = liveSources.some((source) => source.refresh_pending);
  const { data: liveChapters = chapters } = useQuery(
    ["chapters", titleId, null],
    () => fetchTitleChapters(titleId),
    {
      initialData: chapters,
      refetchOnMount: "always",
      keepPreviousData: true,
    },
  );
  const sourceState = liveSources
    .map((source) => `${source.translation_key}:${source.chapters_count}:${source.refresh_pending}`)
    .sort()
    .join("|");
  const previousSourceState = useRef(sourceState);
  useEffect(() => {
    if (previousSourceState.current !== sourceState) {
      previousSourceState.current = sourceState;
      void queryClient.invalidateQueries(["chapters", titleId]);
    }
  }, [queryClient, sourceState, titleId]);
  const chapterCount = maxChapterCount(liveChapters, liveSources);
  const chaptersRefreshing = chapterCount === 0 && sourcesPending;
  return <Tabs value={active} onValueChange={change} className="mt-8">
    <TabsList className="grid h-auto w-full grid-cols-2 gap-1 md:grid-cols-4">
      <TabsTrigger value="info"><UiText ru="Информация" en="Information" /></TabsTrigger>
      <TabsTrigger value="chapters" title={chaptersRefreshing ? localize(locale, "Обновляем список глав", "Updating chapter list") : undefined}>
        <UiText ru="Главы" en="Chapters" />
        {chapterCount > 0 || !chaptersRefreshing ? ` (${chapterCount})` : null}
        {chaptersRefreshing && <>
          <LoaderCircle className="ml-1.5 h-3.5 w-3.5 animate-spin text-muted-foreground motion-reduce:animate-none" aria-hidden="true" />
        </>}
      </TabsTrigger>
      <TabsTrigger value="comments"><UiText ru="Комментарии" en="Comments" /> ({comments.length})</TabsTrigger>
      <TabsTrigger value="reviews"><UiText ru="Отзывы" en="Reviews" /> ({reviewCount})</TabsTrigger>
    </TabsList>
    <TabsContent value="info" className="mt-6 space-y-8"><RelatedTitles titleId={titleId} /><SimilarTitles titleId={titleId} /><TitleCollections titleId={titleId} /></TabsContent>
    <TabsContent value="chapters" className="mt-6"><ChapterList titleId={titleId} initialChapters={liveChapters} initialSources={liveSources} /></TabsContent>
    <TabsContent value="comments" className="mt-6"><CommentsSection target={{ type: "title", id: titleId }} initialComments={comments} /></TabsContent>
    <TabsContent value="reviews" className="mt-6"><ReviewsSection titleId={titleId} initialAverage={rating} initialVotes={ratingCount} /></TabsContent>
  </Tabs>;
}
