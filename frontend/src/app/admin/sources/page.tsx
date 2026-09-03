"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Check, Database, RefreshCw, Search } from "lucide-react";
import {
  confirmSourceMapping,
  fetchChapterProviders,
  fetchMe,
  fetchSourceCandidates,
  fetchTitle,
  syncTitleFromProvider,
} from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { ChapterProviderInfo, SourceTitleCandidate, Title } from "@/types/types";
import styles from "./sources.module.css";

export default function SourcesAdminPage() {
  const router = useRouter();
  const { user, isAuthenticated, loadFromStorage, setUser } = useAuth();
  const [providers, setProviders] = useState<ChapterProviderInfo[]>([]);
  const [authReady, setAuthReady] = useState(false);
  const [provider, setProvider] = useState("mangapdf");
  const [titleId, setTitleId] = useState("");
  const [title, setTitle] = useState<Title | null>(null);
  const [query, setQuery] = useState("");
  const [candidates, setCandidates] = useState<SourceTitleCandidate[]>([]);
  const [state, setState] = useState<"idle" | "loading" | "saving" | "syncing">("idle");
  const [message, setMessage] = useState("");

  useEffect(() => { loadFromStorage(); setAuthReady(true); }, [loadFromStorage]);
  useEffect(() => {
    if (authReady && !isAuthenticated) router.replace("/login?next=%2Fadmin%2Fsources");
  }, [authReady, isAuthenticated, router]);
  useEffect(() => {
    if (user && !user.is_admin) router.replace("/");
  }, [router, user]);
  // A separate tab has its own in-memory Zustand state. Hydrate the user here
  // instead of relying on Header to happen to fetch it first.
  useEffect(() => {
    if (!isAuthenticated || user) return;
    void fetchMe().then(setUser).catch(() => {
      setMessage("Не удалось подтвердить доступ администратора. Войдите заново.");
    });
  }, [isAuthenticated, setUser, user]);
  useEffect(() => {
    if (!isAuthenticated) return;
    fetchChapterProviders().then(({ providers: items }) => setProviders(items)).catch(() => {
      setMessage("Не удалось загрузить источники. Проверьте права администратора.");
    });
  }, [isAuthenticated]);

  const find = async () => {
    const id = Number(titleId);
    if (!Number.isInteger(id) || id < 1) {
      setMessage("Введите корректный локальный ID тайтла.");
      return;
    }
    setState("loading");
    setMessage("");
    try {
      const localTitle = await fetchTitle(id);
      const items = await fetchSourceCandidates(provider, id, query.trim() || undefined);
      setTitle(localTitle);
      setCandidates(items);
      if (!items.length) setMessage("Кандидатов не найдено. Уточните поисковую строку.");
    } catch {
      setTitle(null);
      setCandidates([]);
      setMessage("Не удалось найти тайтл или получить кандидатов источника.");
    } finally {
      setState("idle");
    }
  };

  const connect = async (candidate: SourceTitleCandidate) => {
    if (!title) return;
    setState("saving");
    try {
      await confirmSourceMapping(provider, title.id, candidate.source_title_id);
      setMessage(`Связь подтверждена: ${candidate.title}. Теперь можно синхронизировать главы.`);
    } catch {
      setMessage("Не удалось сохранить связь. Возможно, этот source ID уже занят другим тайтлом.");
    } finally {
      setState("idle");
    }
  };

  const sync = async () => {
    if (!title) return;
    setState("syncing");
    try {
      const result = await syncTitleFromProvider(provider, title.id);
      setMessage(`Синхронизация завершена: ${result.synced_chapters} релизов.`);
    } catch {
      setMessage("Синхронизация не выполнена. Сначала подтвердите соответствие тайтла.");
    } finally {
      setState("idle");
    }
  };

  if (!isAuthenticated || !user) {
    return <main className={styles.page}><p className={styles.message}>Проверяем доступ…</p></main>;
  }
  if (!user.is_admin) return null;

  return (
    <main className={styles.page}>
      <header className={styles.heading}>
        <div>
          <h1>Источники глав</h1>
          <p>Сопоставляйте локальные тайтлы с внешними каталогами. Совпадение никогда не подтверждается автоматически.</p>
        </div>
        <Database aria-hidden="true" />
      </header>

      <section className={styles.workspace}>
        <form className={styles.searchPanel} onSubmit={(event) => { event.preventDefault(); void find(); }}>
          <label>Источник<select value={provider} onChange={(event) => setProvider(event.target.value)}>
            {providers.filter((item) => item.key !== "mangadex").map((item) => <option key={item.key}>{item.key}</option>)}
          </select></label>
          <label>Локальный ID<input inputMode="numeric" value={titleId} onChange={(event) => setTitleId(event.target.value)} placeholder="Например, 35" /></label>
          <label>Название для поиска <span>необязательно</span><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="По умолчанию — название тайтла" /></label>
          <button type="submit" disabled={state !== "idle"}><Search aria-hidden="true" />{state === "loading" ? "Ищем…" : "Найти кандидатов"}</button>
        </form>

        <div className={styles.results} aria-live="polite">
          {title && <div className={styles.localTitle}><span>Локальный тайтл #{title.id}</span><strong>{title.title}</strong><button onClick={() => void sync()} disabled={state !== "idle"}><RefreshCw aria-hidden="true" />Синхронизировать</button></div>}
          {message && <p className={styles.message}>{message}</p>}
          <div className={styles.candidates}>
            {candidates.map((candidate) => (
              <article key={candidate.source_title_id} className={styles.candidate}>
                {candidate.cover_url ? <img src={candidate.cover_url} alt="" /> : <div className={styles.coverFallback} />}
                <div><strong>{candidate.title}</strong><small>{candidate.source_title_id}</small>{candidate.exact_title_match && <span className={styles.exact}><Check aria-hidden="true" />Точное название</span>}</div>
                <button onClick={() => void connect(candidate)} disabled={state !== "idle"}>Подтвердить связь</button>
              </article>
            ))}
          </div>
        </div>
      </section>
    </main>
  );
}
