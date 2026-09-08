"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ChapterList } from "@/components/chapter-list";
import { CommentsSection } from "@/components/comments-section";
import { RelatedTitles } from "@/components/related-titles";
import { SimilarTitles } from "@/components/similar-titles";
import { ReviewsSection } from "@/components/reviews-section";
import { UiText } from "@/components/ui-text";
import type { Chapter, Comment, TitleSource } from "@/types/types";
import { maxChapterCount } from "@/lib/chapter-language";

const VALID = new Set(["info", "chapters", "comments", "reviews"]);

export function TitleTabs({ titleId, chapters, sources, comments, reviewCount, rating, ratingCount }: { titleId: number; chapters: Chapter[]; sources: TitleSource[]; comments: Comment[]; reviewCount: number; rating: number; ratingCount: number }) {
  const router = useRouter(); const pathname = usePathname(); const search = useSearchParams();
  const requested = search.get("tab") ?? "info"; const active = VALID.has(requested) ? requested : "info";
  const change = (tab: string) => { const params = new URLSearchParams(search.toString()); if (tab === "info") params.delete("tab"); else params.set("tab", tab); router.replace(`${pathname}${params.size ? `?${params}` : ""}`, { scroll: false }); };
  return <Tabs value={active} onValueChange={change} className="mt-8">
    <TabsList className="grid h-auto w-full grid-cols-2 gap-1 md:grid-cols-4">
      <TabsTrigger value="info"><UiText ru="Информация" en="Information" /></TabsTrigger>
      <TabsTrigger value="chapters"><UiText ru="Главы" en="Chapters" /> ({maxChapterCount(chapters, sources)})</TabsTrigger>
      <TabsTrigger value="comments"><UiText ru="Комментарии" en="Comments" /> ({comments.length})</TabsTrigger>
      <TabsTrigger value="reviews"><UiText ru="Отзывы" en="Reviews" /> ({reviewCount})</TabsTrigger>
    </TabsList>
    <TabsContent value="info" className="mt-6 space-y-8"><RelatedTitles titleId={titleId} /><SimilarTitles titleId={titleId} /></TabsContent>
    <TabsContent value="chapters" className="mt-6"><ChapterList titleId={titleId} initialChapters={chapters} initialSources={sources} /></TabsContent>
    <TabsContent value="comments" className="mt-6"><CommentsSection target={{ type: "title", id: titleId }} initialComments={comments} /></TabsContent>
    <TabsContent value="reviews" className="mt-6"><ReviewsSection titleId={titleId} initialAverage={rating} initialVotes={ratingCount} /></TabsContent>
  </Tabs>;
}
