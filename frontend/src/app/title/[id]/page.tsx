import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { cache } from "react";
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
import { SITE_NAME, SITE_URL } from "@/lib/legal";
import { YandexTitleAd } from "@/components/yandex-ad";
import { TitleCoverGallery } from "@/components/title-cover-gallery";
import styles from "./title-page.module.css";

export const dynamic = "force-dynamic";

const getTitle = cache((id: number) => fetchTitle(id));
const SEO_TYPE_LABELS: Record<string, string> = {
  manga: "мангу",
  manhwa: "манхву",
  manhua: "маньхуа",
  oneshot: "мангу",
};

function metadataTitleName(title: Awaited<ReturnType<typeof fetchTitle>>): string {
  return title.localized_titles?.ru?.trim() || title.title.trim();
}

function truncateDescription(value: string, maxLength = 160): string {
  const normalized = value.replace(/\s+/g, " ").trim();
  if (normalized.length <= maxLength) return normalized;

  const shortened = normalized.slice(0, maxLength - 1);
  const lastSpace = shortened.lastIndexOf(" ");
  return `${shortened.slice(0, lastSpace > 100 ? lastSpace : maxLength - 1).trimEnd()}…`;
}

function metadataDescription(
  title: Awaited<ReturnType<typeof fetchTitle>>,
  name: string,
): string {
  const sourceDescription = title.description
    ? descriptionForDisplay(title.description)
    : "";
  if (sourceDescription) return truncateDescription(sourceDescription);

  const typeLabel = title.type ? SEO_TYPE_LABELS[title.type] ?? "мангу" : "мангу";
  const genreNames = (title.genres ?? []).slice(0, 3).map((genre) => genre.name);
  const genres = genreNames.length ? ` Жанры: ${genreNames.join(", ")}.` : "";
  return truncateDescription(
    `Читайте ${typeLabel} «${name}» онлайн на ${SITE_NAME}. Описание, авторы и доступные главы на русском языке.${genres}`,
  );
}

export async function generateMetadata(
  { params }: { params: { id: string } },
): Promise<Metadata> {
  const id = Number(params.id);
  if (!Number.isSafeInteger(id) || id <= 0) {
    return { title: `Тайтл не найден | ${SITE_NAME}`, robots: { index: false, follow: false } };
  }

  const title = await getTitle(id).catch(() => null);
  if (!title) {
    return { title: `Тайтл не найден | ${SITE_NAME}`, robots: { index: false, follow: false } };
  }

  const name = metadataTitleName(title);
  const typeLabel = title.type ? SEO_TYPE_LABELS[title.type] ?? "мангу" : "мангу";
  const pageTitle = `${name} — читать ${typeLabel} онлайн | ${SITE_NAME}`;
  const description = metadataDescription(title, name);
  const canonical = `${SITE_URL}/title/${title.id}`;
  const images = title.cover_image
    ? [{ url: title.cover_image, alt: `Обложка «${name}»` }]
    : undefined;

  return {
    title: pageTitle,
    description,
    alternates: { canonical },
    openGraph: {
      type: "article",
      url: canonical,
      siteName: SITE_NAME,
      title: pageTitle,
      description,
      images,
    },
    twitter: {
      card: title.cover_image ? "summary_large_image" : "summary",
      title: pageTitle,
      description,
      images: title.cover_image ? [title.cover_image] : undefined,
    },
  };
}

export default async function TitlePage({ params }: { params: { id: string } }) {
  const id = Number(params.id);
  const [title, chapters, sources, teams, comments, reviews] = await Promise.all([
    getTitle(id).catch(() => null),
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
    notFound();
  }

  const typeLabel = title.type ? TYPE_LABELS[title.type] ?? title.type : "Манга";
  const statusLabel = title.status ? STATUS_LABELS[title.status] ?? title.status : null;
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
          <TitleCoverGallery title={title.title} titleKey={title.id} primaryCover={title.cover_image} artworks={title.artworks} />

          {/* Info */}
          <div className="min-w-0 flex-1">
          <h1 className="mb-2 text-2xl font-bold sm:text-3xl"><LocalizedTitle title={title} /></h1>
            {title.alt_titles?.length > 0 && (
              <p className="text-muted-foreground text-sm mb-4">{title.alt_titles[0]}</p>
            )}

            {/* Badges */}
            <ul className="mb-4 flex flex-wrap gap-2 text-xs" aria-label="Сведения и фильтры произведения">
              <li><span className="inline-flex min-h-11 items-center rounded bg-primary/20 px-3 py-1 font-medium text-primary sm:min-h-0 sm:px-2">
                <UiMetadataValue value={typeLabel} />
              </span></li>
              {(title.genres ?? []).map((g) => {
                const filter = g.kind === "genre" ? "genre" : "tag";
                return <li key={g.id}><Link href={`/catalog?${filter}=${encodeURIComponent(g.slug)}`} className="inline-flex min-h-11 items-center rounded bg-muted px-3 py-1 font-medium text-muted-foreground transition-colors hover:bg-[#242722] hover:text-[#e9e7d9] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#d56447] focus-visible:ring-offset-2 focus-visible:ring-offset-background sm:min-h-0 sm:px-2" aria-label={`Открыть каталог с фильтром «${g.name}»`}>{g.name}</Link></li>;
              })}
              {statusLabel && (
                <li><span className="inline-flex min-h-11 items-center rounded bg-green-500/20 px-3 py-1 font-medium text-green-400 sm:min-h-0 sm:px-2">
                  <UiMetadataValue value={statusLabel} />
                </span></li>
              )}
            </ul>

            {/* Rating */}
            <div className="mb-4"><TitleRating titleId={title.id} initialAverage={title.rating} initialVotes={title.rating_count} seedSource={title.rating_seed_source} seedSourceUrl={title.rating_seed_source_url} /></div>

            {/* Actions */}
            <div className={styles.titleActions}>
              <TitleReadCta titleId={title.id} chapters={chapters} sources={sources} />
              <AddToLibraryButton titleId={title.id} title={title.title} />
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

        <YandexTitleAd />

        <TitleTabs titleId={title.id} chapters={chapters} sources={sources} comments={comments} reviewCount={reviews.length} rating={title.rating} ratingCount={title.rating_count} />
      </main>
    </div>
  );
}
