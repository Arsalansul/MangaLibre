import { fetchChapterPages, fetchTitle, fetchTitleChapters } from "@/lib/api";
import type { ChapterPages } from "@/types/types";
import { ReaderPages } from "@/components/reader-pages";

export const dynamic = "force-dynamic";

export default async function ReadPage({ params }: { params: { titleId: string; chapterId: string } }) {
  const titleId = Number(params.titleId);
  const chapterId = Number(params.chapterId);
  const [title, chapters] = await Promise.all([
    fetchTitle(titleId).catch(() => null),
    fetchTitleChapters(titleId).catch(() => []),
  ]);
  const chapterIndex = chapters.findIndex((chapter) => chapter.id === chapterId);
  const currentChapter = chapterIndex >= 0 ? chapters[chapterIndex] : null;
  const previousChapter = chapterIndex > 0 ? chapters[chapterIndex - 1] : null;
  const nextChapter = chapterIndex >= 0 && chapterIndex < chapters.length - 1 ? chapters[chapterIndex + 1] : null;

  let pagesData: ChapterPages | null = null;
  let pagesError: string | null = null;
  if (!currentChapter) {
    pagesError = "Эта глава не найдена в сохранённом списке.";
  } else if (!currentChapter.external_url) {
    try {
      pagesData = await fetchChapterPages(currentChapter.mangadex_id);
    } catch {
      pagesError = "MangaDex не вернул страницы этой главы. Попробуйте обновить её позже.";
    }
  }

  return <ReaderPages title={title} titleId={titleId} chapters={chapters} currentChapter={currentChapter} previousChapter={previousChapter} nextChapter={nextChapter} pagesData={pagesData} pagesError={pagesError} />;
}
