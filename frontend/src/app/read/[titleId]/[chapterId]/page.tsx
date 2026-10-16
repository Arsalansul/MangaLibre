import { fetchChapterPages, fetchChapterSources, fetchNextChapter, fetchSourceReleasePages, fetchTitle, fetchTitleChapters } from "@/lib/api";
import type { ChapterPages } from "@/types/types";
import { ReaderPages } from "@/components/reader-pages";
import { notFound } from "next/navigation";

export const dynamic = "force-dynamic";

export default async function ReadPage({ params }: { params: { titleId: string; chapterId: string } }) {
  const titleId = Number(params.titleId);
  const chapterId = Number(params.chapterId);
  const [title, chapters, chapterSources] = await Promise.all([
    fetchTitle(titleId).catch(() => null),
    // Ask for the list belonging to this chapter's own source; without that the
    // API answers with whichever source covers the title best, and a chapter
    // read from any other source looks like it does not exist.
    fetchTitleChapters(titleId, { forChapter: chapterId }).catch(() => []),
    fetchChapterSources(titleId, chapterId).catch(() => []),
  ]);
  if (!title) notFound();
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

  // Only asked for at the end of the list. A team that has done 40 chapters of
  // 116 would otherwise leave the reader on "this is the latest chapter" while
  // the other 76 sit on the same title under someone else's translation.
  const handoffChapter = nextChapter ? null : await fetchNextChapter(titleId, chapterId).catch(() => null);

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

  return <ReaderPages title={title} titleId={titleId} chapters={chapters} chapterSources={chapterSources} currentChapter={currentChapter} previousChapter={previousChapter} nextChapter={nextChapter} handoffChapter={handoffChapter} pagesData={pagesData} pagesError={pagesError} />;
}
