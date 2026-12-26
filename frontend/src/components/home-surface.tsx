"use client";

import { ReadingStreak } from './reading-streak';
import { StreakLeaders } from './streak-leaders';
import Link from "next/link";
import { useEffect, useState } from "react";
import { X } from "lucide-react";
import { dismissPersonalRecommendation, fetchLibrary, fetchPersonalRecommendations, fetchReadProgress, fetchReadingHome, fetchTitleChapters, fetchTitleSources } from "@/lib/api";
import { getLocalizedTitle, useTitleDisplayLanguage } from "@/lib/title-language";
import { descriptionForDisplay } from "@/lib/title-description";
import { maxChapterCount } from "@/lib/chapter-language";
import { isLastAvailableChapterRead, rankHomeContinuations } from "@/lib/home-continuation.mjs";
import type { Chapter, LibraryEntry, PersonalRecommendations, ReadingHomeItem, Title } from "@/types/types";
import styles from "./home-surface.module.css";
import readingStyles from "./home-reading.module.css";
import recommendationStyles from "./home-recommendations.module.css";
import { SupportCallout } from "@/components/support-callout";
import { LibraryStatusControl } from "@/components/library-status-control";
import { useTranslations, useUiLocale } from "@/stores/ui-locale";

type ContinueReading = { entry: LibraryEntry; chapter: Chapter | null; readCount: number; chapterCount: number };

