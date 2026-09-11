"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { AlertTriangle, Check, ChevronLeft, ChevronRight, ExternalLink, Plus, SkipForward } from "lucide-react";
import { fetchAmbiguousMwx, fetchMe, resolveAmbiguousMwx } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { AmbiguousMwxCandidate } from "@/types/types";
import styles from "./ambiguous.module.css";

export default function AmbiguousAdminPage() {
  const router = useRouter();
  const { user, isAuthenticated, loadFromStorage, setUser } = useAuth();
  const [authReady, setAuthReady] = useState(false);
  const [items, setItems] = useState<AmbiguousMwxCandidate[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [ids, setIds] = useState<Record<number, string>>({});
  const [busy, setBusy] = useState<number | null>(null);
  const [message, setMessage] = useState("");

  useEffect(() => { loadFromStorage(); setAuthReady(true); }, [loadFromStorage]);
  useEffect(() => { if (authReady && !isAuthenticated) router.replace("/login?next=%2Fadmin%2Fambiguous"); }, [authReady, isAuthenticated, router]);
  useEffect(() => { if (user && !user.is_admin) router.replace("/"); }, [router, user]);
  useEffect(() => {
    if (!isAuthenticated || user) return;
    void fetchMe().then(setUser).catch(() => setMessage("Не удалось подтвердить доступ администратора."));
  }, [isAuthenticated, setUser, user]);

  const load = async () => {
    setMessage("");
    setLoading(true);
    try {
      const data = await fetchAmbiguousMwx(page);
      setItems(data.items); setTotal(data.total);
    } catch { setMessage("Не удалось загрузить очередь. Обновите страницу или проверьте backend."); }
    finally { setLoading(false); }
  };
  useEffect(() => { if (user?.is_admin) void load(); }, [user, page]);

  const resolve = async (item: AmbiguousMwxCandidate, action: "link" | "create" | "skip", titleId?: number) => {
    setBusy(item.id); setMessage("");
    try {
      const result = await resolveAmbiguousMwx(item.id, action, titleId);
      setItems((current) => current.filter((candidate) => candidate.id !== item.id));
      setTotal((value) => Math.max(0, value - 1));
      setMessage(action === "skip" ? "Кандидат пропущен." : `Конфликт разрешён${result.title_id ? `: тайтл #${result.title_id}` : ""}.`);
    } catch { setMessage("Не удалось применить решение. Проверьте выбранный ID и повторите."); }
    finally { setBusy(null); }
  };

  if (!isAuthenticated || !user) return <main className={styles.page}><p>Проверяем доступ…</p></main>;
  if (!user.is_admin) return null;
  const pages = Math.max(1, Math.ceil(total / 25));

  return <main className={styles.page}>
    <header className={styles.heading}>
      <div><h1>Спорные тайтлы</h1><p>Выберите существующую карточку, создайте отдельную или отложите спорный случай.</p></div>
      <div className={styles.count}><AlertTriangle aria-hidden="true" /><strong>{total}</strong><span>ожидают решения</span></div>
    </header>
    <div className={styles.toolbar}>
      <span>Показаны спорные записи со всех источников MWX</span>
      <span>Страница {page} из {pages}</span>
    </div>
    {message && <p className={styles.message} role="status">{message}</p>}
    {loading && <p className={styles.message} role="status">Загружаем очередь…</p>}
    {!loading && !items.length && !message && <div className={styles.empty}><Check aria-hidden="true" /><h2>Очередь разобрана</h2><p>Спорных привязок сейчас нет.</p></div>}
    <section className={styles.list}>
      {items.map((item) => <article className={styles.row} key={item.id}>
        <div className={styles.candidate}>
          {item.cover_image ? <img src={item.cover_image} alt="" /> : <div className={styles.cover} />}
          <div><span>{item.source_key}</span><h2>{item.catalog_title}</h2><small>{item.source_title_id}</small></div>
        </div>
        <div className={styles.matches}>
          {item.matches.map((match) => <div className={styles.match} key={match.id}>
            <div><strong>{match.title}</strong><Link href={`/title/${match.id}`} target="_blank">#{match.id}<ExternalLink aria-hidden="true" /></Link></div>
            <button disabled={busy === item.id} onClick={() => void resolve(item, "link", match.id)}>Привязать</button>
          </div>)}
          <form onSubmit={(event) => { event.preventDefault(); const id = Number(ids[item.id]); if (Number.isInteger(id) && id > 0) void resolve(item, "link", id); }}>
            <input inputMode="numeric" aria-label="Локальный ID тайтла" value={ids[item.id] || ""} onChange={(event) => setIds({...ids, [item.id]: event.target.value})} placeholder="Другой локальный ID" />
            <button disabled={busy === item.id}>Привязать по ID</button>
          </form>
        </div>
        <div className={styles.actions}>
          <button disabled={busy === item.id} onClick={() => void resolve(item, "create")}><Plus aria-hidden="true" />Создать отдельный</button>
          <button disabled={busy === item.id} onClick={() => void resolve(item, "skip")}><SkipForward aria-hidden="true" />Пропустить</button>
        </div>
      </article>)}
    </section>
    <nav className={styles.pagination} aria-label="Страницы очереди">
      <button disabled={page <= 1} onClick={() => setPage(page - 1)}><ChevronLeft aria-hidden="true" />Назад</button>
      <button disabled={page >= pages} onClick={() => setPage(page + 1)}>Дальше<ChevronRight aria-hidden="true" /></button>
    </nav>
  </main>;
}
