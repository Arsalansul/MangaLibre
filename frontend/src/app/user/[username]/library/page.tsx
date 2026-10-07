"use client";

import Link from "next/link";
import axios from "axios";
import { useParams, useSearchParams } from "next/navigation";
import { useQuery } from "react-query";
import { ArrowLeft, ArrowRight } from "lucide-react";
import { Header } from "@/components/header";
import { fetchPublicLibrary } from "@/lib/api";
import { localize, useUiLocale } from "@/stores/ui-locale";
import { LIBRARY_STATUS_LABELS, LibraryStatus } from "@/types/types";
import styles from "./public-library.module.css";

const STATUSES: LibraryStatus[] = ["reading", "completed", "on_hold", "dropped", "plan_to_read"];
const STATUS_EN: Record<LibraryStatus, string> = { reading: "Reading", completed: "Completed", on_hold: "On hold", dropped: "Dropped", plan_to_read: "Plan to read" };

export default function PublicLibraryPage() {
  const params = useParams<{ username: string }>();
  const searchParams = useSearchParams();
  const username = decodeURIComponent(params.username);
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const requestedStatus = searchParams.get("status");
  const status = STATUSES.includes(requestedStatus as LibraryStatus) ? requestedStatus as LibraryStatus : undefined;
  const requestedPage = Number(searchParams.get("page") || 1);
  const page = Number.isSafeInteger(requestedPage) && requestedPage > 0 ? requestedPage : 1;
  const query = useQuery(["public-library", username, status, page], () => fetchPublicLibrary(username, { status_filter: status, page, page_size: 24 }), { retry: false, keepPreviousData: true });
  const href = (nextStatus?: LibraryStatus, nextPage = 1) => {
    const query = new URLSearchParams();
    if (nextStatus) query.set("status", nextStatus);
    if (nextPage > 1) query.set("page", String(nextPage));
    return `/user/${encodeURIComponent(username)}/library${query.size ? `?${query}` : ""}`;
  };

  if (query.isLoading) return <div className="min-h-screen"><Header /><main className={styles.page}><div className={styles.loading} role="status" aria-label={l("Загружаем библиотеку", "Loading library")} /></main></div>;
  if (query.isError || !query.data) {
    const notFound = axios.isAxiosError(query.error) && query.error.response?.status === 404;
    return <div className="min-h-screen"><Header /><main className={`${styles.page} ${styles.unavailable}`}><span>{notFound ? "404" : l("Ошибка", "Error")}</span><h1>{notFound ? l("Библиотека недоступна", "Library unavailable") : l("Не удалось загрузить библиотеку", "Could not load the library")}</h1><p>{notFound ? l("Читатель не публикует библиотеку или профиль больше недоступен.", "This reader does not share their library, or the profile is no longer available.") : l("Проверьте соединение и попробуйте ещё раз.", "Check your connection and try again.")}</p>{notFound ? <Link href={`/user/${encodeURIComponent(username)}`}>{l("Вернуться в профиль", "Back to profile")} <ArrowRight aria-hidden="true" /></Link> : <button className="btn btn-secondary" onClick={() => query.refetch()}>{l("Повторить", "Try again")}</button>}</main></div>;
  }

  const data = query.data;
  const pages = Math.max(1, Math.ceil(data.total / data.page_size));
  return <div className="min-h-screen"><Header /><main className={styles.page}>
    <Link className={styles.back} href={`/user/${encodeURIComponent(username)}`}><ArrowLeft aria-hidden="true" />{l("Профиль читателя", "Reader profile")}</Link>
    <header><h1>{l(`Библиотека ${data.username}`, `${data.username}'s library`)}</h1><p>{l("Полка, которой читатель решил поделиться.", "A shelf this reader chose to share.")}</p></header>
    <nav className={styles.filters} aria-label={l("Статус чтения", "Reading status")}>
      <Link className={!status ? styles.active : ""} href={href()} aria-current={!status ? "page" : undefined}>{l("Все", "All")} <span>{Object.values(data.status_counts).reduce((sum, value) => sum + value, 0)}</span></Link>
      {STATUSES.map((item) => <Link key={item} className={status === item ? styles.active : ""} href={href(item)} aria-current={status === item ? "page" : undefined}>{locale === "en" ? STATUS_EN[item] : LIBRARY_STATUS_LABELS[item]} <span>{data.status_counts[item]}</span></Link>)}
    </nav>
    {data.items.length ? <section className={styles.grid} aria-label={l("Тайтлы в библиотеке", "Library titles")}>{data.items.map(({ title, status: itemStatus }) => <article key={title.id}><Link href={`/title/${title.id}`}><span className={styles.cover}>{title.cover_image ? <img src={title.cover_image} alt="" /> : <i aria-hidden="true">{title.title[0]?.toUpperCase()}</i>}</span><strong>{title.title}</strong></Link><p>{locale === "en" ? STATUS_EN[itemStatus] : LIBRARY_STATUS_LABELS[itemStatus]}{title.year ? ` · ${title.year}` : ""}</p></article>)}</section>
    : <section className={styles.empty}><h2>{l("На этой полке пока пусто", "This shelf is empty")}</h2><p>{status ? l("У читателя нет тайтлов с выбранным статусом.", "This reader has no titles with this status.") : l("Публичных тайтлов пока нет.", "There are no public titles yet.")}</p></section>}
    {pages > 1 && <nav className={styles.pagination} aria-label={l("Страницы библиотеки", "Library pages")}><span>{l(`Страница ${data.page} из ${pages}`, `Page ${data.page} of ${pages}`)}</span><div>{data.page > 1 && <Link href={href(status, data.page - 1)}>{l("Назад", "Previous")}</Link>}{data.page < pages && <Link href={href(status, data.page + 1)}>{l("Дальше", "Next")}</Link>}</div></nav>}
  </main></div>;
}
