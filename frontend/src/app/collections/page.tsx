"use client";

import Link from "next/link";
import { useState } from "react";
import { useInfiniteQuery } from "react-query";

import { CollectionCard } from "@/components/collection-card";
import { Header } from "@/components/header";
import styles from "@/components/collections.module.css";
import { fetchCollections } from "@/lib/api";
import { localize, useUiLocale } from "@/stores/ui-locale";

const PAGE_SIZE = 24;

export default function CollectionsPage() {
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [q, setQ] = useState("");
  const [sort, setSort] = useState("updated");
  const query = useInfiniteQuery(
    ["collections", q, sort],
    ({ pageParam = 1 }) => fetchCollections({ q: q || undefined, sort, page: pageParam, page_size: PAGE_SIZE }),
    {
      getNextPageParam: (lastPage, pages) => {
        const loaded = pages.reduce((count, page) => count + page.items.length, 0);
        return loaded < lastPage.total ? pages.length + 1 : undefined;
      },
    },
  );
  const collections = query.data?.pages.flatMap((page) => page.items) ?? [];

  return <div className="min-h-screen">
    <Header />
    <main className={styles.page}>
      <section className={styles.hero}>
        <div>
          <span className={styles.eyebrow}>{l("Подборки читателей", "Reader-curated")}</span>
          <h1>{l("Коллекции", "Collections")}</h1>
          <p>{l(
            "Манга, собранная вокруг темы, настроения или личной истории. Сохраняйте подборки и возвращайтесь к ним — состав обновляется автором.",
            "Manga gathered around a theme, mood, or personal story. Save a collection and its author’s updates stay with you.",
          )}</p>
        </div>
        <div className={styles.actions}>
          <Link className="btn btn-secondary" href="/profile/collections">{l("Мои коллекции", "My collections")}</Link>
          <Link className="btn btn-primary" href="/collections/new">{l("Создать коллекцию", "Create collection")}</Link>
        </div>
      </section>
      <div className={styles.toolbar}>
        <input className={styles.input} type="search" value={q} onChange={(event) => setQ(event.target.value)} placeholder={l("Поиск по названию, описанию или автору", "Search name, description, or author")} aria-label={l("Поиск коллекций", "Search collections")} />
        <select className={styles.select} value={sort} onChange={(event) => setSort(event.target.value)} aria-label={l("Сортировка", "Sort")}>
          <option value="updated">{l("Недавно обновлены", "Recently updated")}</option>
          <option value="saved">{l("Часто сохраняют", "Most saved")}</option>
          <option value="new">{l("Новые", "Newest")}</option>
        </select>
      </div>
      {query.isLoading
        ? <p className={styles.state}>{l("Собираем подборки…", "Gathering collections…")}</p>
        : query.isError
          ? <p className={styles.error} role="alert">{l("Не удалось загрузить коллекции.", "Could not load collections.")}</p>
          : collections.length
            ? <>
              <div className={styles.grid}>{collections.map((collection) => <CollectionCard key={collection.id} collection={collection} locale={locale} />)}</div>
              {query.hasNextPage && <div className="flex justify-center pt-8">
                <button className="btn btn-secondary" disabled={query.isFetchingNextPage} onClick={() => query.fetchNextPage()}>
                  {query.isFetchingNextPage ? l("Загружаем…", "Loading…") : l("Показать ещё", "Show more")}
                </button>
              </div>}
            </>
            : <p className={styles.empty}>{l("По этому запросу коллекций пока нет.", "No collections match this search yet.")}</p>}
    </main>
  </div>;
}
