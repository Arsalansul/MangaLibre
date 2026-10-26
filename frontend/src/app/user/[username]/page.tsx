"use client";

import { useParams } from "next/navigation";
import { useQuery } from "react-query";
import Link from "next/link";
import axios from "axios";
import { ArrowRight, Lock } from "lucide-react";
import { Header } from "@/components/header";
import { FramedAvatar } from "@/components/framed-avatar";
import { FriendAction } from "@/components/friend-action";
import { CollectionCard } from "@/components/collection-card";
import { fetchPublicLibrary, fetchPublicProfile, fetchUserCollections } from "@/lib/api";
import { localize, useUiLocale } from "@/stores/ui-locale";
import styles from "./public-profile.module.css";
import collectionStyles from "@/components/collections.module.css";

const STATUS_KEYS = ["reading", "completed", "plan_to_read", "on_hold", "dropped"] as const;

export default function PublicProfilePage() {
  const params = useParams<{ username: string }>();
  const username = decodeURIComponent(params.username);
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const query = useQuery(["public-profile", username], () => fetchPublicProfile(username), { retry: false });
  const library = useQuery(["public-library-preview", username], () => fetchPublicLibrary(username, { page: 1, page_size: 6 }), { enabled: Boolean(query.data?.visibility.show_library), retry: false });
  const collections = useQuery(["public-collections-preview", username], () => fetchUserCollections(username), { retry: false });
  const n = (value: number, digits = 0) => new Intl.NumberFormat(locale === "ru" ? "ru-RU" : "en-US", { maximumFractionDigits: digits }).format(value);

  if (query.isLoading) return <div className="min-h-screen"><Header /><main className={styles.page}><div className={styles.loading} aria-label={l("Загружаем профиль", "Loading profile")} /></main></div>;
  if (query.isError || !query.data) return <div className="min-h-screen"><Header /><main className={`${styles.page} ${styles.notFound}`}><span>404</span><h1>{l("Профиль не найден", "Profile not found")}</h1><p>{l("Пользователь закрыл страницу или такого имени не существует.", "This reader made the page private, or the username does not exist.")}</p><a href="/">{l("На главную", "Back home")} →</a></main></div>;

  const { stats, visibility, avatar, avatar_frame, created_at } = query.data;
  const totalVisible = visibility.show_activity || visibility.show_library || visibility.show_ratings || visibility.show_genres;
  const maxStatus = Math.max(1, ...STATUS_KEYS.map((key) => stats.library_statuses[key]));
  const maxGenre = Math.max(1, ...stats.top_genres.map((genre) => genre.title_count));
  const joined = new Intl.DateTimeFormat(locale === "ru" ? "ru-RU" : "en-US", { month: "long", year: "numeric" }).format(new Date(created_at));
  const statusLabels = { reading: l("Читает", "Reading"), completed: l("Прочитано", "Completed"), plan_to_read: l("В планах", "Plan to read"), on_hold: l("Отложено", "On hold"), dropped: l("Брошено", "Dropped") };
  const maxDay = Math.max(1, ...stats.activity.map((day) => day.chapters_read));

  return <div className="min-h-screen"><Header /><main className={styles.page}>
    <header className={styles.identity}><FramedAvatar className={styles.publicAvatar} src={avatar} fallback={username[0]?.toUpperCase() ?? "?"} frame={avatar_frame} /><div><h1>{query.data.username}</h1><p>{l(`Читает с ${joined}`, `Reading since ${joined}`)}</p><div className={styles.identityActions}><div className={styles.friendAction}><FriendAction username={query.data.username} /></div>{visibility.show_library && <Link className={styles.libraryLink} href={`/user/${encodeURIComponent(query.data.username)}/library`}>{l("Открыть библиотеку", "Open library")} <ArrowRight aria-hidden="true" /></Link>}</div></div></header>
    {!totalVisible && <section className={styles.quiet}><h2>{l("Здесь пока тихо", "It is quiet here")}</h2><p>{l("Пользователь открыл профиль, но не публикует читательскую статистику.", "This reader has a public profile but keeps their reading statistics private.")}</p></section>}
    {(visibility.show_activity || visibility.show_library || visibility.show_ratings) && <section className={styles.ledger} aria-label={l("Читательская статистика", "Reading statistics")}>
      {visibility.show_activity && <div className={styles.primary}><p>{l("История складывается из", "A reading story in")}</p><strong>{n(stats.summary.chapters_read)}</strong><span>{l("прочитанных глав", "chapters read")}</span></div>}
      <div className={styles.side}>{visibility.show_library && <div><span>{l("В библиотеке", "In the library")}</span><strong>{n(stats.summary.titles_in_library)}</strong><small>{l("тайтлов", "titles")}</small></div>}{visibility.show_ratings && <><div><span>{l("Средняя оценка", "Average rating")}</span><strong>{stats.summary.average_rating == null ? "—" : n(stats.summary.average_rating, 1)}</strong><small>{l("из 10", "out of 10")}</small></div><div><span>{l("Оценено", "Rated")}</span><strong>{n(stats.summary.rated_titles)}</strong><small>{l("тайтлов", "titles")}</small></div></>}</div>
    </section>}
    {visibility.show_activity && <section className={styles.section}><div className={styles.heading}><h2>{l("Ритм чтения", "Reading rhythm")}</h2><p>{l("Последние 13 недель", "The last 13 weeks")}</p></div><div className={styles.heatmap} aria-label={l("Активность по дням", "Daily activity")}>{stats.activity.map((day) => <i key={day.date} title={`${day.date}: ${day.chapters_read}`} data-level={!day.chapters_read ? 0 : Math.max(1, Math.ceil(day.chapters_read / maxDay * 4))} />)}</div></section>}
    {visibility.show_library ? <section className={styles.libraryPreview} aria-labelledby="public-library-title"><div className={styles.previewHeading}><div><h2 id="public-library-title">{l("На полке", "On the shelf")}</h2><p>{l("Последние тайтлы из открытой библиотеки", "Recent titles from the public library")}</p></div><Link href={`/user/${encodeURIComponent(query.data.username)}/library`}>{l("Вся библиотека", "Full library")} <ArrowRight aria-hidden="true" /></Link></div>{library.isLoading ? <div className={styles.previewLoading} role="status" aria-label={l("Загружаем обложки", "Loading covers")} /> : library.isError && !(axios.isAxiosError(library.error) && library.error.response?.status === 404) ? <div className={styles.previewError} role="alert"><p>{l("Не удалось загрузить обложки библиотеки.", "Could not load the library covers.")}</p><button className="btn btn-secondary" onClick={() => library.refetch()}>{l("Повторить", "Try again")}</button></div> : library.data?.items.length ? <div className={styles.previewGrid}>{library.data.items.map(({ title }) => <Link key={title.id} href={`/title/${title.id}`}><span>{title.cover_image ? <img src={title.cover_image} alt="" /> : <i aria-hidden="true">{title.title[0]?.toUpperCase()}</i>}</span><strong>{title.title}</strong></Link>)}</div> : <p className={styles.previewEmpty}>{library.isError ? l("Библиотека больше недоступна.", "The library is no longer available.") : l("В открытой библиотеке пока нет тайтлов.", "There are no titles in the public library yet.")}</p>}</section> : totalVisible && <div className={styles.libraryPrivate}><Lock aria-hidden="true" /><span>{l("Библиотека скрыта владельцем", "Library hidden by its owner")}</span></div>}
    {collections.data?.items.length ? <section className={collectionStyles.profileSection} aria-labelledby="profile-collections-title"><div className={collectionStyles.profileHeading}><div><h2 id="profile-collections-title">{l("Коллекции автора", "Curated collections")}</h2><p>{l("Публичные подборки этого читателя", "Public lists by this reader")}</p></div><Link href={`/user/${encodeURIComponent(query.data.username)}/collections`}>{l("Все коллекции", "All collections")} <ArrowRight aria-hidden="true" /></Link></div><div className={collectionStyles.grid}>{collections.data.items.slice(0,3).map((collection) => <CollectionCard key={collection.id} collection={collection} locale={locale} />)}</div></section> : null}
    {(visibility.show_library || visibility.show_genres) && <section className={styles.analysis}>
      {visibility.show_library && <article><h2>{l("Библиотека", "Library")}</h2>{STATUS_KEYS.map((key) => <div className={styles.row} key={key}><span>{statusLabels[key]}</span><b><i style={{ width: `${stats.library_statuses[key] / maxStatus * 100}%` }} /></b><strong>{stats.library_statuses[key]}</strong></div>)}</article>}
      {visibility.show_genres && <article><h2>{l("Жанровый профиль", "Genre profile")}</h2>{stats.top_genres.length ? stats.top_genres.map((genre) => <div className={styles.row} key={genre.id}><span>{genre.name}</span><b><i style={{ width: `${genre.title_count / maxGenre * 100}%` }} /></b><strong>{n(genre.percent)}%</strong></div>) : <p className={styles.empty}>{l("Жанры пока не проявились.", "No genre pattern yet.")}</p>}</article>}
    </section>}
  </main></div>;
}