export function HomeSurface({ popular, newest }: { popular: Title[]; newest: Title[] }) {
  const language = useTitleDisplayLanguage();
  const uiLocale = useUiLocale((state) => state.locale);
  const { t } = useTranslations();
  const [continuation, setContinuation] = useState<ContinueReading | null>(null);
  const [readingShelf, setReadingShelf] = useState<ReadingHomeItem[]>([]);
  const [recommendations, setRecommendations] = useState<PersonalRecommendations | null>(null);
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
        const candidates = library.filter(
          (entry) => (entry.status === "reading" || entry.status === "plan_to_read") && entry.title.cover_image,
        );
        const active = candidates.filter((entry) => entry.status === "reading");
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
        const latestEntry = latest
          ? active.find((entry) => entry.title_id === latest.titleId)
          : undefined;
        const candidatesToResolve = latestEntry
          ? [latestEntry, ...candidates.filter((entry) => entry.id !== latestEntry.id)]
          : candidates;
        const resolved = await Promise.allSettled(
          candidatesToResolve.map(async (entry) => ({ entry, progress: await fetchReadProgress(entry.title_id) })),
        );
        const resolvedCandidates = resolved.flatMap((result) => result.status === "fulfilled" ? [result.value] : []);
        const ranked = rankHomeContinuations(resolvedCandidates, latest?.titleId ?? null);
        for (const selected of ranked) {
          let lastChapterId: number | null = latest && latest.titleId === selected.entry.title_id
            ? latest.chapterId
            : null;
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
          const chapters = await fetchTitleChapters(selected.entry.title_id, {
            forChapter: lastChapterId ?? undefined,
          });
          if (cancelled) return;
          // Reading the latest available chapter finishes this title for the
          // hero even if an older gap remains. The library status itself stays
          // untouched, so a newly published chapter makes it eligible again.
          if (isLastAvailableChapterRead(selected.progress, chapters)) continue;
          const sources = await fetchTitleSources(selected.entry.title_id).catch(() => []);
          if (cancelled) return;
          // Progress names logical chapters, not the per-source rows the list is
          // made of: the same chapter arrives with a different `id` from every
          // source, so matching on `id` would call an already-read chapter unread
          // the moment the reader switched sources.
          const readIds = new Set(selected.progress.read_logical_chapters);
          const lastChapter = lastChapterId === null ? null : chapters.find((chapter) => chapter.id === lastChapterId) ?? null;
          const firstUnread = chapters.find((chapter) => !chapter.logical_chapter_id || !readIds.has(chapter.logical_chapter_id)) ?? null;
          // Only for the total below; a title read in two languages must not
          // report a total the title page never shows.
          // `chapters` is one translation per language, so its length adds the
          // languages together: 116 English plus 2 Russian read as 118 chapters
          // of a story that has 116. Progress counts logical chapters, so the
          // total must too -- and it is then the number the title page shows.
          setContinuation({ entry: selected.entry, chapter: lastChapter ?? firstUnread, readCount: selected.progress.total_read, chapterCount: maxChapterCount(chapters, sources) });
          return;
        }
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
    fetchPersonalRecommendations(uiLocale, 8)
      .then((result) => { if (!cancelled) setRecommendations(result); })
      .catch(() => { if (!cancelled) setRecommendations(null); });
    return () => { cancelled = true; };
  }, [uiLocale]);

  const dismissRecommendation = (titleId: number) => {
    setRecommendations((current) => current ? {
      ...current,
      items: current.items.filter((item) => item.title.id !== titleId),
    } : current);
    void dismissPersonalRecommendation(titleId).catch(() => undefined);
  };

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
    {lead ? <section className={`${styles.hero} ${continuation ? styles.continuationHero : ""}`} aria-labelledby="home-lead-title">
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

    <ReadingStreak />
    {readingShelf.length > 0 && <section className={readingStyles.section} aria-labelledby="reading-heading">
      <div className={styles.sectionHeading}><h2 id="reading-heading">{uiLocale === "ru" ? "Читаю" : "Reading"}</h2><Link href="/library?status=reading">{t("viewAll")} <span aria-hidden="true">→</span></Link></div>
      <div className={readingStyles.shelf}>{readingShelf.map((item) => <ReadingCard key={item.library_id} item={item} language={language} t={t} />)}</div>
    </section>}

    {recommendations && (recommendations.items.length > 0 || recommendations.needs_more_taste) && <section className={recommendationStyles.section} aria-labelledby="recommendations-heading">
      <div className={styles.sectionHeading}>
        <div><h2 id="recommendations-heading">{uiLocale === "ru" ? "Рекомендации для вас" : "Recommended for you"}</h2><p className={recommendationStyles.subtitle}>{uiLocale === "ru" ? "По вашей библиотеке, оценкам и выбранным темам" : "Based on your library, ratings, and chosen themes"}</p></div>
        <Link href="/onboarding/recommendations">{uiLocale === "ru" ? "Настроить вкус" : "Tune your taste"} <span aria-hidden="true">→</span></Link>
      </div>
      {recommendations.items.length > 0 ? <div className={recommendationStyles.shelf}>
        {recommendations.items.map((item) => <RecommendationCard key={item.title.id} item={item} language={language} locale={uiLocale} onDismiss={dismissRecommendation} />)}
      </div> : <div className={recommendationStyles.empty}><p>{uiLocale === "ru" ? "Выберите несколько жанров — и мы соберём первую личную полку." : "Choose a few genres and we’ll build your first personal shelf."}</p><Link href="/onboarding/recommendations" className={styles.primaryAction}>{uiLocale === "ru" ? "Выбрать жанры" : "Choose genres"} <span aria-hidden="true">→</span></Link></div>}
    </section>}

    <section className={styles.shelfSection} aria-labelledby="popular-heading">
      <div className={styles.sectionHeading}><h2 id="popular-heading">{t("popular")}</h2><Link href="/catalog?sort=rating">{t("viewAll")} <span aria-hidden="true">→</span></Link></div>
      {shelf.length ? <div className={styles.shelf}>{shelf.map((title) => <CoverLink key={title.id} title={title} language={language} showTitle />)}</div> : <p className={styles.empty}>{t("popularPending")}</p>}
    </section>

    <StreakLeaders />

    <section className={styles.catalogSection} aria-labelledby="new-heading">
      <div className={styles.catalogTop}><h2 id="new-heading">{t("newArrivals")}</h2><Link href="/catalog?sort=created_at">{t("entireCatalog")} <span aria-hidden="true">→</span></Link></div>
      {discoveries.length ? <div className={`${styles.catalogGrid} ${readingStyles.compactShelf}`}>{discoveries.map((title) => <CoverLink key={title.id} title={title} language={language} showTitle />)}</div> : <p className={styles.empty}>{t("arrivalsPending")}</p>}
    </section>
    <SupportCallout />
  </main>;
}

