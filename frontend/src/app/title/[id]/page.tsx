import Link from "next/link";
import { Header } from "@/components/header";
import { LocalizedTitle } from "@/components/localized-title";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { fetchTitle, fetchTitleChapters, fetchComments } from "@/lib/api";
import { Star } from "lucide-react";
import { TYPE_LABELS, STATUS_LABELS } from "@/types/types";
import { AddToLibraryButton } from "@/components/add-to-library-button";
import { ChapterList } from "@/components/chapter-list";
import { UiText } from "@/components/ui-text";
import { UiMetadataValue } from "@/components/ui-metadata-value";
import { UiDate } from "@/components/ui-date";
import styles from "./title-page.module.css";

export const dynamic = "force-dynamic";

export default async function TitlePage({ params }: { params: { id: string } }) {
  const id = Number(params.id);
  const [title, chapters, comments] = await Promise.all([
    fetchTitle(id).catch(() => null),
    fetchTitleChapters(id).catch(() => []),
    fetchComments(id).catch(() => []),
  ]);

  if (!title) {
    return (
      <div className="min-h-screen">
        <Header />
        <main className="max-w-5xl mx-auto px-4 py-16 text-center text-muted-foreground">
          <h1 className="text-xl font-bold mb-2"><UiText ru="Тайтл не найден" en="Title not found" /></h1>
          <Link href="/catalog" className="text-primary text-sm">← <UiText ru="В каталог" en="Back to catalog" /></Link>
        </main>
      </div>
    );
  }

  const typeLabel = title.type ? TYPE_LABELS[title.type] ?? title.type : "Манга";
  const statusLabel = title.status ? STATUS_LABELS[title.status] ?? title.status : null;
  const cover = title.cover_image || `https://placehold.co/400x560/1e1e2e/f97316?text=No+Cover`;
  const authors = title.authors ?? [];
  const authorNames = authors.filter((a) => a.role === "author").map((a) => a.name);

  return (
    <div className="min-h-screen">
      <Header />

      <main className="max-w-5xl mx-auto px-4 py-6">
        {/* Hero */}
        <div className="mb-8 flex items-start gap-6 flex-col sm:flex-row">
          {/* Cover */}
          <div className="flex-shrink-0 w-48 sm:w-64">
            <img src={cover} alt={title.title} className="w-full rounded-lg shadow-lg" />
          </div>

          {/* Info */}
          <div className="min-w-0 flex-1">
          <h1 className="mb-2 text-2xl font-bold sm:text-3xl"><LocalizedTitle title={title} /></h1>
            {title.alt_titles?.length > 0 && (
              <p className="text-muted-foreground text-sm mb-4">{title.alt_titles[0]}</p>
            )}

            {/* Badges */}
            <div className="flex flex-wrap gap-2 mb-4">
              <span className="bg-primary/20 text-primary px-2 py-0.5 rounded text-xs font-medium">
                <UiMetadataValue value={typeLabel} />
              </span>
              {(title.genres ?? []).map((g) => (
                <span key={g.id} className="bg-muted px-2 py-0.5 rounded text-xs font-medium">
                  {g.name}
                </span>
              ))}
              {statusLabel && (
                <span className="bg-green-500/20 text-green-400 px-2 py-0.5 rounded text-xs font-medium">
                  <UiMetadataValue value={statusLabel} />
                </span>
              )}
            </div>

            {/* Rating */}
            <div className="flex items-center gap-3 mb-4">
              <div className="flex items-center gap-1">
                <Star className="w-5 h-5 text-yellow-400 fill-yellow-400" />
                <span className="text-yellow-400 text-xl font-bold">{title.rating.toFixed(1)}</span>
                <span className="text-muted-foreground text-sm">/ 10</span>
              </div>
              <span className="text-muted-foreground text-sm">({title.rating_count} <UiText ru="оценок" en="ratings" />)</span>
            </div>

            {/* Actions */}
            <div className="flex flex-wrap gap-3 mb-6">
              {chapters.length > 0 && (
                <Link
                  href={chapters[0].external_url || `/read/${title.id}/${chapters[0].id}`}
                  target={chapters[0].external_url ? "_blank" : undefined}
                  rel={chapters[0].external_url ? "noopener noreferrer" : undefined}
                  className="btn btn-primary"
                >
                  📖 <UiText ru="Читать с начала" en="Read from the beginning" />
                </Link>
              )}
              <AddToLibraryButton titleId={title.id} />
            </div>

            {/* Description */}
            {title.description && (
              <div className="mb-5">
                <h3 className="font-medium mb-2"><UiText ru="Описание" en="Description" /></h3>
                <div className={styles.descriptionShell}>
                <p className={`${styles.descriptionText} text-sm text-muted-foreground`}>
                  {title.description}
                </p>
                </div>
              </div>
            )}

            {/* Meta */}
            <div className="grid grid-cols-2 gap-3 text-sm">
              {title.year && (
                <div>
                  <span className="text-muted-foreground"><UiText ru="Год:" en="Year:" /></span>{" "}
                  <span className="font-medium">{title.year}</span>
                </div>
              )}
              <div>
                <span className="text-muted-foreground"><UiText ru="Главы:" en="Chapters:" /></span>{" "}
                <span className="font-medium">{chapters.length}</span>
              </div>
              {authorNames.length > 0 && (
                <div>
                  <span className="text-muted-foreground"><UiText ru="Автор:" en="Author:" /></span>{" "}
                  <span className="font-medium">{authorNames.join(", ")}</span>
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Chapters & Comments */}
        <Tabs defaultValue="chapters" className="mt-8">
          <TabsList className="grid w-full grid-cols-2 max-w-md">
            <TabsTrigger value="chapters"><UiText ru="Главы" en="Chapters" /> ({chapters.length})</TabsTrigger>
            <TabsTrigger value="comments"><UiText ru="Комментарии" en="Comments" /> ({comments.length})</TabsTrigger>
          </TabsList>

          <TabsContent value="chapters" className="mt-4">
            <ChapterList titleId={title.id} initialChapters={chapters} />
          </TabsContent>

          <TabsContent value="comments" className="mt-4">
            {comments.length > 0 ? (
              <div className="space-y-3">
                {comments.map((c) => (
                  <div key={c.id} className="p-3 rounded-md bg-muted/40">
                    <div className="flex items-center gap-2 mb-1 text-sm">
                      <span className="font-medium text-primary">{c.username}</span>
                      <span className="text-xs text-muted-foreground">
                        <UiDate value={c.created_at} />
                      </span>
                    </div>
                    <p className="text-sm">{c.text}</p>
                  </div>
                ))}
              </div>
            ) : (
              <div className="text-center py-12 text-muted-foreground">
                <p><UiText ru="Комментариев пока нет" en="No comments yet" /></p>
              </div>
            )}
          </TabsContent>
        </Tabs>
      </main>
    </div>
  );
}
