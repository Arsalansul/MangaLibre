import Link from "next/link";
import { Header } from "@/components/header";
import { fetchTitle, fetchTitleChapters, fetchChapterPages } from "@/lib/api";
import type { Chapter, ChapterPages } from "@/types/types";
import { ReaderPages } from "@/components/reader-pages";

export const dynamic = "force-dynamic";

export default async function ReadPage({
  params,
}: {
  params: { titleId: string; chapterId: string };
}) {
  const titleId = Number(params.titleId);
  const chapterId = Number(params.chapterId);

  const [title, chapters] = await Promise.all([
    fetchTitle(titleId).catch(() => null),
    fetchTitleChapters(titleId).catch(() => []),
  ]);

  const currentChapter = chapters.find((c) => c.id === chapterId);
  const chapterIndex = chapters.findIndex((c) => c.id === chapterId);
  const prevChapter: Chapter | undefined = chapterIndex > 0 ? chapters[chapterIndex - 1] : undefined;
  const nextChapter: Chapter | undefined =
    chapterIndex >= 0 && chapterIndex < chapters.length - 1 ? chapters[chapterIndex + 1] : undefined;

  let pagesData: ChapterPages | null = null;
  let pagesError: string | null = null;

  if (!currentChapter) {
    pagesError = "Глава не найдена. Обновите список глав на странице тайтла.";
  } else {
    try {
      pagesData = await fetchChapterPages(currentChapter.mangadex_id);
    } catch {
      pagesError = "Не удалось загрузить страницы. Возможно, глава недоступна на MangaDex.";
    }
  }

  return (
    <div className="min-h-screen bg-background">
      <Header />

      <main className="max-w-3xl mx-auto">
        {/* Chapter nav top */}
        <div className="sticky top-14 z-40 bg-sidebar/90 backdrop-blur-sm border-b border-border px-4 py-2 flex items-center justify-between">
          <Link href={`/title/${titleId}`} className="text-sm hover:text-primary">
            ← {title?.title ?? "Назад"}
          </Link>
          <span className="text-sm font-medium">
            {currentChapter ? `Глава ${currentChapter.chapter_number}` : "Глава"}
          </span>
          <div className="flex gap-2">
            {prevChapter ? (
              <Link href={`/read/${titleId}/${prevChapter.id}`} className="btn btn-secondary text-xs py-1 px-2">
                ←
              </Link>
            ) : (
              <span className="btn text-xs py-1 px-2 opacity-30">←</span>
            )}
            {nextChapter ? (
              <Link href={`/read/${titleId}/${nextChapter.id}`} className="btn btn-secondary text-xs py-1 px-2">
                →
              </Link>
            ) : (
              <span className="btn text-xs py-1 px-2 opacity-30">→</span>
            )}
          </div>
        </div>

        {/* Reader (client component with mode toggle) */}
        <ReaderPages pagesData={pagesData} pagesError={pagesError} />

        {/* Chapter nav bottom */}
        <div className="max-w-3xl mx-auto px-4 py-6 flex items-center justify-between border-t border-border">
          {prevChapter ? (
            <Link href={`/read/${titleId}/${prevChapter.id}`} className="btn btn-secondary text-sm">
              ← Пред. глава
            </Link>
          ) : (
            <span className="btn text-sm opacity-30">← Пред. глава</span>
          )}
          <Link href={`/title/${titleId}`} className="btn text-sm">
            К списку глав
          </Link>
          {nextChapter ? (
            <Link href={`/read/${titleId}/${nextChapter.id}`} className="btn btn-primary text-sm">
              След. глава →
            </Link>
          ) : (
            <span className="btn text-sm opacity-30">След. глава →</span>
          )}
        </div>
      </main>
    </div>
  );
}