function RecommendationCard({ item, language, locale, onDismiss }: { item: PersonalRecommendations["items"][number]; language: Parameters<typeof getLocalizedTitle>[1]; locale: "ru" | "en"; onDismiss: (titleId: number) => void }) {
  const label = getLocalizedTitle(item.title, language);
  const reason = item.reasons.length
    ? (locale === "ru" ? `Потому что вам нравятся: ${item.reasons.join(" · ")}` : `Because you like: ${item.reasons.join(" · ")}`)
    : (locale === "ru" ? "По вашему читательскому вкусу" : "Matched to your reading taste");
  return <article className={recommendationStyles.card}>
    <div className={recommendationStyles.coverShell}><Link href={`/title/${item.title.id}`} className={recommendationStyles.cover} aria-label={`${locale === "ru" ? "Открыть" : "Open"} «${label}»`}><img src={item.title.cover_image!} alt="" loading="lazy" /></Link><LibraryStatusControl titleId={item.title.id} title={label} /></div>
    <button type="button" className={recommendationStyles.dismiss} onClick={() => onDismiss(item.title.id)} aria-label={locale === "ru" ? `Не рекомендовать «${label}»` : `Do not recommend “${label}”`} title={locale === "ru" ? "Не интересно" : "Not interested"}><X aria-hidden="true" /></button>
    <div className={recommendationStyles.copy}><Link href={`/title/${item.title.id}`}>{label}</Link><p>{reason}</p></div>
  </article>;
}

function ReadingCard({ item, language, t }: { item: ReadingHomeItem; language: Parameters<typeof getLocalizedTitle>[1]; t: (key: "chapter" | "openTitle" | "continueReading") => string }) {
  const title = item.title;
  const label = getLocalizedTitle(title, language);
  const chapter = item.continue_chapter;
  const href = chapter ? (chapter.external_url || `/read/${title.id}/${chapter.id}`) : `/title/${title.id}`;
  const newLabel = item.new_chapters_count > 99 ? "99+" : `+${item.new_chapters_count}`;
  return <article className={readingStyles.card}>
    <div className={readingStyles.coverShell}><Link href={`/title/${title.id}`} className={readingStyles.cover} aria-label={`${t("openTitle")} «${label}»`}><img src={title.cover_image || "https://placehold.co/600x840/171917/b8aa93?text=MangaLibre"} alt="" loading="lazy" />{item.new_chapters_count > 0 && <span className={readingStyles.badge}>{newLabel}</span>}</Link><LibraryStatusControl titleId={title.id} title={label} /></div>
    <div className={readingStyles.copy}><Link href={`/title/${title.id}`} className={readingStyles.title}>{label}</Link><p>{chapter ? `${t("chapter")} ${chapter.chapter_number}` : t("openTitle")}</p><Link href={href} className={readingStyles.continueLink} target={chapter?.external_url ? "_blank" : undefined} rel={chapter?.external_url ? "noopener noreferrer" : undefined}>{t("continueReading")} <span aria-hidden="true">→</span></Link></div>
  </article>;
}

function CoverLink({ title, language, showTitle = false }: { title: Title; language: Parameters<typeof getLocalizedTitle>[1]; showTitle?: boolean }) {
  const label = getLocalizedTitle(title, language);
  return <article className={styles.coverCard}><div className={styles.coverFrame}><Link href={`/title/${title.id}`} className={styles.coverLink} aria-label={`Открыть «${label}»`}><img src={title.cover_image!} alt="" loading="lazy" /></Link><LibraryStatusControl titleId={title.id} title={label} /></div>{showTitle && <Link href={`/title/${title.id}`} className={styles.coverTitle}>{label}</Link>}</article>;
}
