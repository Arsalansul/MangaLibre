import { fetchChapterPages, fetchSourceReleasePages, fetchTitle, fetchTitleChapters } from "@/lib/api";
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
  const chaptersInLanguage = currentChapter
    ? chapters.filter((chapter) => chapter.language === currentChapter.language)
    : [];
  const languageChapterIndex = currentChapter
    ? chaptersInLanguage.findIndex((chapter) => chapter.id === currentChapter.id)
    : -1;
  const previousChapter = languageChapterIndex > 0 ? chaptersInLanguage[languageChapterIndex - 1] : null;
  const nextChapter = languageChapterIndex >= 0 && languageChapterIndex < chaptersInLanguage.length - 1
    ? chaptersInLanguage[languageChapterIndex + 1]
    : null;

  let pagesData: ChapterPages | null = null;
  let pagesError: "chapterMissing" | "pagesUnavailable" | null = null;
  if (!currentChapter) {
    pagesError = "chapterMissing";
  } else if (!currentChapter.external_url) {
    try {
      pagesData = currentChapter.release_id
        ? await fetchSourceReleasePages(currentChapter.release_id)
        : await fetchChapterPages(currentChapter.mangadex_id);
    } catch {
      pagesError = "pagesUnavailable";
    }
  }

  return <ReaderPages title={title} titleId={titleId} chapters={chapters} currentChapter={currentChapter} previousChapter={previousChapter} nextChapter={nextChapter} pagesData={pagesData} pagesError={pagesError} />;
}
