"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { ArrowLeft, ArrowRight, BookOpen, ChevronLeft, ChevronRight, ExternalLink, Languages, List, PanelLeftClose, PanelRightClose } from "lucide-react";
import { getLocalizedTitle, TITLE_LANGUAGE_LABELS, useTitleLanguage } from "@/lib/title-language";
import type { Chapter, ChapterPages, Title } from "@/types/types";

interface Props {
  title: Title | null; titleId: number; chapters: Chapter[];
  currentChapter: Chapter | null; previousChapter: Chapter | null; nextChapter: Chapter | null;
  pagesData: ChapterPages | null; pagesError: string | null;
}

const chapterLanguages: Record<string, string> = { ru: "Русский", en: "English", ja: "日本語", ko: "한국어", zh: "中文" };

export function ReaderPages({ title, titleId, chapters, currentChapter, previousChapter, nextChapter, pagesData, pagesError }: Props) {
  const router = useRouter();
  const [progress, setProgress] = useState(0);
  const [leftOpen, setLeftOpen] = useState(true);
  const [rightOpen, setRightOpen] = useState(true);
  const [mobileChaptersOpen, setMobileChaptersOpen] = useState(false);
  const { language: titleLanguage } = useTitleLanguage();
  const pages = pagesData?.pages ?? [];
  const titleName = title ? getLocalizedTitle(title, titleLanguage) : "Тайтл";
  const previousHref = previousChapter ? `/read/${titleId}/${previousChapter.id}` : null;
  const nextHref = nextChapter ? `/read/${titleId}/${nextChapter.id}` : null;
  const chapterLanguage = chapterLanguages[currentChapter?.language ?? ""] ?? currentChapter?.language ?? "Не указан";
  const chapterLabel = currentChapter ? `Глава ${currentChapter.chapter_number}` : "Глава недоступна";

  useEffect(() => {
    const update = () => {
      const height = document.documentElement.scrollHeight - window.innerHeight;
      setProgress(height > 0 ? Math.min(100, Math.round(window.scrollY / height * 100)) : 100);
    };
    update(); window.addEventListener("scroll", update, { passive: true });
    return () => window.removeEventListener("scroll", update);
  }, [pages.length]);

  useEffect(() => {
    const navigate = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target?.closest("input, select, textarea, button, a, [contenteditable='true']")) return;
      if (event.key === "ArrowLeft" && previousHref) router.push(previousHref);
      if (event.key === "ArrowRight" && nextHref) router.push(nextHref);
      if (event.key === "Escape") router.push(`/title/${titleId}`);
    };
    window.addEventListener("keydown", navigate); return () => window.removeEventListener("keydown", navigate);
  }, [nextHref, previousHref, router, titleId]);

  const chapterLink = (chapter: Chapter) => chapter.external_url || `/read/${titleId}/${chapter.id}`;

  return (
    <div className="min-h-screen bg-[#090b0a] text-[#e8e4dc] selection:bg-[#b9382f] selection:text-white">
      <a href="#reader-pages" className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[80] focus:bg-[#e8dfcf] focus:px-4 focus:py-2 focus:text-[#111]">К страницам главы</a>

      <header className="sticky top-0 z-50 flex h-14 items-center justify-between border-b border-white/10 bg-[#090b0a] px-4 xl:hidden">
        <Link href={`/title/${titleId}`} className="flex max-w-[45%] items-center gap-1 truncate text-sm text-[#c9c4bb] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]"><ChevronLeft className="h-4 w-4 shrink-0" />{titleName}</Link>
        <button type="button" onClick={() => setMobileChaptersOpen(!mobileChaptersOpen)} className="flex items-center gap-2 text-sm font-medium text-[#e64a40] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]" aria-expanded={mobileChaptersOpen}><List className="h-4 w-4" />{chapterLabel}</button>
        <span className="text-right text-[11px] leading-tight text-[#8e8b84]">Язык этой главы<br /><b className="font-medium text-[#c9c4bb]">{chapterLanguage} · фиксирован</b></span>
      </header>

      {mobileChaptersOpen && <nav className="fixed inset-x-0 top-14 z-[49] max-h-[60vh] overflow-y-auto border-b border-white/10 bg-[#0b0d0c] p-3 shadow-[0_18px_36px_rgba(0,0,0,.45)] xl:hidden" aria-label="Все главы">{chapters.map((chapter) => <Link key={chapter.id} href={chapterLink(chapter)} target={chapter.external_url ? "_blank" : undefined} rel={chapter.external_url ? "noopener noreferrer" : undefined} onClick={() => setMobileChaptersOpen(false)} className={`flex min-h-11 items-center justify-between border-b border-white/[0.06] px-3 text-sm ${chapter.id === currentChapter?.id ? "text-[#f05a50]" : "text-[#bbb6ad]"}`}><span>Глава {chapter.chapter_number}</span>{chapter.external_url && <ExternalLink className="h-3.5 w-3.5" />}</Link>)}</nav>}

      <aside className={`fixed inset-y-0 left-0 z-40 hidden border-r border-white/10 bg-[#0a0c0b] transition-[width] duration-300 xl:flex xl:flex-col ${leftOpen ? "w-[310px]" : "w-16"}`} aria-label="Навигация по главам">
        <div className="flex h-20 items-center justify-between border-b border-white/10 px-5">
          {leftOpen && <Link href="/" className="text-xl font-semibold tracking-[-0.02em]">Web<span className="text-[#d33b31]">Manga</span></Link>}
          <button onClick={() => setLeftOpen(!leftOpen)} className="ml-auto grid h-10 w-10 place-items-center border border-white/10 text-[#aaa69f] hover:border-white/30 hover:text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]" aria-label={leftOpen ? "Свернуть список глав" : "Развернуть список глав"}>{leftOpen ? <PanelLeftClose className="h-4 w-4" /> : <List className="h-4 w-4" />}</button>
        </div>
        {leftOpen && <>
          <div className="px-5 py-5"><p className="text-sm font-medium text-[#e64a40]">{chapterLabel}</p><p className="mt-1 truncate text-xs text-[#77746f]">{titleName}</p></div>
          <nav className="min-h-0 flex-1 overflow-y-auto border-y border-white/10 py-2 [scrollbar-color:#494641_transparent] [scrollbar-width:thin]">
            {chapters.map((chapter) => {
              const active = chapter.id === currentChapter?.id;
              return <Link key={chapter.id} href={chapterLink(chapter)} target={chapter.external_url ? "_blank" : undefined} rel={chapter.external_url ? "noopener noreferrer" : undefined} aria-current={active ? "page" : undefined} className={`flex min-h-11 items-center justify-between border-l-2 px-5 text-sm transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-inset focus-visible:outline-[#d33b31] ${active ? "border-[#d33b31] bg-[#351512] text-[#f05a50]" : "border-transparent text-[#a8a49d] hover:bg-white/[0.04] hover:text-white"}`}><span>Глава {chapter.chapter_number}</span>{chapter.external_url && <ExternalLink className="h-3.5 w-3.5" aria-label="Внешняя глава" />}</Link>;
            })}
          </nav>
          <Link href={`/title/${titleId}`} className="m-5 flex h-12 items-center justify-center gap-2 border border-white/15 text-sm text-[#d8d3ca] hover:border-white/30 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]"><ChevronLeft className="h-4 w-4" />К странице тайтла</Link>
        </>}
      </aside>

      <main id="reader-pages" className={`min-h-screen pb-28 transition-[margin] duration-300 ${leftOpen ? "xl:ml-[310px]" : "xl:ml-16"} ${rightOpen ? "xl:mr-[324px]" : "xl:mr-16"}`}>
        <div className="mx-auto w-full max-w-[900px] bg-[#d8c4a3] sm:px-5 sm:py-5 lg:px-8 lg:py-8">
          {currentChapter?.external_url ? <ReaderState icon={<ExternalLink className="h-9 w-9" />} title="Эта глава опубликована вне MangaDex" body="У главы нет страниц в читалке. Откройте официальный источник в новой вкладке — список глав останется здесь."><a href={currentChapter.external_url} target="_blank" rel="noopener noreferrer" className="mt-8 inline-flex h-12 items-center gap-3 bg-[#b7352d] px-6 text-sm font-medium text-white hover:bg-[#c83c33] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#8e271f]">Открыть внешнюю главу<ExternalLink className="h-4 w-4" /></a></ReaderState>
          : pagesError ? <ReaderState icon={<BookOpen className="h-9 w-9" />} title="Страницы сейчас недоступны" body={pagesError}><Link href={`/title/${titleId}`} className="mt-7 inline-flex h-11 items-center border border-[#6b5e4e] px-5 text-sm font-medium hover:bg-black/5 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#8e271f]">Вернуться к главам</Link></ReaderState>
          : pages.length ? <div className="flex flex-col gap-4 sm:gap-5">{pages.map((src, index) => <figure key={src} className="min-h-[35vh] overflow-hidden bg-[#eadfc8] sm:rounded-[10px] sm:border sm:border-[#b69c76] sm:p-3 sm:shadow-[0_10px_28px_rgba(63,43,23,.18)]"><img src={src} alt={`Страница ${index + 1} из ${pages.length}`} className="block h-auto w-full" loading={index === 0 ? "eager" : "lazy"} decoding={index ? "async" : "sync"} /></figure>)}</div>
          : <ReaderState icon={<BookOpen className="h-9 w-9" />} title="В этой главе нет страниц" body="MangaDex вернул пустую главу. Вернитесь к списку и выберите другую или попробуйте обновить данные позже."><Link href={`/title/${titleId}`} className="mt-7 inline-flex h-11 items-center border border-[#6b5e4e] px-5 text-sm font-medium hover:bg-black/5">К списку глав</Link></ReaderState>}
        </div>
      </main>

      <aside className={`fixed inset-y-0 right-0 z-40 hidden border-l border-white/10 bg-[#0b0d0c] transition-[width] duration-300 xl:flex xl:flex-col ${rightOpen ? "w-[324px]" : "w-16"}`} aria-label="Информация о чтении">
        {rightOpen ? <div className="flex h-full flex-col px-6 py-7">
          <div className="flex items-start gap-4 border-b border-white/10 pb-6">{title?.cover_image && <img src={title.cover_image} alt="" className="h-32 w-20 object-cover" />}<div className="min-w-0 pt-1"><h1 className="text-2xl font-semibold leading-tight tracking-[-0.03em]">{titleName}</h1><p className="mt-3 text-sm text-[#df473d]">Название: {TITLE_LANGUAGE_LABELS[titleLanguage]}</p></div></div>
          <dl className="space-y-6 border-b border-white/10 py-7 text-sm"><div><dt className="flex items-center gap-2 text-[#89867f]"><Languages className="h-4 w-4" />Язык этой главы</dt><dd className="mt-2 text-base">{chapterLanguage}</dd><dd className="mt-1 text-xs text-[#77746f]">Задан переводом, изменить нельзя</dd></div><div><dt className="text-[#89867f]">Перевод</dt><dd className="mt-2 leading-6 text-[#d7d1c8]">{currentChapter?.translator || "Команда перевода не указана"}</dd></div></dl>
          <div className="mt-auto border-t border-white/10 pt-6"><p className="text-sm text-[#89867f]">Следующая глава</p><p className="mt-2 text-xl font-semibold">{nextChapter ? `Глава ${nextChapter.chapter_number}` : "Это последняя глава"}</p>{nextHref && <Link href={nextHref} className="mt-5 flex h-12 items-center justify-between bg-[#b7352d] px-5 text-sm font-medium hover:bg-[#c83c33] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]">Следующая глава<ChevronRight className="h-4 w-4" /></Link>}</div>
          <button onClick={() => setRightOpen(false)} className="mt-6 flex h-11 items-center justify-center gap-2 border border-white/15 text-sm text-[#b8b3aa] hover:border-white/30 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]"><PanelRightClose className="h-4 w-4" />Свернуть панель</button>
        </div> : <button onClick={() => setRightOpen(true)} className="m-auto grid h-11 w-11 place-items-center border border-white/15 text-[#aaa69f] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]" aria-label="Развернуть информацию"><Languages className="h-4 w-4" /></button>}
      </aside>

      <footer className={`fixed inset-x-0 bottom-0 z-50 h-[76px] border-t border-white/10 bg-[#090b0a]/95 px-4 transition-[left,right] xl:px-6 ${leftOpen ? "xl:left-[310px]" : "xl:left-16"} ${rightOpen ? "xl:right-[324px]" : "xl:right-16"}`}>
        <div className="mx-auto flex h-full max-w-[900px] items-center gap-4"><NavButton href={previousHref} label="Предыдущая глава"><ArrowLeft className="h-4 w-4" /></NavButton><div className="min-w-0 flex-1"><div className="mb-2 flex justify-between text-xs text-[#9b978f]"><span className="truncate">{chapterLabel} · {chapterLanguage}</span><span className="tabular-nums">{progress}%</span></div><div className="h-1 bg-white/10"><div className="h-full bg-[#d33b31] transition-[width]" style={{ width: `${progress}%` }} /></div></div><NavButton href={nextHref} label="Следующая глава"><ArrowRight className="h-4 w-4" /></NavButton></div>
      </footer>
    </div>
  );
}

function ReaderState({ icon, title, body, children }: { icon: React.ReactNode; title: string; body: string; children: React.ReactNode }) {
  return <section className="grid min-h-[70vh] place-items-center bg-[#eadfc8] px-6 text-center text-[#171513]" role="status"><div className="max-w-lg text-[#9a312a]">{icon}<h1 className="mt-6 text-3xl font-semibold tracking-[-0.03em] text-[#171513]">{title}</h1><p className="mx-auto mt-4 max-w-md leading-7 text-[#5d554a]">{body}</p>{children}</div></section>;
}

function NavButton({ href, label, children }: { href: string | null; label: string; children: React.ReactNode }) {
  return href ? <Link href={href} aria-label={label} className="grid h-11 w-11 shrink-0 place-items-center border border-white/15 hover:border-white/35 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#d33b31]">{children}</Link> : <span aria-hidden className="grid h-11 w-11 shrink-0 place-items-center border border-white/10 text-white/20">{children}</span>;
}
