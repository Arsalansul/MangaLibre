"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { fetchLibrary, fetchReadProgress, fetchTitleChapters } from "@/lib/api";
import { getLocalizedTitle, useTitleLanguage } from "@/lib/title-language";
import type { Chapter, LibraryEntry, Title } from "@/types/types";
import styles from "./home-surface.module.css";

type ContinueReading = { entry: LibraryEntry; chapter: Chapter | null; readCount: number; chapterCount: number };

export function HomeSurface({ popular, newest }: { popular: Title[]; newest: Title[] }) {
  const language = useTitleLanguage((state) => state.language);
  const [continuation, setContinuation] = useState<ContinueReading | null>(null);
  const discoveryLead = popular.find((title) => title.cover_image) ?? newest.find((title) => title.cover_image);
  const lead = continuation?.entry.title ?? discoveryLead;
  const shelf = popular.filter((title) => title.cover_image).slice(0, 8);
  const discoveries = newest.filter((title) => title.cover_image).slice(0, 10);
  const leadTitle = lead ? getLocalizedTitle(lead, language) : "";

  useEffect(() => {
    if (!localStorage.getItem("access_token")) return;
    let cancelled = false;

    const loadContinuation = async () => {
      try {
        const library = await fetchLibrary();
        const ordered = library
          .filter((entry) => entry.title.cover_image)
          .sort((a, b) => Number(b.status === "reading") - Number(a.status === "reading"));
        const resolved = await Promise.allSettled(
          ordered.map(async (entry) => ({ entry, progress: await fetchReadProgress(entry.title_id) })),
        );
        const candidates = resolved.flatMap((result) => result.status === "fulfilled" ? [result.value] : []);
        const selected = candidates.find(({ entry, progress }) => entry.status === "reading" && progress.read_chapters.length > 0)
          ?? candidates.find(({ entry }) => entry.status === "reading")
          ?? candidates.find(({ progress }) => progress.read_chapters.length > 0)
          ?? candidates[0];
        if (!selected || cancelled) return;

        const chapters = await fetchTitleChapters(selected.entry.title_id);
        if (cancelled) return;
        const readIds = new Set(selected.progress.read_chapters);
        const firstUnread = chapters.find((chapter) => !readIds.has(chapter.id)) ?? null;
        setContinuation({ entry: selected.entry, chapter: firstUnread, readCount: selected.progress.total_read, chapterCount: chapters.length });
      } catch {
        // Keep the discovery hero for expired auth and unavailable library data.
      }
    };

    void loadContinuation();
    return () => { cancelled = true; };
  }, []);

  const continuationHref = continuation?.chapter
    ? `/read/${continuation.entry.title_id}/${continuation.chapter.id}`
    : lead ? `/title/${lead.id}` : "/catalog";
  const chapterLabel = continuation?.chapter
    ? `Глава ${continuation.chapter.chapter_number}${continuation.chapter.name ? ` · ${continuation.chapter.name}` : ""}`
    : null;

  return <main className={styles.surface}>
    {lead ? <section className={styles.hero} aria-labelledby="home-lead-title">
      <div className={styles.paper}>
        <p className={styles.leadLabel}>{continuation ? "Продолжить чтение" : "Открыть новую историю"}</p>
        <h1 id="home-lead-title">{leadTitle}</h1>
        <div className={styles.rule} />
        <p className={styles.meta}>{continuation ? chapterLabel ?? "В вашей библиотеке" : [lead.type, lead.year, lead.status].filter(Boolean).join(" · ")}</p>
        {continuation && continuation.chapterCount > 0 && <p className={styles.readingProgress}>Прочитано глав: {continuation.readCount} из {continuation.chapterCount}</p>}
        <p className={styles.description}>{lead.description || "Тайтл из актуальной подборки MangaDex."}</p>
        <Link href={continuationHref} className={styles.primaryAction}>{continuation?.chapter ? "Продолжить чтение" : "Открыть тайтл"} <span aria-hidden="true">→</span></Link>
      </div>
      <Link href={continuationHref} className={styles.heroArt} aria-label={`${continuation?.chapter ? "Продолжить" : "Открыть"} «${leadTitle}»`}><img src={lead.cover_image!} alt="" /><span className={styles.heroShade} /></Link>
      <div className={styles.spine} aria-hidden="true"><span>{leadTitle}</span><i /></div>
    </section> : <section className={styles.emptyLead}><h1>Ваша следующая история начинается здесь</h1><p>Каталог временно недоступен. Уже сохранённые тайтлы остаются в библиотеке.</p><Link href="/catalog" className={styles.primaryAction}>Перейти в каталог <span aria-hidden="true">→</span></Link></section>}

    <section className={styles.shelfSection} aria-labelledby="popular-heading">
      <div className={styles.sectionHeading}><h2 id="popular-heading">Популярное</h2><Link href="/catalog?sort=rating">Смотреть всё <span aria-hidden="true">→</span></Link></div>
      {shelf.length ? <div className={styles.shelf}>{shelf.map((title) => <CoverLink key={title.id} title={title} language={language} />)}</div> : <p className={styles.empty}>Популярные тайтлы появятся после обновления каталога.</p>}
    </section>

    <section className={styles.catalogSection} aria-labelledby="new-heading">
      <div className={styles.catalogTop}><h2 id="new-heading">Новые поступления</h2><Link href="/catalog?sort=created_at">Весь каталог <span aria-hidden="true">→</span></Link></div>
      {discoveries.length ? <div className={styles.catalogGrid}>{discoveries.map((title) => <CoverLink key={title.id} title={title} language={language} showTitle />)}</div> : <p className={styles.empty}>Новые поступления пока не загружены.</p>}
    </section>
  </main>;
}

function CoverLink({ title, language, showTitle = false }: { title: Title; language: Parameters<typeof getLocalizedTitle>[1]; showTitle?: boolean }) {
  const label = getLocalizedTitle(title, language);
  return <Link href={`/title/${title.id}`} className={styles.coverLink} aria-label={`Открыть «${label}»`}><span className={styles.coverFrame}><img src={title.cover_image!} alt="" loading="lazy" /></span>{showTitle && <span className={styles.coverTitle}>{label}</span>}</Link>;
}
