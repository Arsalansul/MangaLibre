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

export function YandexTitleAd() {
  const queued = useRef(false);
  const [mode, setMode] = useState<"checking" | "preview" | "live">("checking");

  useEffect(() => {
    const local = ["localhost", "127.0.0.1"].includes(window.location.hostname);
    if (local || !TITLE_BLOCK_ID) {
      setMode("preview");
      return;
    }

    setMode("live");
    if (queued.current) return;

    queued.current = true;
    window.yaContextCb = window.yaContextCb ?? [];
    window.yaContextCb.push(() => {
      window.Ya?.Context.AdvManager.render({
        blockId: TITLE_BLOCK_ID,
        renderTo: `yandex_rtb_${TITLE_BLOCK_ID}`,
      });
    });
  }, []);

  if (mode === "preview") {
    return (
      <aside className={styles.preview} aria-label="Предпросмотр рекламного места">
        <span>Локальный предпросмотр</span>
        <strong>Адаптивный баннер РСЯ</strong>
        <small>На рабочем сайте здесь появится реклама</small>
      </aside>
    );
  }

  if (mode === "checking") return <aside className={styles.slot} aria-label="Реклама" />;

  return (
    <aside className={styles.slot} aria-label="Реклама">
      <Script src="https://yandex.ru/ads/system/context.js" strategy="afterInteractive" />
      <div id={`yandex_rtb_${TITLE_BLOCK_ID}`} />
    </aside>
  );
}
