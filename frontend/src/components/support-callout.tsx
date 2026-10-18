"use client";

import Link from "next/link";
import { localize, useUiLocale } from "@/stores/ui-locale";
import styles from "./support.module.css";

export function SupportCallout() {
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);

  return (
    <section className={styles.callout} aria-labelledby="support-callout-title">
      <div className={styles.calloutCopy}>
        <span>{l("Поддержка · читателями", "Supported · by readers")}</span>
        <h2 id="support-callout-title">{l("Помогите библиотеке оставаться открытой", "Help keep the library open")}</h2>
        <p>{l("Добровольная поддержка идёт на серверы и развитие MangaLibre. Каталог и чтение остаются доступными всем.", "Voluntary support goes towards servers and MangaLibre development. The catalogue and reader remain open to everyone.")}</p>
      </div>
      <Link href="/support" className={styles.calloutAction}>
        {l("Подробнее", "Learn more")} <span aria-hidden="true">→</span>
      </Link>
    </section>
  );
}
