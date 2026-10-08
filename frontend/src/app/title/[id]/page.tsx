import Link from "next/link";
import { Header } from "@/components/header";
import { LocalizedTitle } from "@/components/localized-title";
import { fetchTitle, fetchTitleChapters, fetchTitleSources, fetchTitleTeams, fetchComments, fetchReviews } from "@/lib/api";
import { TYPE_LABELS, STATUS_LABELS } from "@/types/types";
import { AddToLibraryButton } from "@/components/add-to-library-button";
import { FavoriteButton } from "@/components/favorite-button";
import { CollectionPicker } from "@/components/collection-picker";
import { TitleRating } from "@/components/title-rating";
import { UiText } from "@/components/ui-text";
import { UiMetadataValue } from "@/components/ui-metadata-value";
import { TitleTabs } from "@/components/title-tabs";
import { TitleTeams } from "@/components/title-teams";
import { TitleReadCta } from "@/components/title-read-cta";
import { descriptionForDisplay } from "@/lib/title-description";
import { maxChapterCount } from "@/lib/chapter-language";
import styles from "./title-page.module.css";

export const dynamic = "force-dynamic";

export default async function TitlePage({ params }: { params: { id: string } }) {
  const id = Number(params.id);
  const [title, chapters, sources, teams, comments, reviews] = await Promise.all([
    fetchTitle(id).catch(() => null),
    fetchTitleChapters(id).catch(() => []),
    // Fetched here rather than in the chapter list because the counts above the
    // tabs need it too, and one request feeding both beats the list mounting and
    // then correcting a number the reader already looked at.
    fetchTitleSources(id).catch(() => []),
    fetchTitleTeams(id).catch(() => []),
    fetchComments(id).catch(() => []),
    fetchReviews(id).catch(() => []),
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
  const titleAuthors = authors.filter((author) => author.role === "author");
  const description = title.description ? descriptionForDisplay(title.description) : "";
  const chapterCount = maxChapterCount(chapters, sources);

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
            <div className="mb-4"><TitleRating titleId={title.id} initialAverage={title.rating} initialVotes={title.rating_count} seedSource={title.rating_seed_source} seedSourceUrl={title.rating_seed_source_url} /></div>

            {/* Actions */}
            <div className="flex flex-wrap gap-3 mb-6">
              <TitleReadCta titleId={title.id} chapters={chapters} sources={sources} />
              <AddToLibraryButton titleId={title.id} />
              <FavoriteButton titleId={title.id} />
              <CollectionPicker titleId={title.id} />
            </div>

            {/* Who translated it. Above the description because a reader
                deciding whether to open a chapter cares who made it, and
                because the team was promised readers would find them. */}
            <TitleTeams teams={teams} />

            {/* Description */}
            {description && (
              <div className="mb-5">
                <h3 className="font-medium mb-2"><UiText ru="Описание" en="Description" /></h3>
                <div className={styles.descriptionShell}>
                <p className={`${styles.descriptionText} text-sm text-muted-foreground`}>
                  {description}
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
                <span className="font-medium">{chapterCount}</span>
              </div>
              {titleAuthors.length > 0 && (
                <div>
                  <span className="text-muted-foreground"><UiText ru="Автор:" en="Author:" /></span>{" "}
                  <span className="font-medium">
                    {titleAuthors.map((author, index) => (
                      <span key={author.id}>
                        {index > 0 && ", "}
                        <Link href={`/search?q=${encodeURIComponent(author.name)}`} className="underline decoration-border underline-offset-4 hover:text-primary">
                          {author.name}
                        </Link>
                      </span>
                    ))}
                  </span>
                </div>
              )}
            </div>
          </div>
        </div>

        <TitleTabs titleId={title.id} chapters={chapters} sources={sources} comments={comments} reviewCount={reviews.length} rating={title.rating} ratingCount={title.rating_count} />
      </main>
    </div>
  );
}
