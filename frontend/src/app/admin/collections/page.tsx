"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import { Header } from "@/components/header";
import { useAuth } from "@/lib/auth";
import { fetchMangaBuffImportStatus, fetchMe, importAllMangaBuffCollections, importMangaBuffCollection, importMangaDexCollection, importRemangaCollections } from "@/lib/api";
import type { ExternalCollectionImportSummary, MangaBuffBulkImportStatus } from "@/types/types";
import styles from "./page.module.css";

function Result({ value }: { value: ExternalCollectionImportSummary }) {
  return <dl className={styles.result}>
    <div><dt>Подборок</dt><dd>{value.collections}</dd></div>
    <div><dt>Тайтлов</dt><dd>{value.titles}</dd></div>
    <div><dt>Нет в каталоге</dt><dd>{value.missing}</dd></div>
    <div><dt>Неоднозначных</dt><dd>{value.ambiguous}</dd></div>
    <div><dt>Пропущено</dt><dd>{value.skipped}</dd></div>
  </dl>;
}

export default function CollectionImportsAdminPage() {
  const router = useRouter();
  const { user, isAuthenticated, loadFromStorage, setUser } = useAuth();
  const [authReady, setAuthReady] = useState(false);
  const [mangaDexUrl, setMangaDexUrl] = useState("");
  const [mangaBuffUrl, setMangaBuffUrl] = useState("");
  const [busy, setBusy] = useState<"remanga" | "mangadex" | "mangabuff" | "mangabuff-all" | null>(null);
  const [bulkStatus, setBulkStatus] = useState<MangaBuffBulkImportStatus | null>(null);
  const [message, setMessage] = useState("");
  const [result, setResult] = useState<ExternalCollectionImportSummary | null>(null);

  useEffect(() => { loadFromStorage(); setAuthReady(true); }, [loadFromStorage]);
  useEffect(() => {
    if (authReady && !isAuthenticated) router.replace("/login?next=%2Fadmin%2Fcollections");
  }, [authReady, isAuthenticated, router]);
  useEffect(() => { if (user && !user.is_admin) router.replace("/"); }, [router, user]);
  useEffect(() => {
    if (!isAuthenticated || user) return;
    void fetchMe().then(setUser).catch(() => setMessage("Не удалось подтвердить доступ администратора."));
  }, [isAuthenticated, setUser, user]);
  useEffect(() => {
    if (!user?.is_admin) return;
    let stopped = false;
    const poll = async () => {
      try {
        const next = await fetchMangaBuffImportStatus();
        if (stopped) return;
        setBulkStatus(next);
        setBusy((current) => next.state === "running"
          ? "mangabuff-all"
          : current === "mangabuff-all" ? null : current);
      } catch { /* Status is auxiliary; the next manual action still reports errors. */ }
    };
    void poll();
    const timer = setInterval(() => void poll(), 3000);
    return () => { stopped = true; clearInterval(timer); };
  }, [user?.is_admin]);

  const run = async (source: "remanga" | "mangadex" | "mangabuff") => {
    if (source === "mangadex" && !mangaDexUrl.trim()) {
      setMessage("Вставьте URL публичной подборки MangaDex.");
      return;
    }
    if (source === "mangabuff" && !mangaBuffUrl.trim()) {
      setMessage("Вставьте URL подборки MangaBuff.");
      return;
    }
    setBusy(source); setMessage(""); setResult(null);
    try {
      const next = source === "remanga"
        ? await importRemangaCollections()
        : source === "mangadex"
          ? await importMangaDexCollection(mangaDexUrl.trim())
          : await importMangaBuffCollection(mangaBuffUrl.trim());
      setResult(next);
      setMessage(source === "remanga" ? "Подборки ReManga обновлены." : source === "mangadex" ? "Подборка MangaDex обновлена." : "Подборка MangaBuff обновлена.");
    } catch (error: any) {
      setMessage(error?.response?.data?.detail || "Импорт не выполнен.");
    } finally {
      setBusy(null);
    }
  };

  const runAllMangaBuff = async () => {
    setBusy("mangabuff-all"); setMessage(""); setResult(null);
    try {
      const started = await importAllMangaBuffCollections();
      setBulkStatus(started);
      setMessage("Массовый импорт MangaBuff запущен в фоне. Эту страницу можно закрыть.");
    } catch (error: any) {
      setBusy(null);
      setMessage(error?.response?.data?.detail || "Импорт не выполнен.");
    }
  };

  return <div className="min-h-screen">
    <Header />
    <main className={styles.page}>
      <header><span>Администрирование</span><h1>Импорт коллекций</h1><p>Обновляйте редакционные подборки вручную. Повторный запуск изменяет существующие коллекции и не создаёт копии.</p></header>
      <section className={styles.card}>
        <div><h2>ReManga</h2><p>Загрузить все опубликованные подборки и заново сопоставить их состав с локальным каталогом.</p></div>
        <button className="btn btn-primary" disabled={busy !== null} onClick={() => void run("remanga")}>{busy === "remanga" ? "Обновляем…" : "Обновить ReManga"}</button>
      </section>
      <section className={styles.card}>
        <div><h2>MangaDex</h2><p>Добавить или обновить одну публичную подборку по её адресу.</p><input value={mangaDexUrl} onChange={(event) => setMangaDexUrl(event.target.value)} placeholder="https://mangadex.org/list/…" aria-label="URL подборки MangaDex" /></div>
        <button className="btn btn-primary" disabled={busy !== null} onClick={() => void run("mangadex")}>{busy === "mangadex" ? "Обновляем…" : "Импортировать MangaDex"}</button>
      </section>
      <section className={styles.card}>
        <div><h2>MangaBuff</h2><p>Добавить одну подборку по адресу или запустить фоновый обход всего публичного каталога. Повторный запуск обновляет коллекции без дублей.</p><input value={mangaBuffUrl} onChange={(event) => setMangaBuffUrl(event.target.value)} placeholder="https://mangabuff.ru/collections/…" aria-label="URL подборки MangaBuff" /></div>
        <div className={styles.actions}>
          <button className="btn" disabled={busy !== null} onClick={() => void runAllMangaBuff()}>{busy === "mangabuff-all" ? "Импортируем всё…" : "Импортировать все"}</button>
          <button className="btn btn-primary" disabled={busy !== null} onClick={() => void run("mangabuff")}>{busy === "mangabuff" ? "Обновляем…" : "Импортировать по URL"}</button>
        </div>
      </section>
      {bulkStatus && bulkStatus.state !== "idle" && <section className={styles.progress} aria-live="polite">
        <strong>{bulkStatus.state === "running" ? "Идёт импорт MangaBuff" : bulkStatus.state === "complete" ? "Импорт MangaBuff завершён" : "Импорт MangaBuff остановлен"}</strong>
        <span>Страница {bulkStatus.page || "—"} из {bulkStatus.pages || "—"}; обработано {bulkStatus.processed} коллекций.</span>
        {bulkStatus.error && <span>{bulkStatus.error}</span>}
      </section>}
      {message && <p className={styles.message} role="status">{message}</p>}
      {result && <Result value={result} />}
    </main>
  </div>;
}
