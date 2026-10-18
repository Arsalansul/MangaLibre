"use client";

import { ExternalLink } from "lucide-react";
import { Header } from "@/components/header";
import { getSupportConfig } from "@/lib/support";
import { localize, useUiLocale } from "@/stores/ui-locale";
import styles from "@/components/support.module.css";

export default function SupportPage() {
  const support = getSupportConfig();
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);

  return <div className="min-h-screen">
    <Header />
    <main className={styles.page}>
      <header className={styles.pageHeader}>
        <span className={styles.eyebrow}>{l("Поддержка проекта", "Project support")}</span>
        <h1>{l("Помогите библиотеке расти", "Help the library grow")}</h1>
        <p>{l("MangaLibre остаётся доступной всем читателям. Добровольная поддержка помогает оплачивать инфраструктуру и продолжать работу над проектом.", "MangaLibre remains available to every reader. Voluntary support helps cover infrastructure and continued development.")}</p>
      </header>

      <section className={styles.sheet} aria-label={l("Как поддержать MangaLibre", "How to support MangaLibre")}>
        <div className={styles.paper}>
          <span className={styles.folio} aria-hidden="true">ML / 01</span>
          <h2>{l("На что идёт поддержка", "What support covers")}</h2>
          <ul>
            <li><span>01</span>{l("Серверы и хранение изображений", "Servers and image storage")}</li>
            <li><span>02</span>{l("Надёжность источников", "Source reliability")}</li>
            <li><span>03</span>{l("Улучшение каталога и читалки", "Catalogue and reader improvements")}</li>
          </ul>
          <p>{l("Поддержка не открывает особый контент и не влияет на доступ к каталогу.", "Support does not unlock special content or affect catalogue access.")}</p>
        </div>
        <div className={styles.details}>
          {support ? <>
            <span className={styles.provider}>{l("Выбранный сервис", "Selected provider")} · {support.providerLabel}</span>
            <h2>{l("Поддержать MangaLibre", "Support MangaLibre")}</h2>
            <p>{l("Сумму и способ оплаты вы выберете на стороне платёжного сервиса.", "You will choose the amount and payment method on the provider's website.")}</p>
            <a className={styles.externalAction} href={support.url} target="_blank" rel="noopener noreferrer">
              {l(`Перейти в ${support.providerLabel}`, `Continue to ${support.providerLabel}`)} <ExternalLink aria-hidden="true" />
            </a>
            <small className={styles.note}>{l("Это добровольная безвозмездная поддержка проекта.", "This is voluntary support with no purchase or reward attached.")}</small>
          </> : <>
            <span className={`${styles.provider} ${styles.providerMuted}`}>{l("Настройка поддержки", "Support setup")}</span>
            <h2>{l("Платёжный сервис ещё не выбран", "A payment provider has not been selected yet")}</h2>
            <p>{l("Мы готовим удобный способ поддержки. Чтение и остальные функции MangaLibre работают как обычно.", "We are preparing a convenient way to contribute. Reading and all other MangaLibre features continue to work as usual.")}</p>
          </>}
        </div>
      </section>
    </main>
  </div>;
}
