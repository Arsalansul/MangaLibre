"use client";

import Link from "next/link";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "react-query";
import { Bell, BookOpen, CheckCheck, Megaphone } from "lucide-react";

import { Header } from "@/components/header";
import { fetchNotifications, markAllNotificationsRead, markNotificationRead } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { getLocalizedTitle } from "@/lib/title-language";
import { localize, useUiLocale } from "@/stores/ui-locale";
import type { NotificationItem } from "@/types/types";
import styles from "./notifications.module.css";

type Filter = "all" | NotificationItem["kind"];

function NotificationVisual({ item }: { item: NotificationItem }) {
  const [failed, setFailed] = useState(false);
  if (item.title_data?.cover_image && !failed) {
    return <img src={item.title_data.cover_image} alt="" onError={() => setFailed(true)} />;
  }
  return item.kind === "site_update" ? <Megaphone aria-hidden /> : <BookOpen aria-hidden />;
}

export default function NotificationsPage() {
  const { isAuthenticated } = useAuth();
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const client = useQueryClient();
  const [filter, setFilter] = useState<Filter>("all");
  const query = useQuery(["notifications"], fetchNotifications, { enabled: isAuthenticated, retry: false });
  const refresh = () => client.invalidateQueries(["notifications"]);
  const readOne = useMutation(markNotificationRead, { onSuccess: refresh });
  const readAll = useMutation(markAllNotificationsRead, { onSuccess: refresh });

  if (!isAuthenticated) {
    return <div className="min-h-screen"><Header /><main className={styles.page}><section className={styles.empty}><Bell aria-hidden /><h1>{l("Ваши уведомления", "Your notifications")}</h1><p>{l("Войдите, чтобы следить за новыми главами из своей библиотеки.", "Sign in to follow new chapters from your library.")}</p><Link className="btn btn-primary" href="/login?next=%2Fnotifications">{l("Войти", "Sign in")}</Link></section></main></div>;
  }

  const items = (query.data?.items ?? []).filter((item) => filter === "all" || item.kind === filter);
  const dateLocale = locale === "ru" ? "ru-RU" : "en-US";

  return <div className="min-h-screen"><Header /><main className={styles.page}>
    <header className={styles.heading}><div><span>{l("Личный журнал", "Personal ledger")}</span><h1>{l("Уведомления", "Notifications")}</h1><p>{l("Свежие главы из списка «Читаю» и важные изменения MangaLibre.", "Fresh chapters from Reading and important MangaLibre updates.")}</p></div>{(query.data?.unread_count ?? 0) > 0 && <button type="button" className="btn btn-secondary" disabled={readAll.isLoading} onClick={() => readAll.mutate()}><CheckCheck aria-hidden />{l("Прочитать всё", "Mark all read")}</button>}</header>
    <nav className={styles.filters} aria-label={l("Фильтр уведомлений", "Notification filter")}>
      {([ ["all", l("Все", "All")], ["new_chapters", l("Новые главы", "New chapters")], ["site_update", l("Обновления сайта", "Site updates")] ] as [Filter, string][]).map(([value, label]) => <button key={value} type="button" aria-pressed={filter === value} onClick={() => setFilter(value)}>{label}</button>)}
    </nav>
    {query.isLoading ? <div className={styles.state}>{l("Собираем уведомления…", "Loading notifications…")}</div> : query.isError ? <div className={styles.state}><p>{l("Не удалось загрузить уведомления.", "Could not load notifications.")}</p><button className="btn btn-secondary" onClick={() => query.refetch()}>{l("Повторить", "Try again")}</button></div> : !items.length ? <section className={styles.empty}><Bell aria-hidden /><h2>{filter === "new_chapters" ? l("Новых глав пока нет", "No new chapters yet") : filter === "site_update" ? l("Все обновления прочитаны", "All updates are read") : l("Здесь пока тихо", "Nothing here yet")}</h2><p>{l("Добавьте тайтл в «Читаю» — свежие главы появятся здесь.", "Add a title to Reading and fresh chapters will appear here.")}</p><Link href="/catalog">{l("Перейти в каталог", "Browse catalog")} →</Link></section> : <ol className={styles.list}>{items.map((item) => <li key={item.id} data-read={item.is_read}>
      <Link href={item.href} className={styles.item} onClick={() => { if (!item.is_read) readOne.mutate(item.id); }}>
        <div className={styles.visual}><NotificationVisual item={item} /></div>
        <div className={styles.copy}><div><span>{item.kind === "new_chapters" ? l("Новые главы", "New chapters") : "MangaLibre"}</span>{!item.is_read && <i>{l("Новое", "New")}</i>}</div><h2>{item.title_data ? getLocalizedTitle(item.title_data, locale) : item.title}</h2><p>{item.kind === "new_chapters" ? item.count === 1 ? l(`Новая глава ${item.first_chapter_number}`, `New chapter ${item.first_chapter_number}`) : l(`Новых глав: ${item.count} · Последняя: ${item.latest_chapter_number}`, `New chapters: ${item.count} · Latest: ${item.latest_chapter_number}`) : item.message}</p><time dateTime={item.created_at}>{new Intl.DateTimeFormat(dateLocale, { day: "numeric", month: "long", year: "numeric" }).format(new Date(item.created_at))}</time></div>
      </Link>
      {!item.is_read && <button type="button" className={styles.read} disabled={readOne.isLoading} onClick={() => readOne.mutate(item.id)}>{l("Отметить прочитанным", "Mark as read")}</button>}
    </li>)}</ol>}
  </main></div>;
}
