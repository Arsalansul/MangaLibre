"use client";

import Script from "next/script";
import { useEffect, useRef, useState } from "react";
import styles from "./yandex-ad.module.css";

type YandexRenderOptions = {
  blockId: string;
  renderTo: string;
};

declare global {
  interface Window {
    yaContextCb?: Array<() => void>;
    Ya?: {
      Context: {
        AdvManager: {
          render: (options: YandexRenderOptions) => void;
        };
      };
    };
  }
}

const TITLE_BLOCK_ID = process.env.NEXT_PUBLIC_YANDEX_RTB_TITLE_BLOCK_ID?.trim();

interface YandexAdProps {
  blockId?: string;
  placement: "title" | "reader";
  previewLabel: string;
  lazy?: boolean;
}

export function YandexAd({ blockId, placement, previewLabel, lazy = false }: YandexAdProps) {
  const queued = useRef(false);
  const slotRef = useRef<HTMLElement | null>(null);
  const [mode, setMode] = useState<"checking" | "preview" | "waiting" | "live" | "disabled">("checking");

  useEffect(() => {
    const local = ["localhost", "127.0.0.1"].includes(window.location.hostname);
    if (local) {
      setMode("preview");
      return;
    }
    if (!blockId) {
      setMode("disabled");
      return;
    }

    setMode(lazy ? "waiting" : "live");
  }, [blockId, lazy]);

  useEffect(() => {
    if (mode !== "waiting" || !slotRef.current) return;
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (!entry.isIntersecting) return;
        setMode("live");
        observer.disconnect();
      },
      { rootMargin: "800px 0px" },
    );
    observer.observe(slotRef.current);
    return () => observer.disconnect();
  }, [mode]);

  useEffect(() => {
    if (mode !== "live" || !blockId || queued.current) return;
    queued.current = true;
    window.yaContextCb = window.yaContextCb ?? [];
    window.yaContextCb.push(() => {
      window.Ya?.Context.AdvManager.render({
        blockId,
        renderTo: `yandex_rtb_${blockId}`,
      });
    });
  }, [blockId, mode]);

  if (mode === "preview") {
    return (
      <aside className={`${styles.preview} ${styles[placement]}`} aria-label={`Предпросмотр рекламного места: ${previewLabel}`}>
        <span>Локальный предпросмотр</span>
        <strong>Адаптивный баннер РСЯ</strong>
        <small>{previewLabel}</small>
      </aside>
    );
  }

  if (mode === "disabled") return null;

  if (mode === "checking" || mode === "waiting") {
    return <aside ref={slotRef} className={`${styles.slot} ${styles[placement]}`} aria-label="Реклама" />;
  }

  return (
    <aside ref={slotRef} className={`${styles.slot} ${styles[placement]}`} aria-label="Реклама">
      <Script src="https://yandex.ru/ads/system/context.js" strategy="afterInteractive" />
      <div id={`yandex_rtb_${blockId}`} />
    </aside>
  );
}

export function YandexTitleAd() {
  return <YandexAd blockId={TITLE_BLOCK_ID} placement="title" previewLabel="Страница тайтла" />;
}
