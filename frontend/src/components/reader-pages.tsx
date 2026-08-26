import type { ChapterPages } from "@/types/types";

interface ReaderPagesProps {
  pagesData: ChapterPages | null;
  pagesError: string | null;
}

export function ReaderPages({ pagesData, pagesError }: ReaderPagesProps) {
  if (pagesError) {
    return (
      <div className="text-center py-16 text-muted-foreground">
        <p>{pagesError}</p>
      </div>
    );
  }

  const pages = pagesData?.pages ?? [];

  if (pages.length === 0) {
    return (
      <div className="text-center py-16 text-muted-foreground">
        <p>Загрузка страниц...</p>
      </div>
    );
  }

  return (
    <div className="flex flex-col">
      {pages.map((src, i) => (
        <img
          key={i}
          src={src}
          alt={`Страница ${i + 1}`}
          className="w-full block"
          loading={i > 3 ? "lazy" : "eager"}
        />
      ))}
    </div>
  );
}