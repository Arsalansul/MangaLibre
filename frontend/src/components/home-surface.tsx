"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { fetchLibrary, fetchReadProgress, fetchReadingHome, fetchTitleChapters, fetchTitleSources } from "@/lib/api";
import { getLocalizedTitle, useTitleLanguage } from "@/lib/title-language";
import { descriptionForDisplay } from "@/lib/title-description";
import { maxChapterCount } from "@/lib/chapter-language";
import type { Chapter, LibraryEntry, ReadingHomeItem, Title } from "@/types/types";
import styles from "./home-surface.module.css";
import readingStyles from "./home-reading.module.css";
import { useTranslations, useUiLocale } from "@/stores/ui-locale";

type ContinueReading = { entry: LibraryEntry; chapter: Chapter | null; readCount: number; chapterCount: number };

export function HomeSurface({ popular, newest }: { popular: Title[]; newest: Title[] }) {
  const language = useTitleLanguage((state) => state.language);
  const uiLocale = useUiLocale((state) => state.locale);
  const { t } = useTranslations();
  const [continuation, setContinuation] = useState<ContinueReading | null>(null);
  const [readingShelf, setReadingShelf] = useState<ReadingHomeItem[]>([]);
  const discoveryLead = popular.find((title) => title.cover_image) ?? newest.find((title) => title.cover_image);
  const lead = continuation?.entry.title ?? discoveryLead;
  const shelf = popular.filter((title) => title.cover_image).slice(0, 8);
  const discoveries = newest.filter((title) => title.cover_image).slice(0, 10);
  const leadTitle = lead ? getLocalizedTitle(lead, language) : "";
  const leadDescription = lead?.description ? descriptionForDisplay(lead.description) : "";

  useEffect(() => {
    if (!localStorage.getItem("access_token")) return;
    let cancelled = false;

    const loadContinuation = async () => {
      try {
        const library = await fetchLibrary();
        const ordered = library
          .filter((entry) => entry.title.cover_image)
          .sort((a, b) => Number(b.status === "reading") - Number(a.status === "reading"));
        let latest: { titleId: number; chapterId: number } | null = null;
        try {
          const stored = localStorage.getItem("webmanga:last-reading");
          if (stored) {
            const parsed = JSON.parse(stored) as { titleId?: unknown; chapterId?: unknown };
            if (Number.isInteger(parsed.titleId) && Number.isInteger(parsed.chapterId)) {
              latest = { titleId: Number(parsed.titleId), chapterId: Number(parsed.chapterId) };
            }
          }
        } catch {
          // Fall back to the library ordering when storage is unavailable or malformed.
        }
        const latestEntry = latest ? ordered.find((entry) => entry.title_id === latest.titleId) : undefined;
        const candidatesToResolve = latestEntry
          ? [latestEntry, ...ordered.filter((entry) => entry.id !== latestEntry.id)]
          : ordered;
        const resolved = await Promise.allSettled(
          candidatesToResolve.map(async (entry) => ({ entry, progress: await fetchReadProgress(entry.title_id) })),
        );
        const candidates = resolved.flatMap((result) => result.status === "fulfilled" ? [result.value] : []);
        const selected = (latest ? candidates.find(({ entry }) => entry.title_id === latest?.titleId) : undefined)
          ?? candidates.find(({ entry, progress }) => entry.status === "reading" && progress.read_logical_chapters.length > 0)
          ?? candidates.find(({ entry }) => entry.status === "reading")
          ?? candidates.find(({ progress }) => progress.read_logical_chapters.length > 0)
          ?? candidates[0];
        if (!selected || cancelled) return;

        let lastChapterId: number | null = latest?.titleId === selected.entry.title_id ? latest.chapterId : null;
        try {
          const stored = localStorage.getItem(`webmanga:last-chapter:${selected.entry.title_id}`);
          if (stored) {
            const parsed = Number(stored);
            if (Number.isInteger(parsed)) lastChapterId = parsed;
          }
        } catch {
          // Storage can be unavailable; fall back to server-side read progress.
        }
        // Ask for the list of the source that chapter came from: a reader who
        // picked a source other than the title's default would otherwise be
        // offered the first chapter of the default one instead of their place.
        const [chapters, sources] = await Promise.all([
          fetchTitleChapters(selected.entry.title_id, { forChapter: lastChapterId ?? undefined }),
          // Only for the total below; a title read in two languages must not
          // report a total the title page never shows.
          fetchTitleSources(selected.entry.title_id).catch(() => []),
        ]);
        if (cancelled) return;
        // Progress names logical chapters, not the per-source rows the list is
        // made of: the same chapter arrives with a different `id` from every
        // source, so matching on `id` would call an already-read chapter unread
        // the moment the reader switched sources.
        const readIds = new Set(selected.progress.read_logical_chapters);
        const lastChapter = lastChapterId === null ? null : chapters.find((chapter) => chapter.id === lastChapterId) ?? null;
        const firstUnread = chapters.find((chapter) => !chapter.logical_chapter_id || !readIds.has(chapter.logical_chapter_id)) ?? null;
        // `chapters` is one translation per language, so its length adds the
        // languages together: 116 English plus 2 Russian read as 118 chapters
        // of a story that has 116. Progress counts logical chapters, so the
        // total must too -- and it is then the number the title page shows.
        setContinuation({ entry: selected.entry, chapter: lastChapter ?? firstUnread, readCount: selected.progress.total_read, chapterCount: maxChapterCount(chapters, sources) });
      } catch {
        // Keep the discovery hero for expired auth and unavailable library data.
      }
    };

    void loadContinuation();
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    if (!localStorage.getItem("access_token")) return;
    let cancelled = false;
    fetchReadingHome()
      .then((items) => { if (!cancelled) setReadingShelf(items); })
      .catch(() => { if (!cancelled) setReadingShelf([]); });
    return () => { cancelled = true; };
  }, []);

  const continuationHref = continuation?.chapter
    ? `/read/${continuation.entry.title_id}/${continuation.chapter.id}`
    : lead ? `/title/${lead.id}` : "/catalog";
  const chapterLabel = continuation?.chapter
    ? `${t("chapter")} ${continuation.chapter.chapter_number}${continuation.chapter.name ? ` · ${continuation.chapter.name}` : ""}`
    : null;

  return <main className={styles.surface}>
    {lead ? <section className={styles.hero} aria-labelledby="home-lead-title">
      <div className={styles.paper}>
        <div className={styles.leadContent}>
          <p className={styles.leadLabel}>{continuation ? t("continueReading") : t("discoverStory")}</p>
          <h1 id="home-lead-title">{leadTitle}</h1>
          <div className={styles.rule} />
          <p className={styles.meta}>{continuation ? chapterLabel ?? t("inLibrary") : [lead.type, lead.year, lead.status].filter(Boolean).join(" · ")}</p>
          {continuation && continuation.chapterCount > 0 && <p className={styles.readingProgress}>{t("chaptersRead", { read: continuation.readCount, total: continuation.chapterCount })}</p>}
          {/* Under the title rather than beside it. The paper is one narrow
              column; a second text column inside it left the display title
              less width than a single Russian word needs, so the title ran
              over the blurb. */}
          <p className={styles.description}>{leadDescription || t("mangadexSelection")}</p>
          <Link href={continuationHref} className={styles.primaryAction}>{continuation?.chapter ? t("continueReading") : t("openTitle")} <span aria-hidden="true">→</span></Link>
        </div>
      </div>
      <Link href={continuationHref} className={styles.heroArt} aria-label={`${continuation?.chapter ? t("continue") : t("open")} «${leadTitle}»`}><img src={lead.cover_image!} alt="" /><span className={styles.heroShade} /></Link>
      <div className={styles.spine} aria-hidden="true"><span>{leadTitle}</span><i /></div>
    </section> : <section className={styles.emptyLead}><h1>{t("nextStory")}</h1><p>{t("catalogUnavailable")}</p><Link href="/catalog" className={styles.primaryAction}>{t("goToCatalog")} <span aria-hidden="true">→</span></Link></section>}

    {readingShelf.length > 0 && <section className={readingStyles.section} aria-labelledby="reading-heading">
      <div className={styles.sectionHeading}><h2 id="reading-heading">{uiLocale === "ru" ? "Читаю" : "Reading"}</h2><Link href="/library?status=reading">{t("viewAll")} <span aria-hidden="true">→</span></Link></div>
      <div className={readingStyles.shelf}>{readingShelf.map((item) => <ReadingCard key={item.library_id} item={item} language={language} t={t} />)}</div>
    </section>}

    <section className={styles.shelfSection} aria-labelledby="popular-heading">
      <div className={styles.sectionHeading}><h2 id="popular-heading">{t("popular")}</h2><Link href="/catalog?sort=rating">{t("viewAll")} <span aria-hidden="true">→</span></Link></div>
      {shelf.length ? <div className={styles.shelf}>{shelf.map((title) => <CoverLink key={title.id} title={title} language={language} />)}</div> : <p className={styles.empty}>{t("popularPending")}</p>}
    </section>

    <section className={styles.catalogSection} aria-labelledby="new-heading">
      <div className={styles.catalogTop}><h2 id="new-heading">{t("newArrivals")}</h2><Link href="/catalog?sort=created_at">{t("entireCatalog")} <span aria-hidden="true">→</span></Link></div>
      {discoveries.length ? <div className={`${styles.catalogGrid} ${readingStyles.compactShelf}`}>{discoveries.map((title) => <CoverLink key={title.id} title={title} language={language} showTitle />)}</div> : <p className={styles.empty}>{t("arrivalsPending")}</p>}
    </section>
  </main>;
}

