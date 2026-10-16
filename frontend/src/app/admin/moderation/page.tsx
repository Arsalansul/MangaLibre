"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Ban, Check, ChevronLeft, ChevronRight, RefreshCw, Search } from "lucide-react";
import { fetchMe, fetchModerationCover, fetchModerationTitles, moderateTitle } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { ModerationPage, ModerationTitle } from "@/types/types";
import styles from "./moderation.module.css";

type QueueStatus = "quarantined" | "blocked" | "public" | "all";

const LABELS: Record<QueueStatus, string> = {
  quarantined: "На проверке",
  blocked: "Заблокированные",
  public: "Допущенные вручную",
  all: "Вся база",
};

const STATUS_LABELS: Record<ModerationTitle["moderation_status"], string> = {
  public: "Опубликован",
  quarantined: "На проверке",
  blocked: "Заблокирован",
};

function ModerationCover({ title }: { title: ModerationTitle }) {
  const [url, setUrl] = useState<string | null>(null);
  const needsAdminProxy = Boolean(
    title.cover_image?.includes("/api/covers/mangadex/")
    || title.cover_image?.includes("/api/mwx/covers/"),
  );

  useEffect(() => {
    if (!title.cover_image || !needsAdminProxy) return;
    let active = true;
    let objectUrl: string | null = null;
    void fetchModerationCover(title.id).then(blob => {
      if (!active) return;
      objectUrl = URL.createObjectURL(blob);
      setUrl(objectUrl);
    }).catch(() => setUrl(null));
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [needsAdminProxy, title.cover_image, title.id]);

  const source = needsAdminProxy ? url : title.cover_image;
  return source
    ? <img className={styles.cover} src={source} alt=""/>
    : <span className={styles.cover} aria-hidden="true"/>;
}

function RatingControl({
  title,
  busy,
  onSave,
}: {
  title: ModerationTitle;
  busy: boolean;
  onSave: (rating: ModerationTitle["content_rating"]) => void;
}) {
  const [rating, setRating] = useState(title.content_rating);

  useEffect(() => setRating(title.content_rating), [title.content_rating]);

  return <div className={styles.ratingControl}>
    <label htmlFor={`rating-${title.id}`}>Возрастная категория</label>
    <select id={`rating-${title.id}`} value={rating} disabled={busy} onChange={event => setRating(event.target.value as ModerationTitle["content_rating"])}>
      <option value="safe">Без ограничений</option>
      <option value="mature">Для взрослых</option>
      <option value="suggestive">Эротика</option>
      <option value="explicit">Порнографический</option>
    </select>
    <button disabled={busy || rating === title.content_rating} onClick={() => onSave(rating)}>Сохранить категорию</button>
  </div>;
}

export default function ModerationPageView() {
  const router = useRouter();
  const { user, isAuthenticated, loadFromStorage, setUser } = useAuth();
  const [authReady, setAuthReady] = useState(false);
  const [status, setStatus] = useState<QueueStatus>("quarantined");
  const [page, setPage] = useState(1);
  const [query, setQuery] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [data, setData] = useState<ModerationPage | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<number | null>(null);
  const [message, setMessage] = useState("");

  useEffect(() => { loadFromStorage(); setAuthReady(true); }, [loadFromStorage]);
  useEffect(() => {
    if (authReady && !isAuthenticated) router.replace("/login?next=%2Fadmin%2Fmoderation");
  }, [authReady, isAuthenticated, router]);
  useEffect(() => { if (user && !user.is_admin) router.replace("/"); }, [router, user]);
  useEffect(() => {
    if (!isAuthenticated || user) return;
    void fetchMe().then(setUser).catch(() => setMessage("Не удалось подтвердить доступ администратора."));
  }, [isAuthenticated, setUser, user]);

  const load = useCallback(async () => {
    if (!user?.is_admin) return;
    setLoading(true);
    try {
      setData(await fetchModerationTitles({ page, status, q: appliedQuery || undefined }));
      setMessage("");
    } catch {
      setMessage("Не удалось загрузить очередь модерации.");
    } finally {
      setLoading(false);
    }
  }, [appliedQuery, page, status, user?.is_admin]);

  useEffect(() => { void load(); }, [load]);

  const decide = async (title: ModerationTitle, action: "approve" | "block" | "recheck") => {
    setBusy(title.id);
    try {
      await moderateTitle(title.id, action);
      setMessage(action === "approve" ? "Тайтл допущен." : action === "block" ? "Тайтл заблокирован." : "Проверка выполнена заново.");
      await load();
    } catch {
      setMessage("Решение не сохранилось. Повторите попытку.");
    } finally {
      setBusy(null);
    }
  };

  const setRating = async (title: ModerationTitle, rating: ModerationTitle["content_rating"]) => {
    setBusy(title.id);
    try {
      await moderateTitle(title.id, "set_rating", rating);
      setMessage("Возрастная категория сохранена.");
      await load();
    } catch {
      setMessage("Возрастная категория не сохранилась. Повторите попытку.");
    } finally {
      setBusy(null);
    }
  };

  if (!authReady || !user) return <main className={styles.page}><p className={styles.state}>Проверяем доступ…</p></main>;
  if (!user.is_admin) return null;
  const pages = Math.max(1, Math.ceil((data?.total ?? 0) / (data?.page_size ?? 30)));

  return <main className={styles.page}>
    <header className={styles.heading}>
      <div><span className={styles.eyebrow}>Контроль публикации</span><h1>Карантин контента</h1><p>Здесь можно проверить автоматические блокировки и найти любой тайтл в базе. Ручные решения сохраняются отдельно от метаданных источника.</p></div>
      <div className={styles.counter}><AlertTriangle aria-hidden="true"/><strong>{data?.total ?? 0}</strong><span>{LABELS[status].toLowerCase()}</span></div>
    </header>

    <section className={styles.controls} aria-label="Фильтры очереди">
      <div className={styles.tabs}>{(Object.keys(LABELS) as QueueStatus[]).map(value => <button key={value} className={status === value ? styles.active : ""} onClick={() => { setStatus(value); setPage(1); }}>{LABELS[value]}</button>)}</div>
      <form onSubmit={event => { event.preventDefault(); setPage(1); setStatus("all"); setAppliedQuery(query.trim()); }}>
        <Search aria-hidden="true"/><input value={query} onChange={event => setQuery(event.target.value)} placeholder="Название или альтернативное название" aria-label="Поиск по карантину"/><button>Найти</button>
      </form>
    </section>

    {message && <p className={styles.message} role="status">{message}</p>}
    {loading && <p className={styles.state} role="status">Загружаем очередь…</p>}
    {!loading && !data?.items.length && <section className={styles.empty}><Check aria-hidden="true"/><h2>Здесь пока пусто</h2><p>Новых решений для этой части очереди нет.</p></section>}

    <section className={styles.list}>
      {data?.items.map(title => <article className={styles.row} key={title.id}>
        <ModerationCover title={title}/>
        <div className={styles.body}>
          <div className={styles.titleLine}><h2>{title.title}</h2><span>#{title.id}</span></div>
          <div className={styles.meta}><span>{STATUS_LABELS[title.moderation_status]}</span><span>{title.content_rating}</span>{title.content_rating_override && <span>исправлено вручную</span>}{title.genres.map(genre => <span key={genre}>{genre}</span>)}</div>
          {(title.content_rating === "suggestive" || title.content_rating === "explicit") && <p className={styles.hiddenReason}>Скрыт из публичного каталога по возрастной категории.</p>}
          {title.moderation_evidence.length > 0 && <ul className={styles.evidence}>{title.moderation_evidence.map((hit, index) => <li key={`${hit.field}-${hit.term}-${index}`}><strong>{hit.term}</strong><span>{hit.field}</span><p>{hit.excerpt}</p></li>)}</ul>}
          {title.description && <p className={styles.description}>{title.description}</p>}
          <p className={styles.sources}>{title.sources.join(" · ") || "без привязанного источника"}</p>
        </div>
        <div className={styles.actions}>
          <RatingControl title={title} busy={busy === title.id} onSave={rating => void setRating(title, rating)}/>
          <button className={styles.approve} disabled={busy === title.id} onClick={() => void decide(title, "approve")}><Check/>Допустить</button>
          <button className={styles.block} disabled={busy === title.id} onClick={() => void decide(title, "block")}><Ban/>Заблокировать</button>
          <button disabled={busy === title.id} onClick={() => void decide(title, "recheck")}><RefreshCw/>Проверить снова</button>
        </div>
      </article>)}
    </section>

    <nav className={styles.pagination} aria-label="Страницы очереди"><button disabled={page <= 1} onClick={() => setPage(value => value - 1)}><ChevronLeft/>Назад</button><span>{page} / {pages}</span><button disabled={page >= pages} onClick={() => setPage(value => value + 1)}>Дальше<ChevronRight/></button></nav>
  </main>;
}
