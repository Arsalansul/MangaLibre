"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useQuery } from "react-query";
import { ArrowLeft, ArrowRight, BookOpen } from "lucide-react";
import { Header } from "@/components/header";
import { FramedAvatar } from "@/components/framed-avatar";
import { fetchFriendComparison } from "@/lib/api";
import { localize, useUiLocale } from "@/stores/ui-locale";
import type { FriendComparisonSide, FriendSnapshot } from "@/types/types";
import styles from "./compare.module.css";

function Face({ side }: { side: FriendComparisonSide }) {
  return <FramedAvatar className={styles.face} src={side.user.avatar}
    fallback={side.user.username[0]?.toUpperCase() ?? "?"} frame={side.user.avatar_frame} />;
}

export default function FriendComparisonPage() {
  const params = useParams<{ username: string }>();
  const username = decodeURIComponent(params.username);
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const query = useQuery(["friend-comparison", username], () => fetchFriendComparison(username), { retry: false });
  const n = (value: number | null, digits = 0) => value == null ? l("Скрыто", "Hidden") : new Intl.NumberFormat(locale === "ru" ? "ru-RU" : "en-US", { maximumFractionDigits: digits }).format(value);

  if (query.isLoading) return <div className="min-h-screen"><Header /><main className={styles.page}><div className={styles.loading} role="status" aria-label={l("Сравниваем профили", "Comparing profiles")} /></main></div>;
  if (query.isError || !query.data) return <div className="min-h-screen"><Header /><main className={`${styles.page} ${styles.error}`}><h1>{l("Сравнение недоступно", "Comparison unavailable")}</h1><p>{l("Проверьте, что вы всё ещё друзья, и попробуйте снова.", "Check that you are still friends and try again.")}</p><button className="btn btn-secondary" onClick={() => query.refetch()}>{l("Повторить", "Try again")}</button><Link href="/friends">{l("Вернуться к друзьям", "Back to friends")}</Link></main></div>;

  const { me, friend, shared_titles, shared_genres } = query.data;
  const metrics: Array<{ label: string; key: keyof FriendSnapshot; digits?: number }> = [
    { label: l("Прочитано глав", "Chapters read"), key: "chapters_read" },
    { label: l("Тайтлов в библиотеке", "Titles in library"), key: "titles_in_library" },
    { label: l("Средняя оценка", "Average rating"), key: "average_rating", digits: 1 },
  ];
  return <div className="min-h-screen"><Header /><main className={styles.page}>
    <Link className={styles.back} href="/friends"><ArrowLeft aria-hidden="true" />{l("Читательский круг", "Reading circle")}</Link>
    <header><h1>{l("Сверить полки", "Compare shelves")}</h1><p>{l("Не соревнование, а способ заметить общие истории и разные читательские привычки.", "Not a contest—a way to notice shared stories and different reading habits.")}</p></header>
    <section className={styles.people} aria-label={l("Участники сравнения", "Readers being compared")}><div><Face side={me} /><strong>{me.user.username}</strong><small>{l("Вы", "You")}</small></div><i aria-hidden="true" /><div>{friend.user.is_public ? <Link className={styles.personLink} href={`/user/${encodeURIComponent(friend.user.username)}`}><Face side={friend} /><strong>{friend.user.username}</strong></Link> : <><Face side={friend} /><strong>{friend.user.username}</strong></>}<small>{l("Ваш друг", "Your friend")}</small><nav>{friend.user.is_public && <Link href={`/user/${encodeURIComponent(friend.user.username)}`}>{l("Профиль", "Profile")} <ArrowRight aria-hidden="true" /></Link>}{friend.user.can_view_library && <Link href={`/user/${encodeURIComponent(friend.user.username)}/library`}><BookOpen aria-hidden="true" />{l("Библиотека", "Library")}</Link>}</nav></div></section>
    <section className={styles.shared} aria-labelledby="shared-title"><div><h2 id="shared-title">{l("Общая полка", "Shared shelf")}</h2><strong>{n(shared_titles)}</strong><p>{shared_titles == null ? l("Пересечение скрыто настройками приватности", "Shared titles are hidden by privacy settings") : l("тайтлов есть в обеих библиотеках", "titles appear in both libraries")}</p></div><div><h2>{l("Общие жанры", "Shared genres")}</h2>{shared_genres == null ? <p>{l("Жанры скрыты настройками приватности", "Genres are hidden by privacy settings")}</p> : shared_genres.length ? <ul>{shared_genres.map((genre) => <li key={genre}>{genre}</li>)}</ul> : <p>{l("Явных пересечений пока нет — тем интереснее рекомендации.", "No clear overlap yet—that makes recommendations more interesting.")}</p>}</div></section>
    <section className={styles.table} aria-label={l("Сравнение статистики", "Statistics comparison")}>
      <div className={styles.tableHead}><span>{me.user.username}</span><h2>{l("Читательский ритм", "Reading rhythm")}</h2><span>{friend.user.username}</span></div>
      {metrics.map(({ label, key, digits }) => <div className={styles.metric} key={key}><strong>{n(me.snapshot?.[key] as number | null, digits)}</strong><span>{label}</span><strong>{n(friend.snapshot?.[key] as number | null, digits)}</strong></div>)}
      <div className={styles.metric}><strong>{me.snapshot?.favorite_genre ?? l("Скрыто", "Hidden")}</strong><span>{l("Любимый жанр", "Favorite genre")}</span><strong>{friend.snapshot?.favorite_genre ?? l("Скрыто", "Hidden")}</strong></div>
    </section>
    <p className={styles.privacy}>{l("«Скрыто» означает, что читатель не публикует этот раздел. Дружба не меняет настройки приватности.", "Hidden means that reader does not share the section. Friendship never overrides privacy settings.")}</p>
  </main></div>;
}