function ReadingCard({ item, language, t }: { item: ReadingHomeItem; language: Parameters<typeof getLocalizedTitle>[1]; t: (key: "chapter" | "openTitle" | "continueReading") => string }) {
  const title = item.title;
  const label = getLocalizedTitle(title, language);
  const chapter = item.continue_chapter;
  const href = chapter ? (chapter.external_url || `/read/${title.id}/${chapter.id}`) : `/title/${title.id}`;
  const newLabel = item.new_chapters_count > 99 ? "99+" : `+${item.new_chapters_count}`;
  return <article className={readingStyles.card}>
    <Link href={`/title/${title.id}`} className={readingStyles.cover} aria-label={`${t("openTitle")} «${label}»`}><img src={title.cover_image || "https://placehold.co/600x840/171917/b8aa93?text=MangaLibre"} alt="" loading="lazy" />{item.new_chapters_count > 0 && <span className={readingStyles.badge}>{newLabel}</span>}</Link>
    <div className={readingStyles.copy}><Link href={`/title/${title.id}`} className={readingStyles.title}>{label}</Link><p>{chapter ? `${t("chapter")} ${chapter.chapter_number}` : t("openTitle")}</p><Link href={href} className={readingStyles.continueLink} target={chapter?.external_url ? "_blank" : undefined} rel={chapter?.external_url ? "noopener noreferrer" : undefined}>{t("continueReading")} <span aria-hidden="true">→</span></Link></div>
  </article>;
}

function CoverLink({ title, language, showTitle = false }: { title: Title; language: Parameters<typeof getLocalizedTitle>[1]; showTitle?: boolean }) {
  const label = getLocalizedTitle(title, language);
  return <Link href={`/title/${title.id}`} className={styles.coverLink} aria-label={`Открыть «${label}»`}><span className={styles.coverFrame}><img src={title.cover_image!} alt="" loading="lazy" /></span>{showTitle && <span className={styles.coverTitle}>{label}</span>}</Link>;
}
