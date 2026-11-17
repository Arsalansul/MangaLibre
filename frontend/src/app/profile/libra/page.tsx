"use client";

import Link from "next/link";
import { Gem } from "lucide-react";
import { useEffect, useState } from "react";
import { useQuery } from "react-query";
import { Header } from "@/components/header";
import { AvatarFrameShop } from "@/components/avatar-frame-shop";
import { LibraTopUp } from "@/components/libra-top-up";
import { fetchWallet, fetchWalletTransactions } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { localize, useUiLocale } from "@/stores/ui-locale";
import type { WalletTransaction } from "@/types/types";
import styles from "./libra.module.css";

const PAGE_SIZE = 20;

function libraAmount(value: number, locale: "ru" | "en") {
  if (locale === "en") return `${value} Libra`;
  const mod100 = value % 100;
  const mod10 = value % 10;
  const noun = mod100 >= 11 && mod100 <= 14 ? "либр" : mod10 === 1 ? "либра" : mod10 >= 2 && mod10 <= 4 ? "либры" : "либр";
  return `${value} ${noun}`;
}

export default function LibraPage() {
  const { isAuthenticated, loadFromStorage } = useAuth();
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [visible, setVisible] = useState(PAGE_SIZE);

  useEffect(() => { loadFromStorage(); }, [loadFromStorage]);

  const wallet = useQuery(["libra-wallet"], fetchWallet, { enabled: isAuthenticated });
  const history = useQuery(
    ["libra-transactions", visible],
    () => fetchWalletTransactions(0, visible),
    { enabled: isAuthenticated, keepPreviousData: true },
  );

  const describe = (item: WalletTransaction) => {
    if (item.kind === "reading_reward") {
      const chapter = item.details.chapter_number ?? item.reference_id;
      return l(`Завершена глава ${chapter}`, `Completed chapter ${chapter}`);
    }
    const labels: Partial<Record<WalletTransaction["kind"], [string, string]>> = {
      payment: ["Покупка Либр", "Libra payment"],
      purchase: ["Покупка в магазине", "Store purchase"],
      refund: ["Возврат Либр", "Libra refund"],
      bonus: ["Бонус", "Bonus"],
      adjustment: ["Корректировка", "Adjustment"],
    };
    const label = labels[item.kind];
    return label ? l(label[0], label[1]) : l("Операция с Либрами", "Libra activity");
  };

  return <div className="min-h-screen"><Header /><main className={styles.page}>
    <Link className={styles.back} href={isAuthenticated ? "/profile" : "/catalog"}>← {isAuthenticated ? l("Профиль", "Profile") : l("Каталог", "Catalog")}</Link>
    <header className={styles.hero}>
      <div><span className={styles.eyebrow}>{l("Внутренняя валюта MangaLibre", "MangaLibre internal currency")}</span><h1>{l("Либры", "Libra")}</h1><p>{l("Завершайте главы и собирайте Либры для будущих карточек и оформления профиля.", "Complete chapters and collect Libra for future cards and profile customization.")}</p></div>
      <div className={styles.balance} aria-live="polite"><Gem aria-hidden /><span>{isAuthenticated ? l("Баланс", "Balance") : l("Личный кошелёк", "Personal wallet")}</span>{isAuthenticated ? <><strong>{wallet.isLoading ? "…" : wallet.isError ? "—" : wallet.data?.balance ?? 0}</strong><small>{l("Либры", "Libra")}</small>{wallet.isError && <button type="button" onClick={() => wallet.refetch()}>{l("Не удалось загрузить · Повторить", "Could not load · Try again")}</button>}</> : <><Link className={styles.balanceLogin} href="/login?next=%2Fprofile%2Flibra">{l("Войти", "Sign in")} →</Link><small>{l("для покупки и истории", "to buy and view activity")}</small></>}</div>
    </header>

    {wallet.data?.rewards_enabled && <section className={styles.allowance} aria-label={l("Дневной лимит", "Daily allowance")}><span>{l("Сегодня начислено", "Earned today")}</span><strong>{libraAmount(wallet.data.daily_earned, locale)} / {libraAmount(wallet.data.daily_limit, locale)}</strong><div><i style={{ width: `${Math.min(100, wallet.data.daily_earned / wallet.data.daily_limit * 100)}%` }} /></div><small>{l("Лимит обновляется по UTC", "The allowance resets on UTC")}</small></section>}

    <LibraTopUp isAuthenticated={isAuthenticated} />
    <AvatarFrameShop />
    {isAuthenticated && <section className={styles.history} aria-labelledby="libra-history-title">
      <div className={styles.heading}><div><span className={styles.eyebrow}>{l("Читательский журнал", "Reader ledger")}</span><h2 id="libra-history-title">{l("История операций", "Activity")}</h2></div><p>{l("Каждое начисление сохраняется отдельно.", "Every reward is recorded separately.")}</p></div>
      {history.isLoading && !history.data ? <div className={styles.loading} role="status" aria-label={l("Загружаем историю", "Loading activity")}>{[0, 1, 2, 3].map((item) => <span key={item} />)}</div>
      : history.isError || !history.data ? <div className={styles.state} role="alert"><strong>{l("Не удалось загрузить историю", "Could not load activity")}</strong><button className="btn btn-secondary" onClick={() => history.refetch()}>{l("Повторить", "Try again")}</button></div>
      : history.data.items.length === 0 ? <div className={styles.state}><strong>{l("Пока нет операций", "No activity yet")}</strong><p>{l("Завершайте новые главы до последней страницы. До дневного лимита первое завершение каждой главы приносит Либры.", "Reach the last page of new chapters. Their first completion earns Libra until the daily allowance is reached.")}</p><Link href="/library">{l("Продолжить чтение", "Continue reading")} →</Link></div>
      : <><ol className={styles.list}>{history.data.items.map((item) => <li key={item.id}><div><strong>{describe(item)}</strong>{item.details.title && <span title={item.details.title}>{item.details.title}</span>}<time dateTime={item.created_at}>{new Intl.DateTimeFormat(locale === "ru" ? "ru-RU" : "en-US", { dateStyle: "medium", timeStyle: "short" }).format(new Date(item.created_at))}</time></div><div className={styles.amount}><strong>{item.amount > 0 ? "+" : ""}{libraAmount(item.amount, locale)}</strong><span>{l("Баланс", "Balance")}: {libraAmount(item.balance_after, locale)}</span></div></li>)}</ol>{history.data.total > history.data.items.length && <button className={`btn btn-secondary ${styles.more}`} onClick={() => setVisible((value) => value + PAGE_SIZE)} disabled={history.isFetching}>{history.isFetching ? l("Загружаем…", "Loading…") : l("Показать ещё", "Show more")}</button>}</>}
    </section>}
  </main></div>;
}
