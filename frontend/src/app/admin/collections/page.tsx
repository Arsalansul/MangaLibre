"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import { Header } from "@/components/header";
import { useAuth } from "@/lib/auth";
import { fetchMe, importMangaDexCollection, importRemangaCollections } from "@/lib/api";
import type { ExternalCollectionImportSummary } from "@/types/types";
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
  const [busy, setBusy] = useState<"remanga" | "mangadex" | null>(null);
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

  const run = async (source: "remanga" | "mangadex") => {
    if (source === "mangadex" && !mangaDexUrl.trim()) {
      setMessage("Вставьте URL публичной подборки MangaDex.");
      return;
    }
    setBusy(source); setMessage(""); setResult(null);
    try {
      const next = source === "remanga"
        ? await importRemangaCollections()
        : await importMangaDexCollection(mangaDexUrl.trim());
      setResult(next);
      setMessage(source === "remanga" ? "Подборки ReManga обновлены." : "Подборка MangaDex обновлена.");
    } catch (error: any) {
      setMessage(error?.response?.data?.detail || "Импорт не выполнен.");
    } finally {
      setBusy(null);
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
      {message && <p className={styles.message} role="status">{message}</p>}
      {result && <Result value={result} />}
    </main>
  </div>;
}
