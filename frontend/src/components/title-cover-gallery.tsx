"use client";

import * as Dialog from "@radix-ui/react-dialog";
import { ChevronLeft, ChevronRight, Expand, X } from "lucide-react";
import {
  useEffect, useMemo, useRef, useState,
  type FocusEvent, type KeyboardEvent, type MouseEvent, type PointerEvent,
} from "react";
import { localize, useUiLocale } from "@/stores/ui-locale";
import type { TitleArtwork } from "@/types/types";

const PLACEHOLDER = "https://placehold.co/400x560/1e1e2e/f97316?text=No+Cover";
const AUTOPLAY_DELAY_MS = 2800;
const SWIPE_THRESHOLD_PX = 40;

export function TitleCoverGallery({ title, titleKey, primaryCover, artworks = [] }: {
  title: string;
  titleKey: number | string;
  primaryCover: string | null;
  artworks?: TitleArtwork[];
}) {
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const images = useMemo(() => {
    const urls = [
      primaryCover,
      ...artworks
        .filter((artwork) => artwork.kind === "poster")
        .sort((left, right) => left.sort_order - right.sort_order || left.id - right.id)
        .map((artwork) => artwork.image_url),
    ].filter((url): url is string => Boolean(url?.trim()));
    return Array.from(new Set(urls.length ? urls : [PLACEHOLDER]));
  }, [artworks, primaryCover]);
  const [index, setIndex] = useState(0);
  const [paused, setPaused] = useState(false);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [reduceMotion, setReduceMotion] = useState(false);
  const [pageVisible, setPageVisible] = useState(true);
  const gestureStart = useRef<{ x: number; y: number; pointerId: number } | null>(null);
  const suppressClick = useRef(false);
  const multiple = images.length > 1;

  useEffect(() => setIndex(0), [titleKey]);
  useEffect(() => {
    const media = window.matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => setReduceMotion(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  useEffect(() => {
    const update = () => setPageVisible(document.visibilityState === "visible");
    update();
    document.addEventListener("visibilitychange", update);
    return () => document.removeEventListener("visibilitychange", update);
  }, []);
  useEffect(() => {
    if (!multiple || paused || dialogOpen || reduceMotion || !pageVisible) return;
    const timer = window.setTimeout(() => setIndex((current) => (current + 1) % images.length), AUTOPLAY_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [dialogOpen, images.length, index, multiple, pageVisible, paused, reduceMotion]);
  useEffect(() => {
    if (!multiple) return;
    const nextImage = new Image();
    nextImage.src = images[(index + 1) % images.length];
  }, [images, index, multiple]);

  const move = (step: number) => setIndex((current) => (current + step + images.length) % images.length);
  const handleKeys = (event: KeyboardEvent) => {
    if (!multiple) return;
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      event.preventDefault();
      move(event.key === "ArrowLeft" ? -1 : 1);
    }
  };
  const handleBlur = (event: FocusEvent<HTMLDivElement>) => {
    if (!event.currentTarget.contains(event.relatedTarget)) setPaused(false);
  };
  const handlePointerDown = (event: PointerEvent<HTMLButtonElement>) => {
    gestureStart.current = { x: event.clientX, y: event.clientY, pointerId: event.pointerId };
    suppressClick.current = false;
    event.currentTarget.setPointerCapture(event.pointerId);
  };
  const handlePointerUp = (event: PointerEvent<HTMLButtonElement>) => {
    const start = gestureStart.current;
    gestureStart.current = null;
    if (!start || start.pointerId !== event.pointerId) return;
    const deltaX = event.clientX - start.x;
    const deltaY = event.clientY - start.y;
    if (Math.abs(deltaX) >= SWIPE_THRESHOLD_PX && Math.abs(deltaX) > Math.abs(deltaY)) {
      suppressClick.current = true;
      move(deltaX < 0 ? 1 : -1);
    }
  };
  const handleImageClick = (event: MouseEvent<HTMLButtonElement>) => {
    if (suppressClick.current) {
      suppressClick.current = false;
      event.preventDefault();
      return;
    }
    if (multiple) move(1);
  };
  const posterAlt = l(`Обложка «${title}»`, `Cover for “${title}”`);
  const position = l(`Обложка ${index + 1} из ${images.length}`, `Cover ${index + 1} of ${images.length}`);

  return <Dialog.Root open={dialogOpen} onOpenChange={setDialogOpen}>
    <div
      className="group relative w-48 flex-shrink-0 self-start border border-border bg-muted sm:w-64"
      onMouseEnter={() => setPaused(true)} onMouseLeave={() => setPaused(false)}
      onFocusCapture={() => setPaused(true)} onBlurCapture={handleBlur} onKeyDown={handleKeys}
    >
      <Dialog.Trigger asChild>
        <button type="button" className="relative block aspect-[2/3] w-full overflow-hidden text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary" aria-label={l(`Увеличить. ${position}`, `Enlarge. ${position}`)}>
          <img key={images[index]} src={images[index]} alt={posterAlt} className="h-full w-full animate-in object-cover fade-in duration-200 motion-reduce:animate-none" />
          <span className="absolute right-2 top-2 grid min-h-11 min-w-11 place-items-center border border-white/30 bg-background/85 text-foreground opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100 motion-reduce:transition-none"><Expand aria-hidden="true" className="h-4 w-4" /></span>
        </button>
      </Dialog.Trigger>
    </div>
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-50 bg-background/95 data-[state=open]:animate-in data-[state=closed]:animate-out motion-reduce:animate-none" />
      <Dialog.Content className="fixed inset-0 z-50 grid place-items-center p-4 sm:p-8" aria-describedby={undefined} onKeyDown={handleKeys} onClick={(event) => { if (event.target === event.currentTarget) setDialogOpen(false); }}>
        <Dialog.Title className="sr-only">{l(`Обложки «${title}»`, `Covers for “${title}”`)}</Dialog.Title>
        <div className="relative max-h-[calc(100dvh-2rem)] max-w-[min(92vw,52rem)] sm:max-h-[calc(100dvh-4rem)]">
          <button type="button" className="block max-h-[inherit] max-w-[inherit] touch-pan-y focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary" onClick={handleImageClick} onPointerDown={handlePointerDown} onPointerUp={handlePointerUp} onPointerCancel={() => { gestureStart.current = null; }} aria-label={multiple ? l("Следующая обложка", "Next cover") : posterAlt}>
            <img key={images[index]} src={images[index]} alt={posterAlt} draggable={false} className="max-h-[inherit] max-w-[inherit] animate-in border border-border object-contain fade-in duration-200 motion-reduce:animate-none" />
          </button>
          <Dialog.Close className="absolute right-2 top-2 grid min-h-11 min-w-11 place-items-center border border-white/25 bg-background/90 text-foreground hover:border-white/55" aria-label={l("Закрыть", "Close")}><X aria-hidden="true" className="h-5 w-5" /></Dialog.Close>
          {multiple && <>
            <button type="button" onClick={() => move(-1)} className="absolute left-3 top-1/2 hidden min-h-11 min-w-11 -translate-y-1/2 place-items-center border border-white/25 bg-background/90 text-foreground hover:border-white/55 sm:grid" aria-label={l("Предыдущая обложка", "Previous cover")}><ChevronLeft aria-hidden="true" className="h-6 w-6" /></button>
            <button type="button" onClick={() => move(1)} className="absolute right-3 top-1/2 hidden min-h-11 min-w-11 -translate-y-1/2 place-items-center border border-white/25 bg-background/90 text-foreground hover:border-white/55 sm:grid" aria-label={l("Следующая обложка", "Next cover")}><ChevronRight aria-hidden="true" className="h-6 w-6" /></button>
          </>}
        </div>
        <p className="sr-only" aria-live="polite">{position}</p>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
